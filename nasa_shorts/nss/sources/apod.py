"""NASA APOD (https://api.nasa.gov/planetary/apod)

APOD は第三者の写真も多く掲載される。レスポンスに copyright 項目がある画像は使用しない。
ここでは「話題（ネタ）の参考」と、copyright 項目がない画像の候補取得にのみ使う。
キーは環境変数 NASA_API_KEY（無料登録: https://api.nasa.gov/ ）。なければ DEMO_KEY（回数制限が厳しい）。
"""
from __future__ import annotations

from .. import config, net


def today(count: int | None = None) -> list[dict]:
    key = config.secret("NASA_API_KEY") or "DEMO_KEY"
    params = {"api_key": key, "thumbs": "true"}
    if count:
        params["count"] = count
    data = net.get_json("https://api.nasa.gov/planetary/apod", params=params, timeout=40)
    items = data if isinstance(data, list) else [data]
    for it in items:
        it["usable_media"] = (not it.get("copyright")) and it.get("media_type") == "image"
    return items
