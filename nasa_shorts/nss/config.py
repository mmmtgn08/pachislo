"""設定・パスの管理。

- 既定値は config/settings.default.json
- ユーザーが管理画面で変更した値は data/settings.json に保存（既定値に上書きマージ）
- 認証情報は環境変数 または data/secrets/ に置き、ソースコードには書かない
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import threading
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DATA_DIR = Path(os.environ.get("NSS_DATA_DIR", ROOT / "data"))
CACHE_DIR = DATA_DIR / "cache"
ASSET_DIR = CACHE_DIR / "assets"
WORK_DIR = DATA_DIR / "work"
OUT_DIR = DATA_DIR / "videos"
LOG_DIR = DATA_DIR / "logs"
SECRETS_DIR = DATA_DIR / "secrets"
BACKUP_DIR = DATA_DIR / "backups"
DB_PATH = DATA_DIR / "nss.sqlite3"
USER_SETTINGS = DATA_DIR / "settings.json"

_lock = threading.Lock()


def ensure_dirs() -> None:
    for d in (DATA_DIR, CACHE_DIR, ASSET_DIR, WORK_DIR, OUT_DIR, LOG_DIR, SECRETS_DIR, BACKUP_DIR):
        d.mkdir(parents=True, exist_ok=True)


def _deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_settings() -> dict:
    base = json.loads((CONFIG_DIR / "settings.default.json").read_text(encoding="utf-8"))
    if USER_SETTINGS.exists():
        try:
            user = json.loads(USER_SETTINGS.read_text(encoding="utf-8"))
            base = _deep_merge(base, user)
        except json.JSONDecodeError:
            # 壊れた設定はバックアップに退避して既定値で動く
            shutil.copy(USER_SETTINGS, USER_SETTINGS.with_suffix(".broken.json"))
    return base


def save_settings(changes: dict) -> dict:
    """変更点だけを data/settings.json に保存する（保存前に自動バックアップ）。"""
    ensure_dirs()
    with _lock:
        current = {}
        if USER_SETTINGS.exists():
            current = json.loads(USER_SETTINGS.read_text(encoding="utf-8"))
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            shutil.copy(USER_SETTINGS, BACKUP_DIR / f"settings-{stamp}.json")
            _prune_backups("settings-", 30)
        merged = _deep_merge(current, changes)
        tmp = USER_SETTINGS.with_suffix(".tmp")
        tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, USER_SETTINGS)
    return load_settings()


def _prune_backups(prefix: str, keep: int) -> None:
    files = sorted(BACKUP_DIR.glob(prefix + "*"))
    for f in files[:-keep]:
        f.unlink(missing_ok=True)


def load_json(name: str) -> dict:
    return json.loads((CONFIG_DIR / name).read_text(encoding="utf-8"))


def secret(name: str) -> str | None:
    """環境変数 → data/secrets/<name>.txt の順に探す。値はログに出さないこと。"""
    v = os.environ.get(name)
    if v:
        return v.strip()
    f = SECRETS_DIR / f"{name}.txt"
    if f.exists():
        return f.read_text(encoding="utf-8").strip() or None
    return None
