"""保守：一時ファイル削除・容量監視・バックアップ。"""
from __future__ import annotations

import shutil
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config, db, log

L = log.get("maintenance")


def disk_free_gb() -> float:
    return shutil.disk_usage(config.DATA_DIR).free / 1e9


def dir_size_gb(p: Path) -> float:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) / 1e9 if p.exists() else 0.0


def cleanup(settings: dict) -> dict:
    m = settings["maintenance"]
    now = time.time()
    removed = 0
    # 作業フォルダ
    for d in config.WORK_DIR.glob("nss-*"):
        if now - d.stat().st_mtime > m["keep_work_days"] * 86400:
            shutil.rmtree(d, ignore_errors=True)
            removed += 1
    # 投稿済み・却下済みの動画ファイル
    cutoff = (datetime.now(timezone.utc) - timedelta(days=m["keep_uploaded_videos_days"])).isoformat()
    with db.connect() as con:
        rows = con.execute("SELECT id, video_path FROM videos WHERE status IN ('uploaded','rejected','failed','qc_failed') "
                           "AND updated_at < ? AND video_path IS NOT NULL", (cutoff,)).fetchall()
    for r in rows:
        p = Path(r["video_path"])
        if p.exists():
            p.unlink()
            removed += 1
    # 素材キャッシュの上限（古い順に削除。DB の記録は残るので必要になれば再取得される）
    cache = sorted((f for f in config.ASSET_DIR.glob("*") if f.is_file()), key=lambda f: f.stat().st_atime)
    total = sum(f.stat().st_size for f in cache) / 1e9
    while cache and total > m["max_cache_gb"]:
        f = cache.pop(0)
        total -= f.stat().st_size / 1e9
        f.unlink(missing_ok=True)
        removed += 1
    # 中途半端なダウンロード
    for f in config.ASSET_DIR.glob("*.part"):
        if now - f.stat().st_mtime > 3600:
            f.unlink(missing_ok=True)
    free = disk_free_gb()
    if free < m["min_free_gb"]:
        db.event("error", "storage", f"空き容量が少なくなっています（{free:.1f}GB）。動画の作成を一時停止します。")
    return {"removed": removed, "free_gb": round(free, 1), "cache_gb": round(total, 2)}


def backup_db(keep: int = 14) -> Path:
    config.ensure_dirs()
    stamp = datetime.now().strftime("%Y%m%d")
    dest = config.BACKUP_DIR / f"nss-{stamp}.sqlite3"
    if not dest.exists():
        src = sqlite3.connect(config.DB_PATH)
        dst = sqlite3.connect(dest)
        with dst:
            src.backup(dst)
        src.close()
        dst.close()
    files = sorted(config.BACKUP_DIR.glob("nss-*.sqlite3"))
    for f in files[:-keep]:
        f.unlink(missing_ok=True)
    return dest
