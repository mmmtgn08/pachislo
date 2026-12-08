"""書き出した動画の自動品質審査。1つでも fail があれば投稿しない。"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from . import analyze


def _ffmpeg_detect(path: Path, af: str | None = None, vf: str | None = None) -> str:
    cmd = ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path)]
    if vf:
        cmd += ["-vf", vf]
    if af:
        cmd += ["-af", af]
    cmd += ["-f", "null", "-"]
    return subprocess.run(cmd, capture_output=True, text=True).stderr


def check(path: Path, settings: dict, script: dict, assets: list[dict]) -> dict:
    vs = settings["video"]
    res = {"checks": [], "passed": True}

    def add(name: str, ok: bool, detail: str, level: str = "fail"):
        res["checks"].append({"name": name, "ok": ok, "detail": detail, "level": level if not ok else "ok"})
        if not ok and level == "fail":
            res["passed"] = False

    info = analyze.ffprobe(path)
    add("解像度", (info["width"], info["height"]) == (vs["width"], vs["height"]), f"{info['width']}x{info['height']}")
    add("フレームレート", info["fps"] >= 29.9, f"{info['fps']:.2f}fps")
    add("動画の長さ", vs["min_seconds"] <= info["duration"] <= min(vs["max_seconds"] + 1, 60),
        f"{info['duration']:.1f}秒（{vs['min_seconds']}〜{vs['max_seconds']}秒）")
    add("音声トラック", info["has_audio"], "あり" if info["has_audio"] else "なし")
    add("ファイルサイズ", 2_000_000 < info["size"] < 400_000_000, f"{info['size'] / 1e6:.1f}MB")

    # 黒画面（0.5秒以上）
    log = _ffmpeg_detect(path, vf="blackdetect=d=0.5:pix_th=0.08")
    blacks = re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", log)
    add("黒画面", not blacks, "なし" if not blacks else f"{len(blacks)}箇所: {blacks[:3]}")

    # 無音（ナレーション途中の 1.2 秒以上の無音）
    log = _ffmpeg_detect(path, af="silencedetect=noise=-45dB:d=1.2")
    sil = [(float(a), float(b)) for a, b in re.findall(r"silence_start: ([\d.]+)[\s\S]*?silence_end: ([\d.]+)", log)]
    sil = [s for s in sil if s[0] < info["duration"] - 1.5]
    add("無音区間", not sil, "なし" if not sil else f"{sil[:3]}")

    # ラウドネス・ピーク（音割れ）
    log = _ffmpeg_detect(path, af="ebur128=peak=true")
    m_i = re.findall(r"I:\s+(-?[\d.]+) LUFS", log)
    m_p = re.findall(r"Peak:\s+(-?[\d.]+) dBFS", log)
    lufs = float(m_i[-1]) if m_i else None
    peak = float(m_p[-1]) if m_p else None
    target = settings["audio"].get("target_lufs", -14)
    add("ラウドネス", lufs is not None and abs(lufs - target) <= 2.5, f"{lufs} LUFS（目標 {target}）")
    add("音割れ（トゥルーピーク）", peak is not None and peak <= -0.5, f"{peak} dBFS")

    # 権利：使用素材がすべて approved か
    bad = [a["id"] for a in assets if a.get("license_status") != "approved"]
    add("素材の権利確認", not bad, "すべて承認済み" if not bad else f"未承認: {bad}")

    # 台本検証の結果
    add("台本の事実確認", not script.get("validation"), "合格" if not script.get("validation") else str(script["validation"]))

    # 素材の多様性（同じ素材ばかりにならない）
    ids = {a["id"] for a in assets}
    add("素材の種類", len(ids) >= 2, f"{len(ids)}種類", level="warn")
    return res
