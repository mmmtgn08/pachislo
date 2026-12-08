"""HTTP 共通処理（リトライ・タイムアウト・ダウンロード）。"""
from __future__ import annotations

import os
import time
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

UA = "nasa-shorts-studio/1.0 (+personal educational channel tool)"

_session: requests.Session | None = None


def session() -> requests.Session:
    global _session
    if _session is None:
        s = requests.Session()
        retry = Retry(total=4, backoff_factor=1.5, status_forcelist=(429, 500, 502, 503, 504),
                      allowed_methods=("GET", "HEAD"), respect_retry_after_header=True)
        s.mount("https://", HTTPAdapter(max_retries=retry))
        s.mount("http://", HTTPAdapter(max_retries=retry))
        s.headers["User-Agent"] = UA
        _session = s
    return _session


def get_json(url: str, params: dict | None = None, timeout: int = 30):
    r = session().get(url, params=params, timeout=timeout)
    r.raise_for_status()
    return r.json()


def get_text(url: str, timeout: int = 30) -> str:
    r = session().get(url, timeout=timeout)
    r.raise_for_status()
    r.encoding = r.encoding or "utf-8"
    return r.text


def head_size(url: str) -> int | None:
    try:
        r = session().head(url, allow_redirects=True, timeout=20)
        n = r.headers.get("Content-Length")
        return int(n) if n else None
    except requests.RequestException:
        return None


def download(url: str, dest: Path, max_mb: int = 600) -> Path:
    """一時ファイルに書いてから置き換える（途中で落ちても壊れたファイルを残さない）。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    url = url.replace("http://", "https://", 1)
    tmp = dest.with_suffix(dest.suffix + ".part")
    for attempt in range(4):
        try:
            with session().get(url, stream=True, timeout=60) as r:
                r.raise_for_status()
                size = 0
                with open(tmp, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        size += len(chunk)
                        if size > max_mb * 1024 * 1024:
                            raise ValueError(f"ファイルが大きすぎます (> {max_mb}MB)")
                        f.write(chunk)
            os.replace(tmp, dest)
            return dest
        except (requests.RequestException, OSError):
            if attempt == 3:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(3 * (attempt + 1))
    return dest
