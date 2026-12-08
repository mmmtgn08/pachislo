"""字幕・図解の描画（Pillow）。各要素は「必要最小限の大きさの透過PNG＋配置座標」で返す。

画面設計（1080x1920）:
  - 上 0〜240px と 下 1540px〜、右 940px〜（y 900〜1700）は Shorts の UI と重なるので文字を置かない
  - 字幕: 中心 y≈1240、横幅 800px 以内（x 100〜900）
  - 図解: y 330〜1000 の上半分
  - 映像の種類・出典ラベル: y≈1440 の左下
"""
from __future__ import annotations

import math
import platform
import re
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H = 1080, 1920
SAFE_X0, SAFE_X1 = 90, 910

FONT_CANDIDATES_BOLD = [
    # Windows
    "C:/Windows/Fonts/BIZ-UDGothicB.ttc", "C:/Windows/Fonts/YuGothB.ttc", "C:/Windows/Fonts/meiryob.ttc",
    # Linux
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
    # macOS
    "/System/Library/Fonts/ヒラギノ角ゴシック W7.ttc",
]
FONT_CANDIDATES_REG = [
    "C:/Windows/Fonts/BIZ-UDGothicR.ttc", "C:/Windows/Fonts/YuGothM.ttc", "C:/Windows/Fonts/meiryo.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/System/Library/Fonts/ヒラギノ角ゴシック W4.ttc",
]


@lru_cache(maxsize=None)
def font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    for p in (FONT_CANDIDATES_BOLD if bold else FONT_CANDIDATES_REG):
        if Path(p).exists():
            # Noto CJK の ttc は index で言語が変わる（JP は 0）
            return ImageFont.truetype(p, size, index=0)
    raise FileNotFoundError("日本語フォントが見つかりません（Windows なら BIZ UDゴシック / 游ゴシック / メイリオ）")


def hex_rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


# ---------------- 字幕 ----------------
_BREAK_AFTER = "、。！？…）」"
_NO_START = "、。！？ぁぃぅぇぉっゃゅょゎんァィゥェォッャュョヮンー）」％%"


_PARTICLES = ("は", "が", "を", "に", "で", "と", "も", "の", "へ", "や", "から", "まで", "より", "ので", "けど", "ても")


def _break_score(text: str, i: int) -> float:
    """text[:i] と text[i:] の間で改行するときの良さ（大きいほど良い）。"""
    if i <= 0 or i >= len(text):
        return -99
    if text[i] in _NO_START:
        return -99
    prev = text[:i]
    if prev[-1] in "、。！？…":
        return 3.0
    if prev[-1] in "」）":
        return 2.5
    if text[i] in "もはがをにの" and any(prev.endswith(p) for p in ("より", "で", "に", "と", "へ", "から", "まで")):
        return -3   # 「よりも」「では」「には」などの途中
    for p in sorted(_PARTICLES, key=len, reverse=True):
        if prev.endswith(p):
            # 「の」は名詞句の途中で切れやすいので弱め。ひらがなの後の1文字助詞は語の一部の可能性がある
            if p == "の":
                return 1.0
            if len(p) == 1 and len(prev) >= 2 and "\u3040" <= prev[-2] <= "\u309f":
                return 0.3
            return 2.0
    # 漢字→ひらがな、カタカナ→漢字などの字種の変わり目
    def kind(c):
        if "\u3040" <= c <= "\u309f":
            return "h"
        if "\u30a0" <= c <= "\u30ff":
            return "k"
        if c.isdigit() or c in ".%":
            return "d"
        return "c"
    if kind(prev[-1]) == "d" or kind(text[i]) == "d":
        return -5   # 数字の途中や直後の単位との間では切らない
    if kind(prev[-1]) == "h" and kind(text[i]) != "h":
        return 0.8
    if kind(prev[-1]) == kind(text[i]):
        return -2.0   # 漢字熟語・カタカナ語・ひらがな語の途中
    return 0.0


def best_break(text: str, lo: int, hi: int, ideal: float) -> int:
    best_i, best = None, -1e9
    for i in range(max(1, lo), min(len(text) - 1, hi) + 1):
        sc = _break_score(text, i) - abs(i - ideal) * 0.35
        if sc > best:
            best, best_i = sc, i
    return best_i if best_i is not None else int(ideal)


def wrap_ja(text: str, max_chars: int, _depth: int = 0) -> list[str]:
    """日本語の折り返し。行の長さをそろえつつ、句読点・助詞の後で改行し、行頭禁則を守る。"""
    text = text.strip()
    if len(text) <= max_chars + (2 if _depth else 1):
        return [text]
    n_lines = -(-len(text) // max_chars)
    ideal = len(text) / n_lines
    slack = max_chars + 2   # 2文字までのはみ出しはフォント縮小で吸収する
    lo = max(1, len(text) - slack * (n_lines - 1))
    hi = min(len(text) - 1, slack)
    best_i = best_break(text, lo, hi, ideal)
    return [text[:best_i]] + wrap_ja(text[best_i:], max_chars, _depth + 1)


def split_caption_chunks(sentence: dict, max_chars: int, max_lines: int = 2) -> list[dict]:
    """1文を字幕ブロックに分ける。VOICEVOX のアクセント句の時刻を使って同期させる。"""
    text = sentence["text"]
    limit = max_chars * max_lines
    if len(text) <= limit:
        return [{"text": text, "start": sentence["start"], "end": sentence["end"]}]
    # 読点で区切り、limit を超えないように結合
    parts = [p for p in re.split(r"(?<=[、。！？])", text) if p]
    blocks, cur = [], ""
    for p in parts:
        if cur and len(cur) + len(p) > limit:
            blocks.append(cur)
            cur = p
        else:
            cur += p
    if cur:
        blocks.append(cur)
    # 句読点がなく長すぎるブロックは、自然な切れ目で2つに分ける
    fixed = []
    for b in blocks:
        while len(b) > limit + 2:
            i = best_break(b, len(b) // 3, len(b) * 2 // 3, len(b) / 2)
            fixed.append(b[:i])
            b = b[i:]
        fixed.append(b)
    blocks = fixed
    # 文字数比で時間を割り振る（モーラ数とほぼ比例）
    total = sum(len(b) for b in blocks)
    t, out = sentence["start"], []
    span = sentence["end"] - sentence["start"]
    for b in blocks:
        d = span * len(b) / total
        out.append({"text": b, "start": t, "end": t + d})
        t += d
    return out


def render_caption(text: str, emphasis: list[str], st: dict, out: Path) -> tuple[Path, int, int]:
    size = int(st.get("font_size", 64))
    f = font(size, True)
    stroke = int(st.get("stroke_width", 7))
    base = hex_rgb(st.get("text_color", "#FFFFFF"))
    hi = hex_rgb(st.get("highlight_color", "#FFD25A"))
    lines = wrap_ja(text, int(st.get("max_chars_per_line", 13)))
    max_w = SAFE_X1 - SAFE_X0 - 2 * stroke - 40
    while max(f.getlength(l) for l in lines) > max_w and size > 36:
        size -= 2
        f = font(size, True)
    # 強調語の位置（文字単位）
    marks = [False] * len(text)
    for w in sorted(emphasis or [], key=len, reverse=True):
        for m in re.finditer(re.escape(w), text):
            for k in range(m.start(), m.end()):
                marks[k] = True
    line_h = int(size * 1.32)
    pad = 28
    widths = [int(f.getlength(l)) for l in lines]
    bw = max(widths) + pad * 2 + stroke * 2
    bh = line_h * len(lines) + pad * 2
    img = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    if st.get("box_opacity", 0) > 0:
        box = Image.new("RGBA", (bw, bh), (0, 0, 0, int(255 * st["box_opacity"])))
        mask = Image.new("L", (bw, bh), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, bw - 1, bh - 1], radius=24, fill=255)
        img.paste(box, (0, 0), mask)
    # やわらかい影（読みやすさ）
    shadow = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    d = ImageDraw.Draw(img)
    idx = 0
    for li, line in enumerate(lines):
        x = (bw - widths[li]) / 2
        y = pad + li * line_h
        sd.text((x + 3, y + 5), line, font=f, fill=(0, 0, 0, 170), stroke_width=stroke + 2, stroke_fill=(0, 0, 0, 170))
        for ch in line:
            pos = text.find(ch, idx) if idx < len(text) else -1
            if pos >= 0:
                idx = pos + 1
            col = hi if (pos >= 0 and marks[pos]) else base
            d.text((x, y), ch, font=f, fill=col + (255,), stroke_width=stroke, stroke_fill=(10, 10, 14, 255))
            x += f.getlength(ch)
    shadow = shadow.filter(ImageFilter.GaussianBlur(6))
    final = Image.alpha_composite(shadow, img)
    final.save(out)
    cx = (SAFE_X0 + SAFE_X1) // 2
    y_center = int(st.get("y_center", 1240))
    return out, cx - bw // 2, y_center - bh // 2


# ---------------- 図解 ----------------
def render_number_card(value: str, label: str, out: Path, accent: str = "#FFD25A") -> tuple[Path, int, int]:
    fv = font(150, True)
    fl = font(40, False)
    vw = int(fv.getlength(value))
    lw = int(fl.getlength(label))
    bw = min(max(vw, lw) + 120, 840)
    bh = 330
    img = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    panel = Image.new("RGBA", (bw, bh), (8, 10, 18, 150))
    mask = Image.new("L", (bw, bh), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, bw - 1, bh - 1], radius=28, fill=255)
    img.paste(panel, (0, 0), mask)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, bw - 1, bh - 1], radius=28, outline=(255, 255, 255, 60), width=2)
    d.line([(bw // 2 - 40, 250), (bw // 2 + 40, 250)], fill=hex_rgb(accent) + (255,), width=4)
    # 値が長すぎる場合は縮小
    size = 150
    while fv.getlength(value) > bw - 60 and size > 70:
        size -= 10
        fv = font(size, True)
    vw = int(fv.getlength(value))
    d.text(((bw - vw) / 2, 50 + (150 - size) / 2), value, font=fv, fill=hex_rgb(accent) + (255,),
           stroke_width=3, stroke_fill=(0, 0, 0, 200))
    d.text(((bw - lw) / 2, 268), label, font=fl, fill=(235, 238, 245, 255))
    img.save(out)
    return out, (SAFE_X0 + SAFE_X1) // 2 - bw // 2, 380


def render_compare(a: str, b: str, ratio: float, out: Path) -> tuple[Path, int, int]:
    """大きさ比較の図（直径比）。b が大きい方。"""
    bw, bh = 820, 620
    img = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    panel = Image.new("RGBA", (bw, bh), (8, 10, 18, 140))
    mask = Image.new("L", (bw, bh), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, bw - 1, bh - 1], radius=28, fill=255)
    img.paste(panel, (0, 0), mask)
    d = ImageDraw.Draw(img)
    big = 440
    small = max(6, big / ratio)
    cx_b, cy = bw * 0.62, bh * 0.48
    # 大きい天体：グラデーション風
    for k in range(30, 0, -1):
        r = big / 2 * k / 30
        c = int(200 + 55 * (1 - k / 30))
        d.ellipse([cx_b - r, cy - r, cx_b + r, cy + r], fill=(c, int(c * 0.72), int(c * 0.35), 255))
    cx_s = bw * 0.14
    d.ellipse([cx_s - small / 2, cy - small / 2, cx_s + small / 2, cy + small / 2], fill=(90, 160, 255, 255),
              outline=(255, 255, 255, 255), width=1 if small < 20 else 2)
    fl = font(40, True)
    fs = font(34, False)
    d.text((cx_s - fl.getlength(a) / 2, cy + max(small / 2, 8) + 18), a, font=fl, fill=(255, 255, 255, 255))
    d.text((cx_b - fl.getlength(b) / 2, cy + big / 2 + 16), b, font=fl, fill=(255, 255, 255, 255))
    note = f"直径の比  1 : {ratio:g}"
    d.text(((bw - fs.getlength(note)) / 2, 22), note, font=fs, fill=(255, 210, 90, 255))
    img.save(out)
    return out, (SAFE_X0 + SAFE_X1) // 2 - bw // 2, 330


def render_tag(text: str, out: Path) -> tuple[Path, int, int]:
    """映像の種類と出典（例: 『実際の観測映像｜NASA/JPL-Caltech』）。"""
    f = font(30, False)
    tw = int(f.getlength(text))
    bw, bh = min(tw + 40, 820), 52
    img = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, bw - 1, bh - 1], radius=10, fill=(0, 0, 0, 120))
    d.text((20, 8), text, font=f, fill=(230, 232, 238, 235))
    img.save(out)
    return out, SAFE_X0 - 30, 1440


def render_label(text: str, out: Path) -> tuple[Path, int, int]:
    """画面上部の小さなテーマ表示（例: 『木星｜大赤斑』）。"""
    f = font(38, True)
    tw = int(f.getlength(text))
    bw, bh = tw + 56, 64
    img = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, bw - 1, bh - 1], radius=32, fill=(10, 12, 20, 150), outline=(255, 255, 255, 70), width=2)
    d.text((28, 9), text, font=f, fill=(255, 255, 255, 240))
    img.save(out)
    return out, (SAFE_X0 + SAFE_X1) // 2 - bw // 2, 250


def compose_fit_frame(src: Image.Image, out_w: int = 1080, out_h: int = 1920, scale: float = 1.0,
                      y_center: float = 0.40) -> Image.Image:
    """被写体が見切れないよう全体を表示し、背景は同じ画像の拡大ぼかしで埋める（静止画用）。"""
    src = src.convert("RGB")
    W2, H2 = int(out_w * scale), int(out_h * scale)
    bg = src.copy()
    r = max(W2 / bg.width, H2 / bg.height)
    bg = bg.resize((int(bg.width * r) + 1, int(bg.height * r) + 1), Image.LANCZOS)
    bg = bg.crop(((bg.width - W2) // 2, (bg.height - H2) // 2, (bg.width - W2) // 2 + W2, (bg.height - H2) // 2 + H2))
    bg = bg.filter(ImageFilter.GaussianBlur(40))
    bg = Image.blend(bg, Image.new("RGB", bg.size, (0, 0, 0)), 0.55)
    r2 = min(W2 / src.width, H2 * 0.62 / src.height)
    fg = src.resize((int(src.width * r2), int(src.height * r2)), Image.LANCZOS)
    y = int(H2 * y_center - fg.height / 2)
    bg.paste(fg, ((W2 - fg.width) // 2, max(0, y)))
    return bg
