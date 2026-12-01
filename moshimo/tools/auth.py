"""YouTube のトークンを取り直す(権限を追加したいとき)。スマホだけで完結する。

  python tools/auth.py url               # 許可ページのURLを auth_url.txt に書く
  python tools/auth.py exchange <code>   # 許可後のコード(または localhost のURLまるごと)をトークンに交換

新しいリフレッシュトークンは YT_CLIENT_SECRET を鍵に暗号化して token.enc に保存する
(公開リポジトリには暗号文だけが残る。各ワークフローが復号して使う)。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
URL_FILE = ROOT / "auth_url.txt"
TOKEN_FILE = ROOT / "token.enc"
REDIRECT = "http://localhost"
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]


def url() -> None:
    q = urllib.parse.urlencode({
        "client_id": os.environ["YT_CLIENT_ID"],
        "redirect_uri": REDIRECT,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",
        "prompt": "consent",
    })
    URL_FILE.write_text(f"https://accounts.google.com/o/oauth2/v2/auth?{q}\n")
    print("auth_url.txt を書きました")


def exchange(raw: str) -> None:
    raw = raw.strip()
    code = urllib.parse.parse_qs(urllib.parse.urlparse(raw).query).get("code", [raw])[0] if "code=" in raw else raw
    data = urllib.parse.urlencode({
        "code": code,
        "client_id": os.environ["YT_CLIENT_ID"],
        "client_secret": os.environ["YT_CLIENT_SECRET"],
        "redirect_uri": REDIRECT,
        "grant_type": "authorization_code",
    }).encode()
    try:
        resp = json.load(urllib.request.urlopen("https://oauth2.googleapis.com/token", data=data))
    except urllib.error.HTTPError as e:
        raise SystemExit(f"交換に失敗: {e.code} {e.read().decode()[:200]}")
    token = resp.get("refresh_token")
    if not token:
        raise SystemExit("refresh_token が返ってきませんでした(もう一度 url からやり直す)")
    granted = resp.get("scope", "").split()
    missing = [s for s in SCOPES if s not in granted]
    if missing:
        raise SystemExit(f"許可されなかった権限があります: {missing}(全部にチェックを入れてやり直す)")
    enc = subprocess.run(
        ["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", "200000", "-salt", "-a", "-A", "-pass", "env:YT_CLIENT_SECRET"],
        input=token.encode(), capture_output=True, check=True,
    ).stdout
    TOKEN_FILE.write_bytes(enc + b"\n")
    URL_FILE.unlink(missing_ok=True)
    print("新しいトークンを token.enc に保存しました。権限:", ", ".join(s.rsplit("/", 1)[-1] for s in granted))


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "url":
        url()
    elif len(sys.argv) >= 3 and sys.argv[1] == "exchange":
        exchange(sys.argv[2])
    else:
        print(__doc__)
        sys.exit(1)
