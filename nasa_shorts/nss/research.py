"""ネタの調査とスコアリング。

スコア = 実績(自チャンネルの再生傾向) + 話題性(NASA最新ニュース) + 市場(YouTube上の関連動画の伸び)
       + 季節・天体イベント + 新鮮さ(最近使っていない) − 重複ペナルティ
探索枠（explore_ratio）では、実績が少ないテーマを優先して新しいテーマの検証を続ける。
取得できなかった指標は 0 として扱い、内訳に「取得不可」と記録する（推測値は入れない）。
"""
from __future__ import annotations

import json
import random
import re
from datetime import date, datetime, timedelta, timezone

from . import config, db, log
from .sources import news as news_src

L = log.get("research")

# 季節・天体イベント（毎年ほぼ同じ時期のもの）。月 → 関連テーマ
SEASONAL = {
    1: ["earth_ocean", "moon_away"], 2: ["mars_red"], 3: ["sun_size", "earth_ocean"],
    4: ["moon_away"], 5: ["solar_flare"], 6: ["sun_size", "sun_light_8min"],
    7: ["moon_away", "earth_ocean"], 8: ["jupiter_storm", "saturn_float"],
    9: ["saturn_float", "neptune_far"], 10: ["mars_red", "black_hole_basics"],
    11: ["uranus_sideways", "jupiter_storm"], 12: ["mercury_extreme", "venus_day", "jupiter_storm"],
}


def refresh_news() -> int:
    """NASA の RSS を取得し、各記事をテーマのキーワードに対応づけて保存する。"""
    topics = config.load_json("facts.json")["topics"]
    try:
        items = news_src.fetch()
    except Exception as e:
        L.warning("ニュース取得失敗: %s", e)
        return 0
    n = 0
    with db.connect() as con:
        for it in items:
            text = (it["title"] + " " + it["summary"]).lower()
            tid = None
            for t in topics:
                if any(re.search(r"\b" + re.escape(k.lower()) + r"\b", text) for k in t["keywords"]):
                    tid = t["id"]
                    break
            con.execute("INSERT OR IGNORE INTO news(url, title, published, source, topic_id, fetched_at) VALUES (?,?,?,?,?,?)",
                        (it["url"], it["title"], it["published"], it["source"], tid, db.now_utc()))
            n += 1
    db.kv_set("news_refreshed_at", db.now_utc())
    return n


def topic_performance() -> dict:
    """テーマごとの平均再生数（投稿後2日以上経った自チャンネル動画のみ）。"""
    with db.connect() as con:
        rows = con.execute("""
          SELECT v.topic_id, AVG(s.views) AS views, AVG(s.avg_view_percentage) AS avp, COUNT(*) AS n
          FROM videos v JOIN (
            SELECT youtube_id, MAX(fetched_at) AS f FROM stats GROUP BY youtube_id) last ON last.youtube_id = v.youtube_id
          JOIN stats s ON s.youtube_id = last.youtube_id AND s.fetched_at = last.f
          WHERE v.youtube_id IS NOT NULL GROUP BY v.topic_id""").fetchall()
    return {r["topic_id"]: dict(r) for r in rows}


def hook_performance() -> dict:
    """導入パターンごとの成績（平均視聴率の平均との差）。データが無ければ空。"""
    with db.connect() as con:
        rows = con.execute("""
          SELECT v.hook_pattern AS k, AVG(s.avg_view_percentage) AS avp FROM videos v
          JOIN stats s ON s.youtube_id = v.youtube_id WHERE s.avg_view_percentage IS NOT NULL
          GROUP BY v.hook_pattern""").fetchall()
    vals = [r["avp"] for r in rows if r["avp"] is not None]
    if not vals:
        return {}
    mean = sum(vals) / len(vals)
    return {r["k"]: (r["avp"] - mean) / 20.0 for r in rows if r["avp"] is not None}


def market_signal() -> dict:
    """YouTube 上の関連動画（公開情報）から、テーマごとの1日あたり再生数の中央値（対数）を返す。"""
    with db.connect() as con:
        rows = con.execute("SELECT query, views, published FROM yt_market WHERE fetched_at >= ?",
                           ((datetime.now(timezone.utc) - timedelta(days=7)).isoformat(),)).fetchall()
    import math
    by = {}
    for r in rows:
        try:
            age = max(1.0, (datetime.now(timezone.utc) - datetime.fromisoformat(r["published"].replace("Z", "+00:00"))).days)
        except Exception:
            continue
        by.setdefault(r["query"], []).append(math.log10(1 + (r["views"] or 0) / age))
    out = {}
    for q, v in by.items():
        v.sort()
        out[q] = v[len(v) // 2]
    return out


def score_topics(settings: dict) -> list[dict]:
    topics = config.load_json("facts.json")["topics"]
    allowed = settings["topics"].get("allowed_categories") or []
    min_gap = settings["topics"]["min_days_between_same_topic"]
    perf = topic_performance()
    market = market_signal()
    now = datetime.now(timezone.utc)
    with db.connect() as con:
        last_used = {r["topic_id"]: r["c"] for r in con.execute(
            "SELECT topic_id, MAX(created_at) AS c FROM videos WHERE status NOT IN ('failed','rejected') GROUP BY topic_id")}
        news_counts = {r["topic_id"]: r["n"] for r in con.execute(
            "SELECT topic_id, COUNT(*) n FROM news WHERE topic_id IS NOT NULL AND published >= ? GROUP BY topic_id",
            ((now - timedelta(days=14)).isoformat(),))}
    all_views = [p["views"] for p in perf.values() if p["views"]]
    mean_views = sum(all_views) / len(all_views) if all_views else None
    month = date.today().month
    out = []
    for t in topics:
        if allowed and t["category"] not in allowed and t["theme"] not in allowed:
            continue
        b = {}
        p = perf.get(t["id"])
        if p and mean_views:
            b["実績"] = round(min(2.0, p["views"] / mean_views) - 1.0, 3)
        else:
            b["実績"] = "取得不可（投稿実績なし）"
        b["話題性"] = round(min(news_counts.get(t["id"], 0), 3) * 0.3, 3)
        m = market.get(t["id"])
        b["市場"] = round((m - 2.5) / 2, 3) if m is not None else "取得不可（YouTube調査未実施）"
        b["季節"] = 0.4 if t["id"] in SEASONAL.get(month, []) else 0.0
        lu = last_used.get(t["id"])
        if lu:
            days = (now - datetime.fromisoformat(lu)).days
            b["鮮度"] = -3.0 if days < min_gap else round(min(days / 60, 0.5), 3)
        else:
            b["鮮度"] = 0.6   # 未使用テーマ
        score = sum(v for v in b.values() if isinstance(v, (int, float)))
        out.append({"topic_id": t["id"], "name": t["name"], "score": round(score, 3), "breakdown": b,
                    "untested": p is None})
    out.sort(key=lambda x: x["score"], reverse=True)
    return out


def choose_topic(settings: dict) -> str:
    pinned = settings["topics"].get("pinned_topic")
    if pinned:
        return pinned
    ranked = score_topics(settings)
    if not ranked:
        raise RuntimeError("選べるテーマがありません（テーマ指定の設定を確認してください）")
    rng = random.Random()
    explore = settings["topics"].get("explore_ratio", 0.3)
    pool = [r for r in ranked if r["breakdown"]["鮮度"] > -3]
    if not pool:
        pool = ranked
    if rng.random() < explore:
        untested = [r for r in pool if r["untested"]] or pool
        choice = rng.choice(untested[: max(3, len(untested))])
    else:
        # 上位3件から重み付き
        top = pool[:3]
        w = [max(0.1, r["score"] + 3) for r in top]
        choice = rng.choices(top, weights=w)[0]
    with db.connect() as con:
        con.execute("INSERT INTO candidates(created_at, topic_id, score, breakdown, chosen) VALUES (?,?,?,?,1)",
                    (db.now_utc(), choice["topic_id"], choice["score"], json.dumps(choice["breakdown"], ensure_ascii=False)))
    return choice["topic_id"]


# YouTube 上の関連動画（公開情報）。search.list は専用の割り当て（既定 1日100回）を使う
MARKET_QUERIES = {
    "sun_size": "太陽 大きさ", "sun_light_8min": "太陽 消えたら", "solar_flare": "太陽フレア",
    "jupiter_storm": "木星 大赤斑", "saturn_float": "土星 宇宙", "mars_red": "火星 NASA",
    "moon_away": "月 離れている", "venus_day": "金星 宇宙", "black_hole_basics": "ブラックホール",
    "earth_ocean": "宇宙から見た地球", "neptune_far": "海王星", "uranus_sideways": "天王星",
    "enceladus_ocean": "エンケラドス", "mercury_extreme": "水星 宇宙",
}


def refresh_market(settings: dict, per_day: int = 4) -> int:
    """関連動画の再生数を取得（他チャンネルの動画・台本はコピーしない。数値だけを傾向の参考にする）。
    1日 per_day テーマずつ、最も古い調査結果から順に更新する。"""
    from . import youtube
    yt = youtube.service()
    done = db.kv_get("market_done", {}) or {}
    order = sorted(MARKET_QUERIES, key=lambda k: done.get(k, ""))
    since = (datetime.now(timezone.utc) - timedelta(days=90)).strftime("%Y-%m-%dT%H:%M:%SZ")
    n = 0
    now = db.now_utc()
    for tid in order[:per_day]:
        q = MARKET_QUERIES[tid]
        r = yt.search().list(part="id", q=q + " #shorts", type="video", order="viewCount", maxResults=25,
                             publishedAfter=since, regionCode="JP", relevanceLanguage="ja", videoDuration="short").execute()
        ids = [it["id"]["videoId"] for it in r.get("items", [])]
        if not ids:
            continue
        vr = yt.videos().list(part="snippet,statistics", id=",".join(ids)).execute()
        with db.connect() as con:
            for it in vr.get("items", []):
                con.execute("INSERT OR REPLACE INTO yt_market(video_id, query, title, channel, published, views, fetched_at) "
                            "VALUES (?,?,?,?,?,?,?)",
                            (it["id"], tid, it["snippet"]["title"], it["snippet"]["channelTitle"],
                             it["snippet"]["publishedAt"], int(it["statistics"].get("viewCount", 0)), now))
                n += 1
        done[tid] = now
    db.kv_set("market_done", done)
    return n
