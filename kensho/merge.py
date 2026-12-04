"""Claude が確かめた懸賞を campaigns.json に取り込み、処理済みの候補を inbox.jsonl から消す。

使い方: KENSHO_JSON='{"campaigns":[...],"processed":["url",...]}' python merge.py
        python merge.py update.json
形式は GUIDE.md の「出力の形式」を参照。
"""
import datetime as dt
import hashlib
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CAMPAIGNS = ROOT / "campaigns.json"
INBOX = ROOT / "inbox.jsonl"
KEEP_AFTER_DEADLINE = 3  # 締切から何日で一覧から外すか（ダッシュボード側は応募記録を別に持つ）

METHODS = {"web", "x", "instagram", "line", "receipt", "postcard", "app", "store", "other"}
REQUIRED = ["title", "prize", "deadline", "method", "entry_url", "source_url", "score", "reason"]


def jst_today():
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date()


def check(c, i):
    errs = [f"campaigns[{i}].{k} がありません" for k in REQUIRED if c.get(k) in (None, "")]
    if c.get("method") and c["method"] not in METHODS:
        errs.append(f"campaigns[{i}].method は {sorted(METHODS)} のどれか")
    if c.get("deadline") and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(c["deadline"])):
        errs.append(f"campaigns[{i}].deadline は YYYY-MM-DD")
    if not isinstance(c.get("score", 0), (int, float)) or not 0 <= c.get("score", 0) <= 100:
        errs.append(f"campaigns[{i}].score は 0〜100 の数")
    for k in ("entry_url", "source_url"):
        if c.get(k) and not str(c[k]).startswith(("https://", "http://")):
            errs.append(f"campaigns[{i}].{k} は http(s) の URL")
    return errs


def main():
    raw = Path(sys.argv[1]).read_text() if len(sys.argv) > 1 else os.environ.get("KENSHO_JSON", "")
    data = json.loads(raw)
    new = data.get("campaigns", [])
    errs = [e for i, c in enumerate(new) for e in check(c, i)]
    if errs:
        print("検証エラー:\n" + "\n".join(errs))
        return 1

    today = jst_today()
    store = json.loads(CAMPAIGNS.read_text()) if CAMPAIGNS.exists() else {"campaigns": []}
    by_id = {c["id"]: c for c in store["campaigns"]}
    for c in new:
        c.setdefault("id", hashlib.sha1(c["entry_url"].encode()).hexdigest()[:10])
        c.setdefault("checked", today.isoformat())
        c["score"] = round(c["score"])
        by_id[c["id"]] = {**by_id.get(c["id"], {}), **c}

    cutoff = (today - dt.timedelta(days=KEEP_AFTER_DEADLINE)).isoformat()
    kept = [c for c in by_id.values() if c["deadline"] >= cutoff]
    kept.sort(key=lambda c: (-c["score"], c["deadline"]))
    CAMPAIGNS.write_text(json.dumps(
        {"updated": dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).isoformat(timespec="minutes"),
         "campaigns": kept}, ensure_ascii=False, indent=1) + "\n")

    done = set(data.get("processed", [])) | {c["source_url"] for c in new}
    if INBOX.exists():
        rest = [l for l in INBOX.read_text().splitlines() if l.strip() and json.loads(l)["url"] not in done]
        INBOX.write_text("".join(l + "\n" for l in rest))
        print(f"未処理の候補: 残り {len(rest)} 件")
    print(f"取り込み {len(new)} 件 / 掲載中 {len(kept)} 件（期限切れ {len(by_id) - len(kept)} 件を外した）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
