"""動画の自動編集（FFmpeg + OpenCV + Pillow）。

1. 文ごとにシーンを作る（長い文は2シーンに分けてテンポを保つ）
2. 各シーンに素材と見どころ区間を割り当てる（同じ素材・同じ区間の連続を避ける）
3. 縦型化：被写体が収まるなら追従クロップ＋ゆっくりズーム、収まらないなら全体表示＋ぼかし背景
4. シーン間はクロスフェード（0.3秒）。切り替え時刻はナレーションの文の切れ目に合わせる
5. 字幕（アクセント句の時刻で同期・強調語の色変え）、図解（数値カード・大きさ比較）、
   映像の種類と出典ラベル、テーマ表示を重ねる
6. ナレーション＋BGM（自動ダッキング）＋効果音をミックスし、-14 LUFS に揃えて書き出す
"""
from __future__ import annotations

import json
import math
import random
import subprocess
from pathlib import Path

from PIL import Image

from . import analyze, assets as assets_mod, audio, graphics, license, log

L = log.get("render")
OV = 0.3          # クロスフェードの長さ
TAIL = 0.9        # 最後の余韻
FFMPEG = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]

VISUAL_LABEL = {"observation": "実際の観測映像", "falsecolor": "観測データの疑似カラー画像", "cg": "CG・可視化（観測データ等に基づく）",
                "illustration": "想像図（CG・イラスト）", "unknown": "NASA提供映像"}


def _run(cmd: list[str]) -> None:
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg エラー: {r.stderr[-1500:]}")


def plan_scenes(narr: dict, segments: list[dict], total: float) -> list[dict]:
    sents = narr["sentences"]
    cuts = [0.0] + [s["start"] for s in sents[1:]] + [total]
    scenes = []
    for i, s in enumerate(sents):
        a, b = cuts[i], cuts[i + 1]
        seg = segments[i]
        if b - a > 5.8 and seg["role"] != "hook":
            mid = a + (b - a) / 2
            # 区切りはアクセント句の境界に寄せる
            ph = [p for p in s["phrases"] if a + 1.5 < p[1] < b - 1.5]
            if ph:
                mid = min(ph, key=lambda p: abs(p[1] - mid))[1]
            scenes.append({"start": a, "end": mid, "seg": i, "part": 0})
            scenes.append({"start": mid, "end": b, "seg": i, "part": 1})
        else:
            scenes.append({"start": a, "end": b, "seg": i, "part": 0})
    return scenes


def assign_assets(scenes: list[dict], pool: list[dict], rng: random.Random) -> None:
    """シーンに素材を割り当てる。冒頭は品質の最も高い素材。隣り合うシーンは別素材。"""
    if not pool:
        raise ValueError("承認済みの素材がありません")
    best = max(pool, key=lambda a: a["quality_score"] + (0.5 if a["media_type"] == "video" else 0))
    used_windows: dict[str, list] = {}
    last = None
    order = [best] + [a for a in pool if a is not best]
    k = 0
    for sc in scenes:
        if sc is scenes[0]:
            a = best
        else:
            cands = [x for x in order if x["id"] != (last or {}).get("id")] or order
            a = cands[k % len(cands)]
            k += 1
        sc["asset"] = a
        last = a
        dur = sc["end"] - sc["start"] + OV
        if a["media_type"] == "video":
            an = assets_mod.load_analysis(Path(a["local_path"]))
            wins = analyze.best_windows(an, dur, count=1, avoid=used_windows.get(a["id"], []))
            if not wins:
                wins = analyze.best_windows(an, dur, count=1)
            if not wins:
                w = {"start": 0.0, "end": min(dur, an["info"]["duration"]), "cx": 0.5, "cy": 0.5, "bw": 1, "bh": 1}
            else:
                w = wins[0]
            used_windows.setdefault(a["id"], []).append((w["start"], w["end"]))
            sc["window"] = w
            sc["info"] = an["info"]
            sc["mode"] = analyze.framing(an["info"]["width"], an["info"]["height"], w["bw"], w["bh"])
        else:
            import cv2
            bgr = cv2.imread(a["local_path"], cv2.IMREAD_COLOR)
            rect = analyze.inner_content_rect(bgr)
            if rect:
                x, y, tw, th = rect
                bgr = bgr[y:y + th, x:x + tw]
                sc["trim"] = rect
            m = analyze.frame_metrics(bgr)
            hh, ww = bgr.shape[:2]
            sc["window"] = {"cx": m["cx"], "cy": m["cy"], "bw": m["bw"], "bh": m["bh"]}
            sc["info"] = {"width": ww, "height": hh}
            sc["mode"] = analyze.framing(ww, hh, m["bw"], m["bh"])
            if sc["mode"] == "crop":
                # 切り抜き範囲に黒い欠けが多いなら全体表示にする
                g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
                r = max(1080 / ww, 1920 / hh)
                cw, ch = int(1080 / r), int(1920 / r)
                x0 = int(min(max(m["cx"] * ww - cw / 2, 0), max(0, ww - cw)))
                y0 = int(min(max(m["cy"] * hh - ch / 2, 0), max(0, hh - ch)))
                win = g[y0:y0 + ch, x0:x0 + cw]
                if win.size and (win < 12).mean() > 0.2:
                    sc["mode"] = "fit"


def _grade() -> str:
    # 控えめなシネマティック調整（コントラスト・彩度・周辺減光）
    return "eq=contrast=1.06:saturation=1.10:brightness=-0.01,vignette=angle=PI/5"


def render_scene(sc: dict, idx: int, work: Path, st: dict, rng: random.Random) -> Path:
    W, H, fps = st["width"], st["height"], st["fps"]
    dur = sc["end"] - sc["start"] + OV
    out = work / f"scene_{idx:02d}.mp4"
    a = sc["asset"]
    w = sc["window"]
    zin = rng.random() < 0.75  # 主にズームイン、時々ズームアウト
    enc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p", "-r", str(fps), "-an"]
    if a["media_type"] == "video":
        src = ["-ss", f"{w['start']:.3f}", "-t", f"{dur:.3f}", "-i", a["local_path"]]
        z0, z1 = (1.04, 1.12) if zin else (1.12, 1.04)
        zexpr = f"({z0}+({z1}-{z0})*t/{dur:.3f})"
        if sc["mode"] == "crop":
            cx = min(max(w["cx"], 0.0), 1.0)
            cy = min(max(w["cy"], 0.0), 1.0)
            vf = (f"fps={fps},scale=w=-2:h='trunc({H}*{zexpr}/2)*2':eval=frame:flags=lanczos,"
                  f"crop={W}:{H}:x='max(0,min(iw-{W},{cx:.4f}*iw-{W}/2))':y='max(0,min(ih-{H},{cy:.4f}*ih-{H}/2))',"
                  f"setsar=1,{_grade()}")
            cmd = [*FFMPEG, *src, "-vf", vf, *enc, "-t", f"{dur:.3f}", str(out)]
        else:
            fz = f"(1.0+0.05*t/{dur:.3f})" if zin else f"(1.05-0.05*t/{dur:.3f})"
            fc = (f"[0:v]fps={fps},split=2[a][b];"
                  f"[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=28:2,"
                  f"eq=brightness=-0.18:saturation=0.9[bg];"
                  f"[b]scale=w='trunc({W}*{fz}/2)*2':h=-2:eval=frame:flags=lanczos[fg];"
                  f"[bg][fg]overlay=x='(W-w)/2':y='{int(H * 0.40)}-h/2':eval=frame,setsar=1,{_grade()}[v]")
            cmd = [*FFMPEG, *src, "-filter_complex", fc, "-map", "[v]", *enc, "-t", f"{dur:.3f}", str(out)]
    else:
        img = Image.open(a["local_path"]).convert("RGB")
        rect = sc.get("trim")
        if rect:
            x, y, tw, th = rect
            img = img.crop((x, y, x + tw, y + th))
        S = 1.5
        if sc["mode"] == "crop":
            r = max(W * S / img.width, H * S / img.height)
            big = img.resize((max(int(img.width * r), int(W * S)), max(int(img.height * r), int(H * S))), Image.LANCZOS)
            cx = int(min(max(w["cx"] * big.width - W * S / 2, 0), big.width - W * S))
            cy = int(min(max(w["cy"] * big.height - H * S / 2, 0), big.height - H * S))
            frame = big.crop((cx, cy, cx + int(W * S), cy + int(H * S)))
        else:
            frame = graphics.compose_fit_frame(img, W, H, S)
        still = sc.get("_still") or (out.with_suffix(".png"))
        frame.save(still)
        n = max(1, int(round(dur * fps)))
        if zin:
            z = f"1+0.10*on/{n}"
        else:
            z = f"1.10-0.10*on/{n}"
        vf = (f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={n}:s={W}x{H}:fps={fps},"
              f"setsar=1,{_grade()}")
        cmd = [*FFMPEG, "-loop", "1", "-framerate", str(fps), "-t", f"{dur:.3f}", "-i", str(still), "-vf", vf,
               *enc, "-t", f"{dur:.3f}", str(out)]
    _run(cmd)
    return out


def concat_xfade(clips: list[Path], scenes: list[dict], out: Path, fps: int) -> Path:
    if len(clips) == 1:
        clips[0].replace(out)
        return out
    inputs = []
    for c in clips:
        inputs += ["-i", str(c)]
    parts, prev = [], "[0:v]"
    for k in range(1, len(clips)):
        offset = scenes[k]["start"]
        lab = f"[x{k}]"
        parts.append(f"{prev}[{k}:v]xfade=transition=fade:duration={OV}:offset={offset:.3f}{lab}")
        prev = lab
    cmd = [*FFMPEG, *inputs, "-filter_complex", ";".join(parts), "-map", prev, "-c:v", "libx264", "-preset",
           "veryfast", "-crf", "16", "-pix_fmt", "yuv420p", "-r", str(fps), str(out)]
    _run(cmd)
    return out


def build_overlays(script: dict, narr: dict, scenes: list[dict], topic: dict, settings: dict, work: Path,
                   total: float) -> list[dict]:
    st = settings["subtitle"]
    items = []
    ovdir = work / "ov"
    ovdir.mkdir(exist_ok=True)
    # 字幕
    n = 0
    for i, s in enumerate(narr["sentences"]):
        seg = script["segments"][i]
        style = dict(st)
        if seg["role"] == "hook":
            style.update(font_size=int(st["font_size"] * 1.35), y_center=st["y_center"] - 120, max_chars_per_line=10)
        for ch in graphics.split_caption_chunks(s, int(style["max_chars_per_line"])):
            p, x, y = graphics.render_caption(ch["text"], seg.get("emphasis", []), style, ovdir / f"cap_{n:03d}.png")
            end = ch["end"] + (0.25 if ch["end"] < total - 0.5 else TAIL - 0.2)
            items.append({"png": p, "x": x, "y": y, "start": max(0, ch["start"] - 0.05), "end": end})
            n += 1
    # 字幕どうしが重ならないよう、前の字幕は次の字幕の開始までに消す
    for a, b in zip(items, items[1:]):
        a["end"] = max(a["start"] + 0.3, min(a["end"], b["start"]))
    # 図解（数値カード・大きさ比較）
    for i, s in enumerate(narr["sentences"]):
        ov = script["segments"][i].get("overlay")
        if not ov:
            continue
        if ov["type"] == "number":
            p, x, y = graphics.render_number_card(ov["value"], ov["label"], ovdir / f"num_{i}.png",
                                                  st.get("highlight_color", "#FFD25A"))
        elif ov["type"] == "compare":
            p, x, y = graphics.render_compare(ov["a"], ov["b"], float(ov["ratio"]), ovdir / f"cmp_{i}.png")
        else:
            continue
        items.append({"png": p, "x": x, "y": y, "start": s["start"] + 0.15, "end": s["end"] + 0.2})
    # テーマ表示（冒頭の導入が終わってから表示）
    label = topic["name"] if topic["category"] in topic["name"] else f"{topic['category']}｜{topic['name']}"
    p, x, y = graphics.render_label(label, ovdir / "label.png")
    t_label = narr["sentences"][1]["start"] if len(narr["sentences"]) > 1 else 2.0
    items.append({"png": p, "x": x, "y": y, "start": t_label, "end": total})
    # 映像の種類と出典（シーンごと）
    for k, sc in enumerate(scenes):
        a = sc["asset"]
        kind = VISUAL_LABEL.get(a.get("visual_kind") or "unknown", "NASA提供映像")
        text = f"{kind}｜{license.credit_line(a)}"
        p, x, y = graphics.render_tag(text[:48], ovdir / f"tag_{k:02d}.png")
        items.append({"png": p, "x": x, "y": y, "start": sc["start"] + 0.2, "end": min(total, sc["end"] + 0.1)})
    return items


def apply_overlays(base: Path, items: list[dict], audio_wav: Path, out: Path, settings: dict, total: float) -> Path:
    vs = settings["video"]
    fps = vs["fps"]
    inputs = ["-i", str(base), "-i", str(audio_wav)]
    fc = []
    prev = "[0:v]"
    for k, it in enumerate(items):
        idx = k + 2
        inputs += ["-loop", "1", "-framerate", str(fps), "-t", f"{it['end']:.3f}", "-i", str(it["png"])]
        fi = min(0.15, (it["end"] - it["start"]) / 3)
        fc.append(f"[{idx}:v]format=rgba,fade=t=in:st={it['start']:.3f}:d={fi:.3f}:alpha=1,"
                  f"fade=t=out:st={it['end'] - fi:.3f}:d={fi:.3f}:alpha=1[o{k}]")
        lab = f"[v{k}]"
        fc.append(f"{prev}[o{k}]overlay=x={it['x']}:y={it['y']}:eof_action=pass:"
                  f"enable='between(t,{it['start']:.3f},{it['end']:.3f})'{lab}")
        prev = lab
    fc.append(f"{prev}format=yuv420p,trim=0:{total:.3f},setpts=PTS-STARTPTS[vout]")
    script_file = out.with_suffix(".filter.txt")
    script_file.write_text(";\n".join(fc), encoding="utf-8")
    cmd = [*FFMPEG, *inputs, "-filter_complex_script", str(script_file), "-map", "[vout]", "-map", "1:a",
           "-c:v", "libx264", "-preset", vs.get("preset", "medium"), "-crf", str(vs.get("crf", 18)),
           "-profile:v", "high", "-pix_fmt", "yuv420p", "-r", str(fps),
           "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", "-t", f"{total:.3f}", str(out)]
    _run(cmd)
    return out


def render(script: dict, narr: dict, narr_wav: Path, topic: dict, pool: list[dict], settings: dict,
           work: Path, out: Path, seed: int) -> dict:
    rng = random.Random(seed)
    vs = settings["video"]
    total = round(narr["duration"] + TAIL, 3)
    scenes = plan_scenes(narr, script["segments"], total)
    assign_assets(scenes, pool, rng)
    clips = [render_scene(sc, i, work, vs, rng) for i, sc in enumerate(scenes)]
    base = concat_xfade(clips, scenes, work / "base.mp4", vs["fps"])
    # 音声
    a = settings["audio"]
    bgm = audio.make_bgm_file(work / "bgm.wav", total, topic.get("theme", ""), a.get("bgm_style", "auto"), seed)
    sfx = None
    if a.get("sfx", True):
        sfx = audio.make_sfx_file(work / "sfx.wav", total, [s["start"] for s in scenes[1:] if s["part"] == 0][:6], seed)
    mixed = audio.mix(narr_wav, bgm, sfx, work / "mix.wav", settings, total)
    items = build_overlays(script, narr, scenes, topic, settings, work, total)
    apply_overlays(base, items, mixed, out, settings, total)
    # プレビュー用のポスター画像（冒頭の見せ場）
    poster = out.with_suffix(".jpg")
    _run([*FFMPEG, "-ss", "1.2", "-i", str(out), "-frames:v", "1", "-q:v", "3", str(poster)])
    used = []
    for sc in scenes:
        used.append({"asset_id": sc["asset"]["id"], "start": sc["start"], "end": sc["end"], "mode": sc["mode"],
                     "window": {k: sc["window"].get(k) for k in ("start", "end", "cx", "cy")}})
    (work / "scenes.json").write_text(json.dumps(used, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"duration": total, "scenes": used, "poster": str(poster)}
