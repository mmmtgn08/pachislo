"""懸賞の候補を情報源から集めて inbox.jsonl に追記する（標準ライブラリのみ）。

Claude の定期タスクが inbox.jsonl を読んで、1件ずつ中身を確かめる。
ここではタイトルで「懸賞らしいもの」を拾うだけで、判断はしない。
"""
import datetime as dt
import html
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
INBOX = ROOT / "inbox.jsonl"
SEEN = ROOT / "seen.txt"
INBOX_MAX = 150      # Claude が1回で読み切れる量に抑える
INBOX_DAYS = 10      # これより古い未処理の候補は捨てる
SEEN_MAX = 8000

# 懸賞らしい言葉（どれか1つ必要）
WANT = re.compile(r"抽選|名様|当たる|当選|懸賞|プレゼントキャンペーン|プレゼント企画|応募|モニター募集|ご招待")
# 割引・入会特典など、応募して当てるものではない言葉（WANT の強い言葉がなければ除外）
NOT = re.compile(r"OFF|オフ|割引|%|％|無料体験|入会金|ポイント還元|キャッシュバック|セール")
STRONG = re.compile(r"抽選|名様|当たる|懸賞|プレゼント")

UA = "Mozilla/5.0 (compatible; kensho-collector/1.0)"


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


def clean(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def parse_rss(text):
    for item in re.findall(r"<item\b.*?</item>", text, re.S):
        link = re.search(r"<link>(.*?)</link>", item, re.S)
        title = re.search(r"<title>(.*?)</title>", item, re.S)
        corp = re.search(r"<dc:corp>(.*?)</dc:corp>", item, re.S)
        if link and title:
            yield {
                "url": clean(link.group(1)),
                "title": clean(title.group(1).replace("<![CDATA[", "").replace("]]>", "")),
                "sponsor": clean(corp.group(1)) if corp else "",
            }


def parse_prtimes_keyword(text):
    for m in re.finditer(r'<a href="(/main/html/rd/p/[0-9.]+\.html)"[^>]*>(.*?)</a>', text, re.S):
        title = clean(m.group(2))
        if len(title) >= 8:
            yield {"url": "https://prtimes.jp" + m.group(1), "title": title, "sponsor": ""}


def looks_like_sweepstakes(title):
    if not WANT.search(title):
        return False
    return not (NOT.search(title) and not STRONG.search(title))


def main():
    sources = json.loads((ROOT / "sources.json").read_text())["sources"]
    seen = SEEN.read_text().split() if SEEN.exists() else []
    seen_set = set(seen)
    inbox = [json.loads(l) for l in INBOX.read_text().splitlines() if l.strip()] if INBOX.exists() else []
    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=9)))
    today = now.date().isoformat()

    added = []
    for src in sources:
        try:
            text = fetch(src["url"])
        except Exception as e:  # 1つ落ちても他は続ける
            print(f"- {src['name']}: 取得失敗 ({e})")
            continue
        parser = parse_rss if src["type"] == "rss" else parse_prtimes_keyword
        n = 0
        for it in parser(text):
            if it["url"] in seen_set:
                continue
            if src.get("filter") and not looks_like_sweepstakes(it["title"]):
                continue
            seen_set.add(it["url"])
            seen.append(it["url"])
            it.update(source=src["name"], found=today)
            added.append(it)
            n += 1
        print(f"- {src['name']}: 新規 {n} 件")

    cutoff = (now.date() - dt.timedelta(days=INBOX_DAYS)).isoformat()
    inbox = [x for x in inbox if x.get("found", today) >= cutoff] + added
    inbox = inbox[-INBOX_MAX:]
    INBOX.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in inbox))
    SEEN.write_text("\n".join(seen[-SEEN_MAX:]) + "\n")
    print(f"\n新規 {len(added)} 件 / 未処理の候補 {len(inbox)} 件")
    return 0


if __name__ == "__main__":
    sys.exit(main())
