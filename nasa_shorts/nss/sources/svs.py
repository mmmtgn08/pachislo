"""NASA Scientific Visualization Studio API (https://svs.gsfc.nasa.gov/api/)

  GET /api/search/?search=...&limit=N   → 検索
  GET /api/{id}                          → 詳細（media_groups, credits, keywords など）
SVS は第三者の音楽・素材を含む場合があるため、ここで取得するのは映像ファイルのみ（音声は使わない）。
"""
from __future__ import annotations

from .. import net

BASE = "https://svs.gsfc.nasa.gov/api"


def search(query: str, limit: int = 20) -> list[dict]:
    data = net.get_json(f"{BASE}/search/", params={"search": query, "limit": limit})
    return data.get("results", [])


def detail(svs_id: int | str) -> dict:
    return net.get_json(f"{BASE}/{svs_id}")


def videos_of(item: dict) -> list[dict]:
    """詳細から mp4 動画（できれば 1080p 以上）を列挙する。"""
    out = []
    for g in item.get("media_groups") or []:
        for it in g.get("items") or []:
            inst = it.get("instance") or {}
            url = inst.get("url") or ""
            if inst.get("media_type") == "Movie" and url.lower().endswith(".mp4"):
                out.append({"url": url.replace("http://", "https://", 1), "width": inst.get("width"),
                            "height": inst.get("height"), "alt": inst.get("alt_text") or ""})
    out.sort(key=lambda x: (x.get("height") or 0), reverse=True)
    return out


def credit_text(item: dict) -> str:
    names = []
    for c in item.get("credits") or []:
        for p in c.get("people") or []:
            emp = p.get("employer") or ""
            names.append(f"{p.get('name')}{' (' + emp + ')' if emp else ''}")
    for d in item.get("datasets") or []:
        if d.get("credit"):
            names.append(d["credit"])
    return "; ".join(names)
