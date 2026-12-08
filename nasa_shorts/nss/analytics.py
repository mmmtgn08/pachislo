"""再生数の取得と分析（YouTube Data API + YouTube Analytics API）。

取得する指標（公式ドキュメントで存在を確認済み）:
  Data API videos.list(statistics): viewCount, likeCount, commentCount
  Analytics API reports.query: views, engagedViews, averageViewDuration, averageViewPercentage,
                               likes, comments, subscribersGained
取得に失敗した指標は None のまま保存し、管理画面では「取得不可」と表示する。
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

from . import db, log, youtube

L = log.get("analytics")

AN_METRICS = "views,engagedViews,averageViewDuration,averageViewPercentage,likes,comments,subscribersGained"


def fetch_all() -> dict:
    with db.connect() as con:
        vids = [dict(r) for r in con.execute("SELECT id, youtube_id, created_at FROM videos WHERE youtube_id IS NOT NULL")]
    if not vids:
        return {"videos": 0, "note": "投稿済みの動画がありません"}
    yt = youtube.service()
    now = db.now_utc()
    stats = {}
    ids = [v["youtube_id"] for v in vids]
    for i in range(0, len(ids), 50):
        r = yt.videos().list(part="statistics", id=",".join(ids[i:i + 50])).execute()
        for it in r.get("items", []):
            s = it["statistics"]
            stats[it["id"]] = {"views": int(s.get("viewCount", 0)), "likes": int(s.get("likeCount", 0)) if "likeCount" in s else None,
                               "comments": int(s.get("commentCount", 0)) if "commentCount" in s else None}
    analytics_ok = True
    try:
        ya = youtube.service("youtubeAnalytics", "v2")
        start = (date.today() - timedelta(days=365)).isoformat()
        end = date.today().isoformat()
        for i in range(0, len(ids), 50):
            chunk = ids[i:i + 50]
            r = ya.reports().query(ids="channel==MINE", startDate=start, endDate=end, metrics=AN_METRICS,
                                   dimensions="video", filters="video==" + ",".join(chunk), maxResults=200).execute()
            cols = [h["name"] for h in r.get("columnHeaders", [])]
            for row in r.get("rows", []):
                d = dict(zip(cols, row))
                st = stats.setdefault(d["video"], {})
                st.update({"engaged_views": d.get("engagedViews"), "avg_view_duration": d.get("averageViewDuration"),
                           "avg_view_percentage": d.get("averageViewPercentage"),
                           "subscribers_gained": d.get("subscribersGained")})
    except Exception as e:
        analytics_ok = False
        L.warning("YouTube Analytics API を取得できません: %s", e)
        db.kv_set("analytics_error", str(e)[:500])
    with db.connect() as con:
        for yid, s in stats.items():
            con.execute("""INSERT OR REPLACE INTO stats(youtube_id, fetched_at, views, likes, comments, engaged_views,
                        avg_view_duration, avg_view_percentage, subscribers_gained) VALUES (?,?,?,?,?,?,?,?,?)""",
                        (yid, now, s.get("views"), s.get("likes"), s.get("comments"), s.get("engaged_views"),
                         s.get("avg_view_duration"), s.get("avg_view_percentage"), s.get("subscribers_gained")))
    try:
        ch = youtube.channel_info()
        with db.connect() as con:
            con.execute("INSERT OR REPLACE INTO channel_stats(fetched_at, subscribers, views, videos) VALUES (?,?,?,?)",
                        (now, None if ch["hidden_subscribers"] else ch["subscribers"], ch["views"], ch["videos"]))
    except Exception as e:
        L.warning("チャンネル情報の取得失敗: %s", e)
    db.kv_set("analytics_ok", analytics_ok)
    db.kv_set("stats_fetched_at", now)
    return {"videos": len(stats), "analytics_api": analytics_ok}


def summary() -> dict:
    """管理画面用の集計。"""
    with db.connect() as con:
        last = con.execute("""SELECT s.* FROM stats s JOIN (SELECT youtube_id, MAX(fetched_at) f FROM stats GROUP BY youtube_id) m
                              ON s.youtube_id=m.youtube_id AND s.fetched_at=m.f""").fetchall()
        last = [dict(r) for r in last]
        ch = con.execute("SELECT * FROM channel_stats ORDER BY fetched_at DESC LIMIT 1").fetchone()
        hist = [dict(r) for r in con.execute(
            "SELECT substr(fetched_at,1,10) d, SUM(views) v FROM stats GROUP BY substr(fetched_at,1,10), fetched_at ORDER BY fetched_at")]
        topic_rank = [dict(r) for r in con.execute("""
            SELECT v.topic_id, COUNT(*) n, AVG(s.views) avg_views, AVG(s.avg_view_percentage) avp
            FROM videos v JOIN stats s ON s.youtube_id=v.youtube_id
            JOIN (SELECT youtube_id, MAX(fetched_at) f FROM stats GROUP BY youtube_id) m ON m.youtube_id=s.youtube_id AND m.f=s.fetched_at
            GROUP BY v.topic_id ORDER BY avg_views DESC""")]
        by_hour = [dict(r) for r in con.execute("""
            SELECT substr(v.scheduled_at, 12, 2) h, AVG(s.views) avg_views, COUNT(*) n FROM videos v
            JOIN stats s ON s.youtube_id=v.youtube_id
            JOIN (SELECT youtube_id, MAX(fetched_at) f FROM stats GROUP BY youtube_id) m ON m.youtube_id=s.youtube_id AND m.f=s.fetched_at
            WHERE v.scheduled_at IS NOT NULL GROUP BY h""")]
    # 日ごとの累計（最終取得値）
    daily = {}
    for h in hist:
        daily[h["d"]] = h["v"]
    return {
        "total_views": sum(r["views"] or 0 for r in last) if last else None,
        "subscribers": (ch["subscribers"] if ch else None),
        "channel_fetched": ch["fetched_at"] if ch else None,
        "per_video": {r["youtube_id"]: r for r in last},
        "trend": [{"date": k, "views": v} for k, v in sorted(daily.items())],
        "topic_rank": topic_rank,
        "by_hour_utc": by_hour,
        "analytics_ok": db.kv_get("analytics_ok", None),
        "analytics_error": db.kv_get("analytics_error", None),
    }


def suggest_slots(settings: dict) -> list[str] | None:
    """投稿時間の提案：各時間帯に3本以上の実績がある場合のみ、平均再生数の高い順に提案（自動変更はしない）。"""
    s = summary()
    rows = [r for r in s["by_hour_utc"] if r["n"] >= 3 and r["h"]]
    if len(rows) < 3:
        return None
    rows.sort(key=lambda r: r["avg_views"] or 0, reverse=True)
    out = []
    for r in rows[: settings["automation"]["max_per_day"]]:
        h = (int(r["h"]) + 9) % 24
        out.append(f"{h:02d}:00")
    return sorted(out)
