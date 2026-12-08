"""台本生成。

方式は2つ。どちらも「検証済みの事実だけ」を材料にし、最後に同じ検証を通す。
  1. llm      : ローカル LLM（Ollama）が検証済み事実を言い換え・再構成する（無料・PC内で完結）
  2. template : 事実バンクの文を、導入パターン・事実の選択・順序・締めを変えて組み立てる（LLM 不要）
LLM の出力が検証に通らなければ template に切り替える（動画が止まらない）。

構成（25〜45秒）:
  hook(0〜2秒) → 疑問・驚き(〜8秒) → 解説(〜25秒) → 意外な事実(〜40秒) → 余韻
"""
from __future__ import annotations

import json
import random
import re

import requests

from . import db, factcheck, log

L = log.get("script")

BANNED = ["こんにちは", "どうも", "皆さん", "みなさん", "チャンネル登録", "高評価", "絶対に", "100%確実",
          "衝撃の真実", "閲覧注意", "NASAが隠", "陰謀", "ヤバすぎ"]
QUESTION_BRIDGES = ["なぜ、そんなことが起きるのでしょうか。", "その理由は、意外なところにあります。",
                    "実はこれ、ちゃんと理由があるんです。", "数字で見ると、もっと驚きます。", ""]
# 1文あたりの読み上げ速度の目安（文字/秒）。実際の長さは VOICEVOX 合成後に測って調整する
CHARS_PER_SEC = 7.2


def _hook_usage() -> dict:
    return db.kv_get("hook_usage", {}) or {}


def _pick_hook(topic: dict, rng: random.Random, perf: dict) -> tuple[str, int]:
    """過去の使用回数が少なく、成績の良い導入パターンを優先。"""
    usage = _hook_usage()
    scored = []
    for i, h in enumerate(topic["hooks"]):
        key = f"{topic['id']}:{i}"
        s = -usage.get(key, 0) * 1.0 + perf.get(key, 0.0) + rng.random() * 0.5
        scored.append((s, i, h))
    scored.sort(reverse=True)
    return scored[0][2], scored[0][1]


def estimate_seconds(sentences: list[str]) -> float:
    return sum(len(s) / CHARS_PER_SEC for s in sentences) + 0.3 * len(sentences)


def build_template(topic: dict, settings: dict, seed: int, perf: dict | None = None) -> dict:
    rng = random.Random(seed)
    perf = perf or {}
    facts = topic["facts"]
    if len(facts) < 3:
        raise ValueError(f"検証済みの事実が足りません（{topic['id']}: {len(facts)}件）")
    hook, hook_idx = _pick_hook(topic, rng, perf)
    vmin, vmax = settings["video"]["min_seconds"], settings["video"]["max_seconds"]
    target = settings["video"]["target_seconds"]
    ending = rng.choice(topic["endings"])
    bridge = rng.choice(QUESTION_BRIDGES)
    # 事実は順序を保つ（後ろほど意外な事実になるよう並べてある）。長さに合わせて数を決める
    best = None
    for k in range(len(facts), 2, -1):
        for _ in range(6):
            idx = sorted(rng.sample(range(len(facts)), k))
            if len(facts) - 1 not in idx and rng.random() < 0.7:
                continue  # 最後の「意外な事実」はなるべく残す
            chosen = [facts[i] for i in idx]
            sents = [hook] + ([bridge] if bridge else []) + [f["ja"] for f in chosen] + [ending]
            est = estimate_seconds(sents)
            if vmin + 2 <= est <= vmax - 3:
                if best is None or abs(est - target) < abs(best[0] - target):
                    best = (est, chosen, sents)
    if best is None:
        chosen = facts[:4]
        sents = [hook] + [f["ja"] for f in chosen] + [ending]
        best = (estimate_seconds(sents), chosen, sents)
    est, chosen, sents = best
    segments = [{"role": "hook", "text": hook, "emphasis": [], "fact": None}]
    if bridge:
        segments.append({"role": "bridge", "text": bridge, "emphasis": [], "fact": None})
    for i, f in enumerate(chosen):
        role = "twist" if i == len(chosen) - 1 else "explain"
        segments.append({"role": role, "text": f["ja"], "emphasis": f.get("emphasis", []), "fact": f,
                         "overlay": f.get("overlay")})
    segments.append({"role": "ending", "text": ending, "emphasis": [], "fact": None})
    return {"engine": "template", "topic_id": topic["id"], "hook_key": f"{topic['id']}:{hook_idx}",
            "segments": segments, "estimated_seconds": round(est, 1)}


# ---------------- ローカル LLM（Ollama） ----------------
PROMPT = """あなたは日本の科学ドキュメンタリーの構成作家です。YouTubeショート（縦型・{sec}秒前後）の日本語ナレーション台本を作ります。

# テーマ
{name}

# 使ってよい事実（これ以外の事実・数値を足してはいけません）
{facts}

# ルール
- 1文目は15文字以内の、スクロールを止める強い一言。挨拶や前置きは禁止
- 2文目で疑問や驚きを提示する
- 中盤は事実を分かりやすく解説。専門用語は短く言い換える
- 終盤に最も意外な事実を置き、最後は余韻のある一文で締める
- 数字は「使ってよい事実」にある数字だけを、算用数字で書く。数字を新しく計算・換算しない
- 誇張・断定しすぎ・クリックベイトは禁止。「〜と考えられています」など不確かさは原文どおり残す
- 全体で{min_s}〜{max_s}文、1文は40文字以内
- 毎回同じ言い回しにならないよう、語り口を工夫する

# 出力形式
台本の文だけを1行に1文ずつ、{min_s}〜{max_s}行で書く。番号・記号・説明・空行は書かない。
"""


def build_llm(topic: dict, settings: dict, seed: int) -> dict | None:
    llm = settings["llm"]
    if not llm.get("use_llm", True):
        return None
    facts = topic["facts"]
    fact_lines = "\n".join(f"[{i}] {f['ja']}（根拠: {f['evidence']}）" for i, f in enumerate(facts))
    prompt = PROMPT.format(name=topic["name"], facts=fact_lines, sec=settings["video"]["target_seconds"],
                           min_s=5, max_s=8)
    try:
        s = requests.Session()
        s.trust_env = False
        r = s.post(f"{llm['url'].rstrip('/')}/api/generate", timeout=llm.get("timeout_sec", 240), json={
            "model": llm["model"], "prompt": prompt, "stream": False,
            "options": {"temperature": 0.7, "seed": seed, "num_ctx": 4096, "num_predict": 700},
        })
        r.raise_for_status()
        raw = r.json()["response"]
        lines = [re.sub(r"^\s*(?:[-・*]|\d+[.)．、]|「)\s*", "", x).strip().rstrip("」") for x in raw.splitlines()]
        data = {"sentences": [x for x in lines if len(x) >= 4 and not x.startswith(("#", "台本", "テーマ"))]}
    except Exception as e:
        L.info("ローカルLLMを使えません（%s）。テンプレート方式で作成します。", e.__class__.__name__)
        return None
    sents = data.get("sentences") or []
    segments = []
    for i, s_ in enumerate(sents):
        if isinstance(s_, str):
            s_ = {"text": s_}
        if not isinstance(s_, dict):
            continue
        text = str(s_.get("text", "")).strip()
        if not text:
            continue
        fi = s_.get("fact")
        fact = facts[fi] if isinstance(fi, int) and 0 <= fi < len(facts) else _match_fact(text, facts)
        emph = [e for e in (s_.get("emphasis") or []) if isinstance(e, str) and e in text][:2]
        if not emph and fact:
            emph = [e for e in fact.get("emphasis", []) if e in text][:2]
        role = "hook" if i == 0 else ("ending" if i == len(sents) - 1 else ("twist" if i == len(sents) - 2 else "explain"))
        segments.append({"role": role, "text": text, "emphasis": emph, "fact": fact,
                         "overlay": fact.get("overlay") if fact and _overlay_fits(fact, text) else None})
    return {"engine": f"llm:{llm['model']}", "topic_id": topic["id"], "hook_key": f"{topic['id']}:llm",
            "segments": segments, "estimated_seconds": round(estimate_seconds([x["text"] for x in segments]), 1)}


def _bigrams(t: str) -> set:
    t = re.sub(r"[、。！？\s]", "", t)
    return {t[i:i + 2] for i in range(len(t) - 1)}


def _bigrams_score(a: str, b: str) -> float:
    ab, bb = _bigrams(a), _bigrams(b)
    return len(ab & bb) / min(len(ab), len(bb)) if ab and bb else 0.0


def _match_fact(text: str, facts: list[dict]) -> dict | None:
    """LLM が事実番号を返さなかった場合、文字の重なりで対応する事実を推定する。"""
    tb = _bigrams(text)
    best, score = None, 0.0
    for f in facts:
        fb = _bigrams(f["ja"])
        if not fb or not tb:
            continue
        sc = len(tb & fb) / min(len(tb), len(fb))
        if sc > score:
            best, score = f, sc
    return best if score >= 0.35 else None


def _overlay_fits(fact: dict, text: str) -> bool:
    ov = fact.get("overlay") or {}
    if ov.get("type") == "number":
        digits = re.sub(r"[^\d.]", "", ov.get("value", ""))
        return bool(digits) and digits in text.replace(",", "")
    return ov.get("type") == "compare"


def validate(script: dict, topic: dict, settings: dict) -> list[str]:
    """台本の検証。問題点のリストを返す（空なら合格）。"""
    problems = []
    segs = script["segments"]
    if len(segs) < 4:
        problems.append("文が少なすぎる")
    texts = [s["text"] for s in segs]
    full = "".join(texts)
    for b in BANNED:
        if b in full:
            problems.append(f"禁止表現: {b}")
    if segs and len(segs[0]["text"]) > 22:
        problems.append("導入の1文目が長すぎる（スクロールを止めにくい）")
    for t in texts:
        if len(t) > 48:
            problems.append(f"1文が長すぎる: {t[:20]}…")
    est = estimate_seconds(texts)
    if est < settings["video"]["min_seconds"] - 2 or est > settings["video"]["max_seconds"] + 2:
        problems.append(f"推定時間が範囲外: {est:.1f}秒")
    # 数値の照合：台本全体の数値が、テーマの根拠文（＋許可された換算値）に含まれること
    evid = [f["evidence"] for f in topic["facts"]]
    allowed = [float(k) for f in topic["facts"] for k in f.get("allow_numbers", {})]
    bad = factcheck.check_numbers(full, evid, allowed)
    if bad:
        problems.append(f"根拠のない数値: {bad}")
    # LLM の場合：事実に基づく文が十分にあるか
    if script["engine"].startswith("llm"):
        used = sum(1 for s in segs if s.get("fact"))
        if used < 3:
            problems.append("検証済み事実の使用が少ない")
        # 数字を含む文は、対応づけた事実そのものの根拠に同じ数字がなければ不合格
        # （例: 自転243日を「公転243日」と取り違える誤りを、少なくとも根拠のない組み合わせとして弾く）
        for sg in segs:
            if factcheck.numbers_ja(sg["text"]) and any(v not in (0, 1) for v in factcheck.numbers_ja(sg["text"])):
                f = sg.get("fact")
                if not f:
                    problems.append(f"数字を含む文に対応する事実がない: {sg['text'][:24]}")
                    continue
                al = [float(k) for k in f.get("allow_numbers", {})]
                if factcheck.check_numbers(sg["text"], [f["evidence"], f["ja"]], al):
                    problems.append(f"数字が対応する事実と一致しない: {sg['text'][:24]}")
                elif _bigrams_score(sg["text"], f["ja"]) < 0.5:
                    problems.append(f"数字を含む文が事実の言い換えとして離れすぎ: {sg['text'][:24]}")
        # 重複チェック（同じ文の繰り返し）
        if len(set(texts)) != len(texts):
            problems.append("同じ文の繰り返し")
    return problems


def generate(topic: dict, settings: dict, seed: int, perf: dict | None = None) -> dict:
    tries = []
    if settings["llm"].get("use_llm", True):
        for k in range(2):
            sc = build_llm(topic, settings, seed + k)
            if sc is None:
                break
            probs = validate(sc, topic, settings)
            if not probs:
                sc["validation"] = []
                return sc
            tries.append(probs)
            L.info("LLM台本が検証に不合格: %s", probs)
    sc = build_template(topic, settings, seed, perf)
    sc["validation"] = validate(sc, topic, settings)
    sc["llm_rejections"] = tries
    if sc["validation"]:
        raise ValueError(f"台本が検証に通りません: {sc['validation']}")
    return sc


def mark_hook_used(hook_key: str) -> None:
    u = _hook_usage()
    u[hook_key] = u.get(hook_key, 0) + 1
    db.kv_set("hook_usage", u)
