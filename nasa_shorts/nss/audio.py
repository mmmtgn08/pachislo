"""BGM・効果音の合成（著作権フリー：毎回プログラムで生成）とミックス。

BGM は宇宙ドキュメンタリー向けのアンビエント（持続音のパッド＋低音ドローン＋きらめき）。
テーマごとに調・コード進行・音色の明るさを変え、同じ曲の使い回しにならないようにする。
ミックスは ffmpeg: ナレーションに合わせて BGM を自動で下げ（サイドチェーン）、
最後にラウドネスを -14 LUFS（YouTube の基準付近）に揃え、トゥルーピーク -1.5 dBTP で音割れを防ぐ。
"""
from __future__ import annotations

import random
import subprocess
from pathlib import Path

import numpy as np
from scipy.signal import fftconvolve, lfilter

from .tts import write_wav

SR = 48000

STYLES = {
    # 名前: (コード進行[半音], 明るさ, テンポ感)
    "mystery":  ([[0, 3, 7, 10], [-4, 0, 3, 7], [-2, 2, 5, 9], [-5, -2, 2, 5]], 0.35, 1.0),
    "majestic": ([[0, 4, 7, 11], [-3, 0, 4, 7], [-7, -3, 0, 4], [-5, -1, 2, 7]], 0.55, 0.9),
    "tension":  ([[0, 3, 6, 10], [-1, 3, 6, 9], [-2, 1, 5, 8], [-1, 3, 6, 10]], 0.3, 1.1),
    "calm":     ([[0, 4, 7, 14], [-5, -1, 2, 9], [-3, 0, 4, 11], [-7, -3, 0, 7]], 0.5, 0.8),
}
THEME_STYLE = {"ブラックホール": "tension", "もしもシリーズ": "mystery", "宇宙から見た地球": "calm",
               "太陽・太陽フレア": "majestic", "惑星": "majestic", "月": "calm", "宇宙で発生する珍しい現象": "mystery"}


def _env(n: int, attack: float, release: float) -> np.ndarray:
    e = np.ones(n)
    a, r = int(attack * SR), int(release * SR)
    if a:
        e[:a] = np.linspace(0, 1, a) ** 2
    if r:
        e[-r:] *= np.linspace(1, 0, r) ** 2
    return e


def _onepole(x: np.ndarray, cutoff: float) -> np.ndarray:
    """1次ローパスフィルタ。"""
    from math import exp, pi
    a = exp(-2 * pi * cutoff / SR)
    return lfilter([1 - a], [1, -a], x)


def _reverb(x: np.ndarray, seconds: float = 2.4, mix: float = 0.35, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = int(seconds * SR)
    ir = rng.standard_normal(n) * np.exp(-np.linspace(0, 7, n))
    ir = _onepole(ir.astype(np.float64), 3500)
    ir /= np.sqrt(np.sum(ir ** 2))
    wet = fftconvolve(x, ir)[:len(x)]
    return (1 - mix) * x + mix * wet * 0.6


def bgm(duration: float, theme: str, style: str = "auto", seed: int | None = None) -> np.ndarray:
    rng = random.Random(seed)
    if style == "auto" or style not in STYLES:
        style = THEME_STYLE.get(theme, rng.choice(list(STYLES)))
    prog, bright, tempo = STYLES[style]
    root = 110.0 * 2 ** (rng.choice([-5, -3, -2, 0, 2]) / 12)   # A2 付近で調を変える
    n = int((duration + 1.0) * SR)
    t = np.arange(n) / SR
    out = np.zeros(n)
    chord_len = rng.choice([6.0, 7.5, 8.0]) / tempo
    nchords = int(np.ceil((duration + 1) / chord_len))
    order = list(range(len(prog)))
    if rng.random() < 0.5:
        order = order[1:] + order[:1]
    for ci in range(nchords):
        chord = prog[order[ci % len(order)]]
        s0 = int(ci * chord_len * SR)
        s1 = min(n, int((ci + 1) * chord_len * SR + 1.5 * SR))
        seg_t = t[s0:s1] - t[s0]
        seg = np.zeros(s1 - s0)
        for k, semi in enumerate(chord):
            f = root * 2 * 2 ** (semi / 12)
            det = 1 + rng.uniform(-0.003, 0.003)
            # パッド：わずかにずらしたサイン波の重ね合わせ＋ゆっくりした揺らぎ
            lfo = 1 + 0.25 * np.sin(2 * np.pi * rng.uniform(0.05, 0.12) * seg_t + rng.uniform(0, 6))
            tone = (np.sin(2 * np.pi * f * seg_t) + 0.5 * np.sin(2 * np.pi * f * det * 2 * seg_t) * bright
                    + 0.3 * np.sin(2 * np.pi * f * 0.5 * seg_t))
            seg += tone * lfo * (0.16 if k else 0.2)
        seg *= _env(len(seg), 2.2, 1.6)
        out[s0:s1] += seg
    # 低音ドローン
    out += 0.22 * np.sin(2 * np.pi * root * 0.5 * t) * (0.8 + 0.2 * np.sin(2 * np.pi * 0.07 * t))
    # きらめき（高音のまばらな音）
    for _ in range(int(duration / 2.5)):
        st = rng.uniform(1.0, duration)
        f = root * 8 * 2 ** (rng.choice([0, 3, 5, 7, 10, 12]) / 12)
        ln = int(2.5 * SR)
        s0 = int(st * SR)
        if s0 + ln >= n:
            continue
        tt = np.arange(ln) / SR
        out[s0:s0 + ln] += 0.05 * bright * np.sin(2 * np.pi * f * tt) * np.exp(-tt * 1.8)
    out = _reverb(out, 3.0, 0.45, seed=rng.randint(0, 9999))
    out *= _env(n, 1.5, 2.5)
    out /= (np.max(np.abs(out)) or 1)
    return (out * 0.7).astype(np.float32)


def whoosh(seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = int(0.9 * SR)
    noise = rng.standard_normal(n)
    x = np.linspace(0, 1, n)
    env = np.sin(np.pi * x ** 0.7) ** 2
    # 時間とともにこもり具合を変えた2帯域を混ぜて「スッ」と抜ける音に
    lo = _onepole(noise, 600)
    hi = noise - _onepole(noise, 2500)
    sig = (lo * (1 - x) + hi * x * 0.6) * env
    return (sig / (np.max(np.abs(sig)) or 1) * 0.5).astype(np.float32)


def impact(seed: int = 0) -> np.ndarray:
    n = int(1.6 * SR)
    t = np.arange(n) / SR
    f = 55 * np.exp(-t * 2.5) + 32
    boom = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 3.2)
    rng = np.random.default_rng(seed)
    click = _onepole(rng.standard_normal(n), 1800) * np.exp(-t * 30) * 0.6
    sig = _reverb(boom + click, 1.8, 0.3, seed)
    return (sig / (np.max(np.abs(sig)) or 1) * 0.6).astype(np.float32)


def build_sfx_track(duration: float, cut_times: list[float], seed: int) -> np.ndarray:
    n = int((duration + 1) * SR)
    track = np.zeros(n, dtype=np.float32)
    hit = impact(seed)
    track[: min(n, len(hit))] += hit[: n]
    for i, ct in enumerate(cut_times):
        w = whoosh(seed + i)
        s0 = max(0, int((ct - 0.45) * SR))
        e = min(n, s0 + len(w))
        track[s0:e] += w[: e - s0] * 0.55
    return track


def mix(narration_wav: Path, bgm_wav: Path, sfx_wav: Path | None, out_path: Path, settings: dict,
        duration: float) -> Path:
    a = settings["audio"]
    bgm_gain = 10 ** (a.get("bgm_volume_db", -22) / 20) * 2.2   # ダッキング前の基準音量
    inputs = ["-i", str(narration_wav), "-i", str(bgm_wav)]
    if sfx_wav:
        inputs += ["-i", str(sfx_wav)]
    filt = [
        "[0:a]aresample=48000,highpass=f=70,acompressor=threshold=0.25:ratio=2.5:attack=8:release=120,"
        "volume=1.0,asplit=2[nar][key]",
        f"[1:a]aresample=48000,volume={bgm_gain:.3f}[bgm]",
    ]
    if a.get("ducking", True):
        filt.append("[bgm][key]sidechaincompress=threshold=0.03:ratio=6:attack=60:release=450:makeup=1[bgmd]")
    else:
        filt.append("[bgm]anull[bgmd]")
    if sfx_wav:
        filt.append("[2:a]aresample=48000,volume=0.7[sfx]")
        filt.append("[nar][bgmd][sfx]amix=inputs=3:normalize=0:duration=first[m]")
    else:
        filt.append("[nar][bgmd]amix=inputs=2:normalize=0:duration=first[m]")
    lufs = a.get("target_lufs", -14)
    filt.append(f"[m]apad=whole_dur={duration:.3f},atrim=0:{duration:.3f}[pre]")
    premix = out_path.with_suffix(".pre.wav")
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *inputs, "-filter_complex", ";".join(filt),
           "-map", "[pre]", "-ac", "2", "-c:a", "pcm_s16le", str(premix)]
    subprocess.run(cmd, check=True)
    # 2パスのラウドネス正規化（1回目で測定 → 2回目で線形に補正）
    meas = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(premix), "-af",
                           f"loudnorm=I={lufs}:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"],
                          capture_output=True, text=True).stderr
    import json as _json
    import re as _re
    m = _json.loads(_re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", meas).group(0))
    ln = (f"loudnorm=I={lufs}:TP=-1.5:LRA=11:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
          f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true")
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(premix), "-af",
                    f"{ln},aresample=48000,afade=t=out:st={max(0, duration - 0.8):.3f}:d=0.8",
                    "-ac", "2", "-c:a", "pcm_s16le", str(out_path)], check=True)
    premix.unlink(missing_ok=True)
    return out_path


def make_bgm_file(path: Path, duration: float, theme: str, style: str, seed: int) -> Path:
    write_wav(path, bgm(duration, theme, style, seed), SR)
    return path


def make_sfx_file(path: Path, duration: float, cuts: list[float], seed: int) -> Path:
    write_wav(path, build_sfx_track(duration, cuts, seed), SR)
    return path
