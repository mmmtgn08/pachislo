"""ログ設定。認証情報らしき文字列は自動で伏せ字にする。"""
from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler

from . import config

_SECRET_PATTERNS = [
    (re.compile(r"ya29\.[0-9A-Za-z\-_]+"), "***"),                 # Google access token
    (re.compile(r"1//[0-9A-Za-z\-_]{20,}"), "***"),                 # Google refresh token
    (re.compile(r"GOCSPX-[0-9A-Za-z\-_]+"), "***"),                 # Google client secret
    (re.compile(r"AIza[0-9A-Za-z\-_]{30,}"), "***"),                # Google API key
    (re.compile(r"(api_key=)[^&\s]+"), r"\1***"),
    (re.compile(r"(\"?(?:access_token|refresh_token|client_secret)\"?\s*[:=]\s*\"?)[^\"\s,}]+"), r"\1***"),
]


def mask(text: str) -> str:
    for pattern, repl in _SECRET_PATTERNS:
        text = pattern.sub(repl, text)
    return text


class _MaskFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = mask(str(record.msg))
        if record.args:
            record.args = tuple(mask(str(a)) for a in record.args)
        return True


_configured = False


def get(name: str = "nss") -> logging.Logger:
    global _configured
    if not _configured:
        config.ensure_dirs()
        root = logging.getLogger("nss")
        root.setLevel(logging.INFO)
        fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        fh = RotatingFileHandler(config.LOG_DIR / "nss.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8")
        fh.setFormatter(fmt)
        fh.addFilter(_MaskFilter())
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        sh.addFilter(_MaskFilter())
        root.addHandler(fh)
        root.addHandler(sh)
        _configured = True
    return logging.getLogger(name if name.startswith("nss") else f"nss.{name}")
