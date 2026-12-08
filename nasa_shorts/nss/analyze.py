"""映像解析（OpenCV / ffprobe）。

- 黒画面・フェード・テロップのみの区間を除外
- シャープさ・動き・明るさから見どころ区間をスコアリング
- シーンの切れ目（カット）をまたがない区間を選ぶ
- 被写体（宇宙映像では暗い背景の上の明るい天体）の重心と外接矩形を求め、
  9:16 に切り抜いても見切れないか判定する（見切れる場合は「全体表示＋ぼかし背景」にする）
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import cv2
import numpy as np


def ffprobe(path: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True, text=True, check=True).stdout
    d = json.loads(out)
    v = next((s for s in d["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in d["streams"] if s["codec_type"] == "audio"), None)
    fps = 0.0
    if v and v.get("avg_frame_rate", "0/0") != "0/0":
        n, m = v["avg_frame_rate"].split("/")
        fps = float(n) / float(m) if float(m) else 0.0
    return {
        "width": int(v["width"]) if v else 0, "height": int(v["height"]) if v else 0,
        "fps": fps, "duration": float(d["format"].get("duration", 0) or 0),
        "vcodec": v.get("codec_name") if v else None, "has_audio": a is not None,
        "size": int(d["format"].get("size", 0) or 0),
    }


def subject_box(gray: np.ndarray) -> tuple[float, float, float, float, float]:
    """(cx, cy, bw, bh, coverage) を 0〜1 の比率で返す。明るい領域を被写体とみなす。"""
    h, w = gray.shape
    small = cv2.resize(gray, (320, int(320 * h / w))) if w > 320 else gray
    blur = cv2.GaussianBlur(small, (7, 7), 0)
    _, th = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    # 暗い宇宙背景なら Otsu で天体が抜ける。全体が明るい（地表など）場合は被写体＝全体
    coverage = float(th.mean() / 255)
    if coverage > 0.6 or coverage < 0.002:
        return 0.5, 0.5, 1.0, 1.0, coverage
    n, labels, stats, cents = cv2.connectedComponentsWithStats(th)
    if n <= 1:
        return 0.5, 0.5, 1.0, 1.0, coverage
    # 面積の大きい成分（ノイズ・星を除く）をまとめる
    areas = stats[1:, cv2.CC_STAT_AREA]
    keep = [i + 1 for i in np.argsort(areas)[::-1][:5] if areas[i] >= max(20, areas.max() * 0.08)]
    xs, ys, xe, ye = [], [], [], []
    for i in keep:
        x, y, bw, bh, _ = stats[i]
        xs.append(x); ys.append(y); xe.append(x + bw); ye.append(y + bh)
    sh, sw = th.shape
    x0, y0, x1, y1 = min(xs), min(ys), max(xe), max(ye)
    m = cv2.moments(th)
    cx = (m["m10"] / m["m00"]) / sw if m["m00"] else 0.5
    cy = (m["m01"] / m["m00"]) / sh if m["m00"] else 0.5
    return cx, cy, (x1 - x0) / sw, (y1 - y0) / sh, coverage


def text_boxes(gray: np.ndarray) -> list[tuple[int, int, int, int]]:
    """焼き込み字幕・テロップらしい矩形を検出する（形態学的勾配＋横方向の連結）。座標は幅640基準。"""
    s = cv2.resize(gray, (640, int(640 * gray.shape[0] / gray.shape[1])))
    grad = cv2.morphologyEx(s, cv2.MORPH_GRADIENT, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))
    bw = cv2.threshold(grad, 60, 255, cv2.THRESH_BINARY)[1]
    conn = cv2.morphologyEx(bw, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (11, 3)))
    cnts, _ = cv2.findContours(conn, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    boxes = []
    for c in cnts:
        x, y, w, h = cv2.boundingRect(c)
        if 7 <= h <= 45 and w >= h * 2.2 and w < 500:
            if cv2.countNonZero(bw[y:y + h, x:x + w]) / (w * h) > 0.28:
                boxes.append((x, y, w, h))
    return boxes


def frame_metrics(frame: np.ndarray) -> dict:
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    small = cv2.resize(gray, (480, int(480 * gray.shape[0] / gray.shape[1])))
    lap = cv2.Laplacian(small, cv2.CV_64F).var()
    # テロップ・字幕らしさ：文字らしい矩形が2つ以上、または横に長い文字行がある
    boxes = text_boxes(gray)
    text_like = 1.0 if (len(boxes) >= 2 or any(b[2] >= 110 for b in boxes)) else 0.0
    sat = float(cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)[..., 1].mean())
    cx, cy, bw, bh, cov = subject_box(gray)
    return {"mean": float(small.mean()), "sharp": float(lap), "text": text_like, "sat": sat,
            "cx": cx, "cy": cy, "bw": bw, "bh": bh, "cov": cov, "small": small}


def analyze_video(path: Path, step: float = 0.5, max_samples: int = 600) -> dict:
    info = ffprobe(path)
    cap = cv2.VideoCapture(str(path))
    dur = info["duration"] or (cap.get(cv2.CAP_PROP_FRAME_COUNT) / max(cap.get(cv2.CAP_PROP_FPS), 1))
    step = max(step, dur / max_samples)
    samples, prev = [], None
    t = 0.0
    while t < dur:
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, frame = cap.read()
        if not ok:
            break
        m = frame_metrics(frame)
        diff = float(cv2.absdiff(m["small"], prev).mean()) if prev is not None else 0.0
        prev = m.pop("small")
        m.update({"t": t, "diff": diff})
        samples.append(m)
        t += step
    cap.release()
    return {"info": info, "samples": samples, "step": step}


def _sample_score(s: dict) -> float:
    if s["mean"] < 10:            # ほぼ黒
        return -5.0
    if s["text"] > 0.5:           # テロップ・タイトルカードらしい
        return -3.0
    sharp = min(s["sharp"] / 400.0, 2.0)
    bright = 1.0 - abs(s["mean"] - 90) / 120
    motion = min(s["diff"] / 6.0, 1.0) if s["diff"] < 40 else -1.0   # 激しすぎる＝カット
    color = min(s["sat"] / 80.0, 1.0)
    return 1.2 * sharp + 0.8 * bright + 0.6 * motion + 0.4 * color


def best_windows(analysis: dict, length: float, count: int = 3, avoid: list[tuple[float, float]] | None = None) -> list[dict]:
    """長さ length 秒の見どころ区間を最大 count 個返す（カット・黒・テロップを含まない）。"""
    s = analysis["samples"]
    step = analysis["step"]
    n = max(1, int(round(length / step)))
    if len(s) < n:
        if not s:
            return []
        n = len(s)
    scores = [_sample_score(x) for x in s]
    cuts = [x["diff"] >= 40 for x in s]
    cands = []
    for i in range(0, len(s) - n + 1):
        win = range(i, i + n)
        if any(cuts[j] for j in win if j != i):
            continue
        if min(scores[j] for j in win) < -1:
            continue
        sc = float(np.mean([scores[j] for j in win]))
        st = s[i]["t"]
        cands.append((sc, st, i))
    cands.sort(reverse=True)
    chosen = []
    for sc, st, i in cands:
        en = st + length
        if any(not (en <= a or st >= b) for a, b in (avoid or []) + [(c["start"], c["end"]) for c in chosen]):
            continue
        win = s[i:i + n]
        chosen.append({
            "start": st, "end": min(en, analysis["info"]["duration"]), "score": sc,
            "cx": float(np.median([w["cx"] for w in win])), "cy": float(np.median([w["cy"] for w in win])),
            "bw": float(np.max([w["bw"] for w in win])), "bh": float(np.max([w["bh"] for w in win])),
        })
        if len(chosen) >= count:
            break
    return chosen


def analyze_image(path: Path) -> dict:
    img = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"画像を読み込めません: {path}")
    h, w = img.shape[:2]
    m = frame_metrics(img)
    m.pop("small")
    score = 1.2 * min(m["sharp"] / 400.0, 2.0) + 0.6 * min(m["sat"] / 80.0, 1.0) + min(w, h) / 2000
    if m["mean"] < 8:
        score -= 3
    if m["text"] > 0.5:
        score -= 3
    return {"width": w, "height": h, "score": float(score), **m}


def framing(src_w: int, src_h: int, bw: float, bh: float, out_w: int = 1080, out_h: int = 1920) -> str:
    """'crop'（縦に切り抜き）か 'fit'（全体表示＋ぼかし背景）かを決める。
    縦に切り抜いたときの横幅比率より被写体が大きければ見切れるので fit。"""
    crop_ratio = (src_h * out_w / out_h) / src_w   # 切り抜き後に残る横幅の割合
    if crop_ratio >= 0.98:
        return "crop"
    if bw >= 0.999 and bh >= 0.999:   # 被写体＝画面全体（地表・雲など）：切り抜いても意味が通る
        return "crop"
    return "fit" if bw * 1.08 > crop_ratio else "crop"


def inner_content_rect(img_bgr: np.ndarray) -> tuple[int, int, int, int] | None:
    """モザイク画像の黒い欠け（ギザギザの縁）を除いた、内側の最大の長方形 (x, y, w, h) を返す。
    暗い宇宙に天体が浮かぶ画像（被写体が小さい）では None（トリミングしない）。"""
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    sc = 200 / max(h, w)
    small = cv2.resize(gray, (max(1, int(w * sc)), max(1, int(h * sc))), interpolation=cv2.INTER_AREA)
    mask = (small > 14).astype(np.uint8)
    cov = mask.mean()
    if cov < 0.55 or cov > 0.985:
        return None
    mask = cv2.erode(mask, np.ones((3, 3), np.uint8))
    # ヒストグラム法による最大長方形
    H_, W_ = mask.shape
    heights = np.zeros(W_, dtype=int)
    best = (0, 0, 0, 0, 0)
    for y in range(H_):
        heights = np.where(mask[y] > 0, heights + 1, 0)
        stack = []
        for x in range(W_ + 1):
            cur = heights[x] if x < W_ else 0
            start = x
            while stack and stack[-1][1] >= cur:
                sx, sh = stack.pop()
                area = sh * (x - sx)
                if area > best[0]:
                    best = (area, sx, y - sh + 1, x - sx, sh)
                start = sx
            stack.append((start, cur))
    area, x, y, bw, bh = best
    if area < 0.3 * H_ * W_:
        return None
    return int(x / sc), int(y / sc), int(bw / sc), int(bh / sc)
