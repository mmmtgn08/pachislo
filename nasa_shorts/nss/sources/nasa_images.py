"""NASA Image and Video Library API (https://images-api.nasa.gov)

使用エンドポイント（実際に動作確認済み）:
  GET /search?q=...&media_type=video|image&page_size=N
  GET /asset/{nasa_id}      → ファイル一覧（~orig / ~large / ~medium / ~small など）
  GET /metadata/{nasa_id}   → metadata.json の場所（Exif/XMP の Credit・Rights などを含む）
キー不要。
"""
from __future__ import annotations

from .. import net

BASE = "https://images-api.nasa.gov"


def search(query: str, media_type: str = "video", page_size: int = 30, year_start: int | None = None) -> list[dict]:
    params = {"q": query, "media_type": media_type, "page_size": page_size}
    if year_start:
        params["year_start"] = year_start
    data = net.get_json(f"{BASE}/search", params=params)
    out = []
    for it in data.get("collection", {}).get("items", []):
        d = (it.get("data") or [{}])[0]
        desc = " ".join(filter(None, [d.get("description"), d.get("description_508")]))
        out.append({
            "nasa_id": d.get("nasa_id"),
            "media_type": d.get("media_type"),
            "title": d.get("title"),
            "description": desc,
            "keywords": d.get("keywords") or [],
            "center": d.get("center"),
            "photographer": d.get("photographer"),
            "secondary_creator": d.get("secondary_creator"),
            "date_created": d.get("date_created"),
            "page_url": f"https://images.nasa.gov/details/{d.get('nasa_id')}",
            "links": it.get("links") or [],
        })
    return out


def asset_files(nasa_id: str) -> list[str]:
    data = net.get_json(f"{BASE}/asset/{nasa_id}")
    return [i["href"].replace("http://", "https://", 1) for i in data["collection"]["items"]]


def rights_metadata(nasa_id: str) -> dict:
    """metadata.json から Credit / Rights / Copyright 系の項目を取り出す。"""
    loc = net.get_json(f"{BASE}/metadata/{nasa_id}")["location"]
    meta = net.get_json(loc.replace("http://", "https://", 1))
    keys = {}
    for k, v in meta.items():
        kl = k.lower()
        if any(s in kl for s in ("rights", "copyright", "credit", "usage", "license", "byline", "artist", "creator")):
            if v not in (None, "", []):
                keys[k] = v if isinstance(v, str) else str(v)
    width = meta.get("File:ImageWidth") or meta.get("QuickTime:ImageWidth") or meta.get("QuickTime:SourceImageWidth")
    height = meta.get("File:ImageHeight") or meta.get("QuickTime:ImageHeight") or meta.get("QuickTime:SourceImageHeight")
    duration = meta.get("QuickTime:Duration") or meta.get("QuickTime:TrackDuration")
    return {"fields": keys, "width": width, "height": height, "duration": duration}


def pick_file(files: list[str], media_type: str) -> str | None:
    """動画は ~orig.mp4 → ~large → ~medium の順（.mov の orig は大きすぎることが多いので後回し）。"""
    if media_type == "video":
        order = ["~orig.mp4", "~large.mp4", "~medium.mp4", "~orig.mov", "~small.mp4"]
    else:
        order = ["~orig.jpg", "~orig.png", "~orig.tif", "~large.jpg", "~large.png", "~medium.jpg"]
    lower = {f.lower(): f for f in files}
    for suffix in order:
        for fl, f in lower.items():
            if fl.endswith(suffix):
                return f
    return None
