"""素材の権利判定。

根拠: NASA Images and Media Usage Guidelines (https://www.nasa.gov/nasa-brand-center/images-and-media/)
  - NASA の素材は一般に米国で著作権の対象外。事実に基づく利用で推奨を示唆しなければ許可不要。出典として NASA を明記する。
  - NASA サイト上の第三者の著作物は、著作権者名が表示され、NASA の利用は他者に権利を与えない。
  - NASA のロゴ・記章、NASA 職員（宇宙飛行士を含む）の肖像を含む素材は、商用・宣伝目的では許可が必要な場合がある。
  - 識別可能な人物を含む素材の商用利用は、本人の肖像権・パブリシティ権を侵害するおそれがある。

自動判定の方針（安全側に倒す）:
  approved : クレジットが NASA 関連組織のみで、著作権表示・人物・ロゴの兆候がない
  pending  : 判断材料が足りない／NASA 以外の共同クレジットがある／人物が写っている可能性 → 管理画面で人が確認
  rejected : 著作権表示、報道写真・ストック写真、ロゴ・記章、インタビュー映像など
"""
from __future__ import annotations

import re

NASA_ORGS = [
    "nasa", "jpl", "caltech", "goddard", "gsfc", "jsc", "johnson space center", "kennedy", "ksc", "marshall",
    "msfc", "ames", "arc", "langley", "larc", "glenn", "grc", "armstrong", "afrc", "stennis", "ssc",
    "hq", "headquarters", "scientific visualization studio", "svs", "conceptual image lab", "earth observatory",
    "msss", "malin space science systems", "jhuapl", "johns hopkins", "apl", "swri", "southwest research institute",
    "space science institute", "university of arizona", "lunar reconnaissance orbiter", "sdo", "lockheed martin",
    "arizona state university", "usgs", "noaa", "ball aerospace", "carnegie institution", "caltech",
    "jpl-caltech", "esa/hubble", "stsci", "msss", "university of arizona", "asu",
]
# 上記の機関は NASA ミッションの共同運用者として NASA のクレジットに頻出する。
# 単独クレジット（NASA の名前がない）の場合は pending にする。

REJECT_PATTERNS = [
    r"©", r"\(c\)\s*\d{4}", r"copyright", r"all rights reserved", r"courtesy of", r"used with permission",
    r"getty", r"reuters", r"associated press", r"\bap photo\b", r"\bafp\b", r"shutterstock", r"istock",
    r"\blogo\b", r"insignia", r"meatball", r"\bworm\b logo", r"emblem", r"mission patch", r"\bpatch\b",
    r"interview", r"press conference", r"news conference", r"briefing", r"panel discussion", r"town hall",
    r"discusses", r"speaks (?:to|with|about)", r"talks about", r"\bremarks\b", r"podcast", r"b-roll package",
    r"music:", r"soundtrack",
    # 番組・インタビュー系（英語・スペイン語）
    r"moderat", r"panelist", r"\bhost(?:ed)? by", r"narrat", r"\bproducer", r"productor", r"\btalent\b",
    r"talento", r"camar[oó]grafo", r"videographer", r"\bmeet\b", r"conoce a", r"perfil", r"profile",
    r"empleados", r"entrevista", r"cr[eé]dito de m[uú]sica", r"\bepisode\b",
]
# タイトル・キーワードに出たら人物ありとみなす語
PERSON_PATTERNS = [
    r"astronaut", r"\bcrew", r"cosmonaut", r"portrait", r"administrator", r"employee", r"engineer", r"scientist",
    r"student", r"\bteam\b", r"spacesuit", r"spacewalk", r"\beva\b", r"launch control", r"mission control",
    r"ceremony", r"\bvisit", r"selfie", r"people", r"audience", r"\bdr\.", r"\bmr\.", r"\bms\.",
]
# 説明文に出たら人物ありとみなす語（説明文は "scientists think" などが多いので強い語だけ）
PERSON_DESC_PATTERNS = [
    r"astronaut", r"\bcrew\b", r"cosmonaut", r"portrait", r"spacewalk", r"spacesuit", r"pictured", r"poses",
    r"\bselfie", r"left to right", r"\(l-r\)", r"\bdr\. [a-z]", r"postdoctoral", r"principal investigator",
]
NON_NASA_AGENCIES = [r"\besa\b", r"\bjaxa\b", r"\bcsa\b", r"roscosmos", r"\bisro\b", r"\bcnsa\b", r"\beso\b",
                     r"spacex", r"blue origin", r"boeing", r"northrop", r"rocket lab", r"ula\b"]

ILLUSTRATION_PATTERNS = [r"artist", r"illustration", r"concept", r"rendering", r"\bcgi\b", r"depiction", r"impression",
                         r"computer.generated", r"imagined", r"hypothetical"]
CG_PATTERNS = [r"visualization", r"simulation", r"animation", r"animated", r"model of", r"data.driven", r"based on data"]
OBS_PATTERNS = [r"image(?:d)? (?:taken|captured|acquired)", r"observ", r"captured by", r"taken by", r"telescope",
                r"spacecraft", r"rover", r"orbiter", r"camera", r"instrument", r"timelapse", r"time-lapse",
                r"photograph", r"mosaic", r"hubble", r"webb", r"chandra", r"cassini", r"juno", r"voyager",
                r"solar dynamics observatory", r"\bsdo\b", r"soho", r"perseverance", r"curiosity"]


def _has(patterns: list[str], text: str) -> str | None:
    for p in patterns:
        if re.search(p, text, flags=re.I):
            return p
    return None


def classify(meta: dict) -> tuple[str, str, str]:
    """(license_status, reason, visual_kind) を返す。meta: title, description, keywords, creator, credit, rights"""
    title = meta.get("title") or ""
    desc = meta.get("description") or ""
    kw = " ".join(meta.get("keywords") or [])
    credit = " ".join(filter(None, [meta.get("creator"), meta.get("credit"), meta.get("secondary_creator"),
                                    meta.get("photographer"), meta.get("center")]))
    rights = meta.get("rights") or ""
    text = " ".join([title, desc, kw])
    everything = " ".join([text, credit, rights])

    visual = "unknown"
    if re.search(r"false.colou?r|enhanced colou?r|color.coded|colou?r composite of (?:infrared|ultraviolet)", text, re.I):
        visual = "falsecolor"
    elif _has(ILLUSTRATION_PATTERNS, text):
        visual = "illustration"
    elif _has(CG_PATTERNS, text):
        visual = "cg"
    elif _has(OBS_PATTERNS, everything):
        visual = "observation"

    if re.search(r"copyrightflag\W*true", rights, flags=re.I):
        return "rejected", "メタデータに著作権フラグ（CopyrightFlag=True）", visual
    rights = re.sub(r"\S*copyrightflag\S*\W*false", "", rights, flags=re.I)
    everything = " ".join([text, credit, rights])

    # 「NASA/JPL-Caltech/SwRI/MSSS/個人名」のような共同クレジットは、全員が既知の NASA 関係機関でなければ保留
    for c in re.findall(r"[A-Za-z][\w .&'-]*(?:/[\w .&'-]+)+", credit):
        parts = [x.strip().lower() for x in c.split("/") if x.strip()]
        unknown = [x for x in parts if not any(o == x or o in x.split("-") or x.startswith(o) for o in NASA_ORGS)]
        if unknown:
            return "pending", f"共同クレジットに NASA 以外が含まれる（{', '.join(unknown)[:60]}）", visual

    hit = _has(REJECT_PATTERNS, everything)
    if hit:
        return "rejected", f"除外語句に一致: {hit}", visual
    if rights.strip() and not re.search(r"public domain|nasa", rights, flags=re.I):
        return "rejected", f"権利表示あり: {rights[:80]}", visual

    hit = _has(PERSON_PATTERNS, " ".join([title, kw])) or _has(PERSON_DESC_PATTERNS, desc)
    if hit:
        return "pending", f"人物が写っている可能性（{hit}）。肖像権の確認が必要", visual

    agency = _has(NON_NASA_AGENCIES, everything)
    if agency:
        return "pending", f"NASA 以外の機関が関与（{agency}）。その機関の利用条件の確認が必要", visual

    credit_l = credit.lower()
    if not credit_l.strip():
        return "pending", "クレジット情報がない", visual
    if "nasa" not in credit_l and not any(o in credit_l for o in NASA_ORGS[:20]):
        return "pending", f"クレジットに NASA が含まれない: {credit[:80]}", visual
    return "approved", "NASA 素材（著作権表示・人物・ロゴの兆候なし）", visual


def credit_line(asset: dict) -> str:
    c = (asset.get("creator") or "").strip()
    base = "NASA"
    if c and "nasa" in c.lower():
        base = c
    elif c:
        base = f"NASA / {c}"
    return base
