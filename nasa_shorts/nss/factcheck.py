"""科学的事実の確認。

1. 事実バンクの evidence（英文）が、出典ページの本文に実際に含まれているかを取得して照合する
2. 台本中の数値が、根拠テキストの数値と一致するか（±5%）を確認する
   - 英語: 1.3 million / 1,000 / 15 million / 97.77
   - 日本語: 130万 / 1億5000万 / 38万4400 / 1500万
確認できない事実・数値は「使わない」。推測で補わない。
"""
from __future__ import annotations

import html
import re
from datetime import datetime, timedelta, timezone

from . import db, log, net

L = log.get("factcheck")

_page_cache: dict[str, str] = {}


def normalize(text: str) -> str:
    t = html.unescape(text)
    t = (t.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
          .replace("–", "-").replace("—", "-").replace(" ", " "))
    t = re.sub(r"\s+", " ", t)
    return t.lower().strip()


def page_text(url: str) -> str:
    if url not in _page_cache:
        raw = net.get_text(url)
        raw = re.sub(r"<script.*?</script>|<style.*?</style>", " ", raw, flags=re.S | re.I)
        raw = re.sub(r"<[^>]+>", " ", raw)
        _page_cache[url] = normalize(raw)
    return _page_cache[url]


def verify_evidence(source: str, evidence: str, max_age_days: int = 30) -> bool:
    """結果は30日間キャッシュ。ページ取得失敗時は前回の成功結果があればそれを使う。"""
    with db.connect() as con:
        r = con.execute("SELECT ok, checked_at FROM factchecks WHERE source=? AND evidence=?",
                        (source, evidence)).fetchone()
    if r:
        age = datetime.now(timezone.utc) - datetime.fromisoformat(r["checked_at"])
        if age < timedelta(days=max_age_days):
            return bool(r["ok"])
    try:
        ok = normalize(evidence) in page_text(source)
    except Exception as e:  # 通信エラー
        L.warning("出典ページを取得できません: %s (%s)", source, e)
        return bool(r and r["ok"])
    with db.connect() as con:
        con.execute("INSERT INTO factchecks(source, evidence, ok, checked_at) VALUES (?,?,?,?) "
                    "ON CONFLICT(source, evidence) DO UPDATE SET ok=excluded.ok, checked_at=excluded.checked_at",
                    (source, evidence, int(ok), db.now_utc()))
    if not ok:
        L.warning("根拠文が出典に見つかりません: %s / %s", source, evidence)
    return ok


# ---------------- 数値の抽出と照合 ----------------
_EN_SCALE = {"thousand": 1e3, "million": 1e6, "billion": 1e9, "trillion": 1e12}
_EN_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
             "twice": 2, "hundred": 100}


def numbers_en(text: str) -> list[float]:
    out = []
    for m in re.finditer(r"(\d[\d,]*(?:\.\d+)?)\s*(thousand|million|billion|trillion)?", text, flags=re.I):
        v = float(m.group(1).replace(",", ""))
        if m.group(2):
            v *= _EN_SCALE[m.group(2).lower()]
        out.append(v)
    for w, v in _EN_WORDS.items():
        if re.search(rf"\b{w}\b", text, flags=re.I):
            out.append(float(v))
    return out


def numbers_ja(text: str) -> list[float]:
    """日本語の台本から数値を取り出す。"1億5000万" → 150000000, "38万4400" → 384400"""
    t = text.replace(",", "").replace("，", "")
    t = t.translate(str.maketrans("０１２３４５６７８９．", "0123456789."))
    out = []
    pat = re.compile(r"(?:(\d+(?:\.\d+)?)兆)?(?:(\d+(?:\.\d+)?)億)?(?:(\d+(?:\.\d+)?)万)?(\d+(?:\.\d+)?)?")
    for m in pat.finditer(t):
        if not m.group(0):
            continue
        cho, oku, man, rest = (float(g) if g else 0.0 for g in m.groups())
        v = cho * 1e12 + oku * 1e8 + man * 1e4 + rest
        out.append(v)
    return out


def _close(a: float, b: float, tol: float = 0.05) -> bool:
    if a == b:
        return True
    return b != 0 and abs(a - b) / abs(b) <= tol


def check_numbers(script_text: str, evidence_texts: list[str], allowed: list[float] | None = None) -> list[float]:
    """台本の数値のうち、根拠テキストに対応するものがない数値を返す（空なら合格）。
    1 は「1日」「1周」など単位的な用法が多いため対象外。"""
    pool = []
    for e in evidence_texts:
        pool += numbers_en(e)
        pool += numbers_ja(e)
    pool += allowed or []
    bad = []
    for v in numbers_ja(script_text):
        if v in (0, 1):
            continue
        if not any(_close(v, p) for p in pool):
            bad.append(v)
    return bad


def verify_topic(topic: dict) -> dict:
    """事実バンクの1テーマを検証し、使える事実だけを残したテーマを返す。"""
    ok_facts = []
    for f in topic["facts"]:
        if not verify_evidence(f["source"], f["evidence"]):
            continue
        allowed = [float(k) for k in f.get("allow_numbers", {})]
        bad = check_numbers(f["ja"], [f["evidence"]], allowed)
        if bad:
            L.warning("[%s] 数値が根拠と一致しません: %s → %s", topic["id"], f["ja"], bad)
            continue
        ok_facts.append(f)
    t = dict(topic)
    t["facts"] = ok_facts
    return t
