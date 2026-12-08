"""NASA 公式ニュースの RSS（https://www.nasa.gov/feed/ など）。最新の話題をテーマ選定に反映する。"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

from .. import net

FEEDS = [
    ("NASA", "https://www.nasa.gov/feed/"),
    ("NASA News Releases", "https://www.nasa.gov/news-release/feed/"),
    ("NASA Science", "https://science.nasa.gov/feed/"),
]


def fetch() -> list[dict]:
    out = []
    for name, url in FEEDS:
        try:
            root = ET.fromstring(net.get_text(url).encode("utf-8"))
        except Exception:
            continue
        for item in root.iter("item"):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub = item.findtext("pubDate")
            try:
                published = parsedate_to_datetime(pub).isoformat() if pub else None
            except (TypeError, ValueError):
                published = None
            desc = item.findtext("description") or ""
            out.append({"source": name, "title": title, "url": link, "published": published, "summary": desc[:500]})
    return out
