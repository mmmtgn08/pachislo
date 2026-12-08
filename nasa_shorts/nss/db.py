"""SQLite による状態管理。

videos.status の遷移（途中で落ちても同じ段階からやり直せる）:
  planned → scripted → voiced → rendered → qc_failed / awaiting_approval → approved
  → uploading → uploaded → (published)
  失敗時は failed（error に理由）、却下は rejected
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS assets (
  id TEXT PRIMARY KEY,            -- source:nasa_id
  source TEXT NOT NULL,           -- nasa_images / svs / apod
  media_type TEXT NOT NULL,       -- video / image
  title TEXT, description TEXT, keywords TEXT,
  creator TEXT, center TEXT, date_created TEXT,
  page_url TEXT, media_url TEXT, local_path TEXT,
  width INTEGER, height INTEGER, duration REAL,
  license_status TEXT NOT NULL,   -- approved / pending / rejected
  license_reason TEXT,
  visual_kind TEXT,               -- observation / cg / illustration / unknown
  quality_score REAL DEFAULT 0,
  use_count INTEGER DEFAULT 0,
  topic_hint TEXT,
  fetched_at TEXT
);
CREATE TABLE IF NOT EXISTS videos (
  id TEXT PRIMARY KEY,            -- nss-YYYYMMDD-HHMMSS-xxxx
  topic_id TEXT, theme TEXT,
  status TEXT NOT NULL,
  title TEXT, description TEXT, tags TEXT,
  script_json TEXT, hook_pattern TEXT, script_engine TEXT,
  duration REAL,
  video_path TEXT, thumb_path TEXT,
  qc_json TEXT,
  scheduled_at TEXT,              -- 予定公開時刻(UTC ISO)
  privacy TEXT,
  youtube_id TEXT,
  upload_attempts INTEGER DEFAULT 0,
  error TEXT,
  created_at TEXT, updated_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_videos_youtube ON videos(youtube_id) WHERE youtube_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS video_assets (
  video_id TEXT, asset_id TEXT, PRIMARY KEY (video_id, asset_id)
);
CREATE TABLE IF NOT EXISTS stats (
  youtube_id TEXT, fetched_at TEXT,
  views INTEGER, likes INTEGER, comments INTEGER,
  engaged_views INTEGER, avg_view_duration REAL, avg_view_percentage REAL,
  subscribers_gained INTEGER,
  PRIMARY KEY (youtube_id, fetched_at)
);
CREATE TABLE IF NOT EXISTS channel_stats (
  fetched_at TEXT PRIMARY KEY, subscribers INTEGER, views INTEGER, videos INTEGER
);
CREATE TABLE IF NOT EXISTS candidates (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at TEXT, topic_id TEXT, score REAL, breakdown TEXT, chosen INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS news (
  url TEXT PRIMARY KEY, title TEXT, published TEXT, source TEXT, topic_id TEXT, fetched_at TEXT
);
CREATE TABLE IF NOT EXISTS yt_market (
  video_id TEXT, query TEXT, title TEXT, channel TEXT, published TEXT,
  views INTEGER, fetched_at TEXT, PRIMARY KEY (video_id, fetched_at)
);
CREATE TABLE IF NOT EXISTS factchecks (
  source TEXT, evidence TEXT, ok INTEGER, checked_at TEXT, PRIMARY KEY (source, evidence)
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at TEXT, level TEXT, stage TEXT, video_id TEXT, message TEXT
);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
"""


def now_utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@contextmanager
def connect():
    config.ensure_dirs()
    con = sqlite3.connect(config.DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def init() -> None:
    with connect() as con:
        con.executescript(SCHEMA)


def event(level: str, stage: str, message: str, video_id: str | None = None) -> None:
    with connect() as con:
        con.execute(
            "INSERT INTO events(at, level, stage, video_id, message) VALUES (?,?,?,?,?)",
            (now_utc(), level, stage, video_id, message[:4000]),
        )


def kv_get(key: str, default=None):
    with connect() as con:
        r = con.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
    return json.loads(r["v"]) if r else default


def kv_set(key: str, value) -> None:
    with connect() as con:
        con.execute(
            "INSERT INTO kv(k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
            (key, json.dumps(value, ensure_ascii=False)),
        )


def update_video(video_id: str, **fields) -> None:
    fields["updated_at"] = now_utc()
    cols = ", ".join(f"{k}=?" for k in fields)
    with connect() as con:
        con.execute(f"UPDATE videos SET {cols} WHERE id=?", (*fields.values(), video_id))


def get_video(video_id: str) -> dict | None:
    with connect() as con:
        r = con.execute("SELECT * FROM videos WHERE id=?", (video_id,)).fetchone()
    return dict(r) if r else None
