"""タイトル・説明欄・ハッシュタグ・クレジットの自動生成。"""
from __future__ import annotations

import random

from . import license

BASE_TAGS = ["宇宙", "NASA", "天文", "科学", "宇宙の不思議", "Shorts"]
CATEGORY_TAGS = {
    "太陽": ["太陽", "太陽フレア"], "木星": ["木星", "惑星"], "土星": ["土星", "惑星"], "火星": ["火星", "惑星"],
    "月": ["月"], "金星": ["金星", "惑星"], "ブラックホール": ["ブラックホール"], "地球": ["地球", "宇宙から見た地球"],
    "海王星": ["海王星", "惑星"], "天王星": ["天王星", "惑星"], "土星の衛星": ["エンケラドス", "土星"], "水星": ["水星", "惑星"],
}


def title_for(topic: dict, script: dict, rng: random.Random, assets: list[dict] | None = None) -> str:
    """タイトルは事実バンクの候補から（内容と一致するものだけを用意している）。100文字制限。
    「撮影」「映像」をうたうタイトルは、使用素材の過半数が実際の観測映像の場合だけ使う。"""
    cands = list(topic.get("title_candidates") or [topic["name"]])
    if assets is not None:
        obs = sum(1 for a in assets if a.get("visual_kind") in ("observation", "falsecolor"))
        if obs * 2 < len(assets):
            cands = [c for c in cands if "撮影" not in c and "映像" not in c and "本当の姿" not in c] or [topic["name"]]
    # タイトル中の数値は、事実バンクの文に同じ数値があるものだけ（誇張・根拠のない数字を防ぐ）
    from .factcheck import numbers_ja
    fact_nums = set()
    for f in topic.get("facts", []):
        fact_nums |= set(numbers_ja(f["ja"]))
    cands = [c for c in cands if all(n in fact_nums for n in numbers_ja(c) if n not in (0, 1))] or [topic["name"]]
    t = rng.choice(cands)
    return t[:90]


def description_for(video_id: str, topic: dict, script: dict, assets: list[dict], narr: dict) -> str:
    lines = []
    facts = [s["fact"] for s in script["segments"] if s.get("fact")]
    lines.append(f"{topic['name']}を、NASAの公開映像と解説でまとめました。")
    lines.append("")
    # 出典（科学的情報）
    lines.append("■ 参考資料（数値・事実の出典）")
    seen = set()
    for f in facts:
        if f["source"] not in seen:
            seen.add(f["source"])
            lines.append(f"・{f['source']}")
    lines.append("")
    lines.append("■ 映像素材")
    for a in assets:
        kind = {"observation": "観測映像", "cg": "CG・可視化", "illustration": "想像図", "falsecolor": "疑似カラー画像"}.get(a.get("visual_kind"), "映像")
        lines.append(f"・{a['title'][:60]}（{kind}）Credit: {license.credit_line(a)}")
        lines.append(f"  {a['page_url']}")
    lines.append("")
    lines.append("※ 映像はNASAが公開している素材を編集して使用しています。NASAはこの動画・チャンネルを推奨・後援していません。")
    lines.append("※ CG・可視化・想像図は画面左下に表示しています。")
    lines.append("")
    lines.append("■ クレジット")
    lines.append(narr["license"]["credit"] if narr.get("license") else "VOICEVOX")
    lines.append("BGM・効果音：オリジナル（プログラムで生成）")
    lines.append("")
    tags = hashtags(topic)
    lines.append(" ".join("#" + t for t in tags[:3]))
    lines.append("")
    lines.append(f"管理ID: {video_id}")   # 二重投稿の検出に使う（削除しないでください）
    return "\n".join(lines)[:4900]


def hashtags(topic: dict) -> list[str]:
    tags = ["宇宙"] + CATEGORY_TAGS.get(topic["category"], [topic["category"]]) + ["Shorts"]
    out = []
    for t in tags:
        if t not in out:
            out.append(t)
    return out


def tags_for(topic: dict) -> list[str]:
    tags = CATEGORY_TAGS.get(topic["category"], [topic["category"]]) + BASE_TAGS
    out = []
    for t in tags:
        if t not in out:
            out.append(t)
    return out[:15]
