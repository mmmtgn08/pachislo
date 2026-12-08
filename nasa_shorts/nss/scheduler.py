"""定期実行の本体。Windows タスクスケジューラから15分ごとに `python -m nss cycle` で呼ばれる。

1回の実行でやること（すべて「やるべき時だけ」実行。何度呼ばれても重複しない）:
  - 保守（一時ファイル削除・容量監視・DBバックアップ）
  - ニュース取得（6時間ごと）、YouTube 市場調査（1日1回）、素材の権利再判定（1日1回）
  - 再生数の取得（6時間ごと）
  - 自動投稿 ON のとき:
      次の投稿枠に向けて動画を準備（1回の実行で最大1本）
      承認済みの動画を投稿枠に割り当てて投稿（公開ON: 予約公開 / 公開OFF: 非公開で投稿）
"""
from __future__ import annotations

import traceback
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import analytics, assets, config, db, log, maintenance, pipeline, research, youtube

L = log.get("scheduler")
JST = ZoneInfo("Asia/Tokyo")


def _due(key: str, hours: float) -> bool:
    last = db.kv_get(key)
    if not last:
        return True
    return datetime.now(timezone.utc) - datetime.fromisoformat(last) > timedelta(hours=hours)


def _mark(key: str) -> None:
    db.kv_set(key, db.now_utc())


def upcoming_slots(settings: dict, hours: int = 36) -> list[datetime]:
    now = datetime.now(JST)
    out = []
    for day in range(0, 3):
        d = (now + timedelta(days=day)).date()
        for s in settings["automation"]["slots_jst"]:
            hh, mm = map(int, s.split(":"))
            t = datetime(d.year, d.month, d.day, hh, mm, tzinfo=JST)
            if now + timedelta(minutes=20) < t < now + timedelta(hours=hours):
                out.append(t)
    return sorted(out)


def taken_slots() -> set[str]:
    with db.connect() as con:
        rows = con.execute("SELECT scheduled_at FROM videos WHERE scheduled_at IS NOT NULL AND status IN ('uploading','uploaded')").fetchall()
    return {r["scheduled_at"] for r in rows}


def count_on_day(day) -> int:
    with db.connect() as con:
        rows = con.execute("SELECT scheduled_at, updated_at FROM videos WHERE status IN ('uploading','uploaded')").fetchall()
    n = 0
    for r in rows:
        t = r["scheduled_at"] or r["updated_at"]
        if t and datetime.fromisoformat(t).astimezone(JST).date() == day:
            n += 1
    return n


def ready_videos(status: str) -> list[dict]:
    with db.connect() as con:
        return [dict(r) for r in con.execute(
            "SELECT * FROM videos WHERE status=? AND youtube_id IS NULL ORDER BY created_at", (status,))]


def cycle() -> dict:
    settings = config.load_settings()
    db.init()
    report = {"at": db.now_utc(), "actions": []}
    with pipeline.Lock():
        db.kv_set("heartbeat", db.now_utc())
        # 保守
        if _due("maintenance_at", 6):
            report["actions"].append(("maintenance", maintenance.cleanup(settings)))
            maintenance.backup_db()
            _mark("maintenance_at")
        if _due("news_at", 6):
            report["actions"].append(("news", research.refresh_news()))
            _mark("news_at")
        if _due("license_recheck_at", 24):
            report["actions"].append(("license_recheck", assets.recheck_licenses()))
            _mark("license_recheck_at")
        authorized = youtube.is_authorized()
        if authorized and _due("market_at", 24):
            try:
                report["actions"].append(("market", research.refresh_market(settings)))
            except Exception as e:
                db.event("warn", "market", f"YouTube 市場調査に失敗: {e}")
            _mark("market_at")
        if authorized and _due("stats_at", 6):
            try:
                report["actions"].append(("stats", analytics.fetch_all()))
            except Exception as e:
                db.event("warn", "stats", f"再生数の取得に失敗: {e}")
            _mark("stats_at")

        auto = settings["automation"]
        if not auto.get("enabled"):
            report["actions"].append(("automation", "OFF"))
            return report
        if maintenance.disk_free_gb() < settings["maintenance"]["min_free_gb"]:
            report["actions"].append(("automation", "空き容量不足のため停止"))
            return report

        slots = upcoming_slots(settings)
        taken = taken_slots()
        free_slots = [s for s in slots if s.astimezone(timezone.utc).isoformat() not in taken
                      and count_on_day(s.date()) < auto["max_per_day"]]
        # 投稿：承認済み → 次の空き枠（prepare_hours_ahead 以内）に割り当て
        approved = ready_videos("approved") + ready_videos("uploading")
        if authorized and approved and free_slots:
            slot = free_slots[0]
            hours_left = (slot - datetime.now(JST)).total_seconds() / 3600
            if hours_left <= auto.get("prepare_hours_ahead", 6):
                v = approved[0]
                day_count = count_on_day(slot.date())
                if day_count < auto["max_per_day"]:
                    try:
                        yid = youtube.upload(v["id"], slot.astimezone(timezone.utc), settings)
                        report["actions"].append(("upload", v["id"], yid, slot.isoformat()))
                        free_slots = free_slots[1:]
                    except Exception as e:
                        db.update_video(v["id"], error=str(e)[:1000])
                        db.event("error", "upload", f"投稿に失敗（次回の実行で再試行）: {e}", v["id"])
        elif approved and not authorized:
            db.event("warn", "upload", "YouTube の認証がないため投稿できません")
        # 準備：今後の枠に対して、承認待ち＋承認済みの在庫が足りなければ1本作る
        stock = len(ready_videos("approved")) + len(ready_videos("awaiting_approval"))
        need = len(free_slots)
        if stock < need:
            try:
                vid = pipeline.create_video()
                report["actions"].append(("create", vid))
            except Exception as e:
                report["actions"].append(("create_failed", str(e)[:300]))
    return report


def safe_cycle() -> dict:
    try:
        return cycle()
    except RuntimeError as e:
        if "実行中" in str(e):
            return {"skipped": str(e)}
        db.event("error", "cycle", f"{e}\n{traceback.format_exc()[-1500:]}")
        raise
    except Exception as e:
        db.event("error", "cycle", f"{e}\n{traceback.format_exc()[-1500:]}")
        raise
