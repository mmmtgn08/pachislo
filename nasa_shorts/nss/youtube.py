"""YouTube Data API v3 による投稿。

確認した公式仕様（2026-12 時点, developers.google.com/youtube/v3）:
  - videos.insert は専用の割り当て（既定 1日100回、1回1単位）。その他のメソッドは合計 10,000 単位/日。
  - status.publishAt: privacyStatus が private で、一度も公開されていない動画にだけ設定可能（予約公開）。
  - status.containsSyntheticMedia: 現実と見分けがつかない改変・合成コンテンツの開示フラグ。
  - status.selfDeclaredMadeForKids: 子ども向けかどうかの申告。
OAuth クライアント（デスクトップアプリ）の JSON は data/secrets/client_secret.json に置く。
トークンは data/secrets/token.json（Git に含めない）。

二重投稿防止:
  1. 投稿前に DB の状態を uploading にし、試行回数を記録
  2. 説明欄に「管理ID: nss-...」を入れて投稿
  3. 前回 uploading のまま落ちていた場合は、チャンネルのアップロード一覧から管理IDを探し、
     見つかればその動画IDを記録して再投稿しない
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

from . import config, db, log

L = log.get("youtube")

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]
CLIENT_SECRET = config.SECRETS_DIR / "client_secret.json"
TOKEN = config.SECRETS_DIR / "token.json"
RETRIABLE_STATUS = {500, 502, 503, 504}


class NotAuthorized(RuntimeError):
    pass


def credentials(interactive: bool = False):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    creds = None
    if TOKEN.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN), SCOPES)
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            TOKEN.write_text(creds.to_json(), encoding="utf-8")
            return creds
        except Exception as e:
            L.warning("トークンの更新に失敗: %s", e.__class__.__name__)
    if not interactive:
        raise NotAuthorized("YouTube の認証が必要です（管理画面の「YouTube連携」またはコマンド: python -m nss auth）")
    if not CLIENT_SECRET.exists():
        raise NotAuthorized(f"OAuth クライアントのファイルがありません: {CLIENT_SECRET}")
    from google_auth_oauthlib.flow import InstalledAppFlow
    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET), SCOPES)
    creds = flow.run_local_server(port=0, prompt="consent", access_type="offline")
    config.SECRETS_DIR.mkdir(parents=True, exist_ok=True)
    TOKEN.write_text(creds.to_json(), encoding="utf-8")
    return creds


def is_authorized() -> bool:
    try:
        credentials(False)
        return True
    except Exception:
        return False


def service(name: str = "youtube", version: str = "v3"):
    from googleapiclient.discovery import build
    return build(name, version, credentials=credentials(False), cache_discovery=False)


def channel_info() -> dict:
    yt = service()
    r = yt.channels().list(part="snippet,statistics,contentDetails", mine=True).execute()
    if not r.get("items"):
        raise RuntimeError("このアカウントに YouTube チャンネルがありません")
    it = r["items"][0]
    return {"id": it["id"], "title": it["snippet"]["title"],
            "uploads": it["contentDetails"]["relatedPlaylists"]["uploads"],
            "subscribers": int(it["statistics"].get("subscriberCount", 0)),
            "views": int(it["statistics"].get("viewCount", 0)),
            "videos": int(it["statistics"].get("videoCount", 0)),
            "hidden_subscribers": it["statistics"].get("hiddenSubscriberCount", False)}


def find_uploaded_by_marker(marker: str, max_pages: int = 2) -> str | None:
    """アップロード済み一覧から説明欄に管理IDを含む動画を探す（1ページ1単位）。"""
    yt = service()
    uploads = channel_info()["uploads"]
    token = None
    for _ in range(max_pages):
        r = yt.playlistItems().list(part="snippet", playlistId=uploads, maxResults=50, pageToken=token).execute()
        for it in r.get("items", []):
            if marker in (it["snippet"].get("description") or ""):
                return it["snippet"]["resourceId"]["videoId"]
        token = r.get("nextPageToken")
        if not token:
            break
    return None


def uploads_today_jst() -> int:
    from zoneinfo import ZoneInfo
    jst = ZoneInfo("Asia/Tokyo")
    today = datetime.now(jst).date()
    with db.connect() as con:
        rows = con.execute("SELECT scheduled_at, updated_at FROM videos WHERE youtube_id IS NOT NULL").fetchall()
    n = 0
    for r in rows:
        t = r["scheduled_at"] or r["updated_at"]
        if t and datetime.fromisoformat(t).astimezone(jst).date() == today:
            n += 1
    return n


def upload(video_id: str, publish_at_utc: datetime | None, settings: dict) -> str:
    """動画を投稿して YouTube の動画IDを返す。"""
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload

    v = db.get_video(video_id)
    if not v:
        raise KeyError(video_id)
    if v["youtube_id"]:
        return v["youtube_id"]          # 投稿済み
    if v["status"] not in ("approved", "uploading"):
        raise RuntimeError(f"承認されていない動画は投稿しません（状態: {v['status']}）")
    from .pipeline import assets_still_approved
    bad = assets_still_approved(video_id)
    if bad:
        db.update_video(video_id, status="qc_failed", error=f"承認が外れた素材を含むため投稿しません: {bad}")
        raise RuntimeError(f"承認されていない素材を含むため投稿しません: {bad}")
    marker = f"管理ID: {video_id}"
    if v["status"] == "uploading":
        # 前回の投稿が途中で落ちた可能性：先に YouTube 側を確認
        found = find_uploaded_by_marker(marker)
        if found:
            db.update_video(video_id, youtube_id=found, status="uploaded")
            db.event("warn", "upload", f"前回の投稿を検出したため再投稿しません: {found}", video_id)
            return found
    auto = settings["automation"]
    public_ok = auto.get("public_enabled", False)
    privacy = "private"
    status = {"privacyStatus": privacy, "selfDeclaredMadeForKids": bool(auto.get("made_for_kids", False)),
              # 実写の観測映像を編集したもので、現実と誤認させる合成・改変は行っていないため false。
              # 想像図・CG は画面と説明欄で明示している。
              "containsSyntheticMedia": False, "embeddable": True, "license": "youtube"}
    if public_ok and publish_at_utc:
        status["publishAt"] = publish_at_utc.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    elif public_ok and not publish_at_utc:
        status["privacyStatus"] = "public"
    else:
        status["privacyStatus"] = auto.get("privacy_when_not_public", "private")
    body = {
        "snippet": {"title": v["title"], "description": v["description"], "tags": json.loads(v["tags"] or "[]"),
                    "categoryId": "28", "defaultLanguage": "ja", "defaultAudioLanguage": "ja"},
        "status": status,
    }
    db.update_video(video_id, status="uploading", upload_attempts=(v["upload_attempts"] or 0) + 1,
                    privacy=status["privacyStatus"] + (" (予約)" if "publishAt" in status else ""),
                    scheduled_at=publish_at_utc.astimezone(timezone.utc).isoformat() if publish_at_utc else None)
    yt = service()
    media = MediaFileUpload(v["video_path"], mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
    req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
    response, retry = None, 0
    while response is None:
        try:
            _, response = req.next_chunk()
        except HttpError as e:
            if e.resp.status in RETRIABLE_STATUS and retry < 6:
                retry += 1
                time.sleep(min(60, 2 ** retry))
                continue
            if e.resp.status == 403 and b"quota" in (e.content or b"").lower():
                db.update_video(video_id, status="approved", error="API の利用上限に達しました。翌日（太平洋時間0時）以降に再試行します。")
                raise
            raise
        except (ConnectionError, TimeoutError, OSError):
            if retry < 6:
                retry += 1
                time.sleep(min(60, 2 ** retry))
                continue
            raise
    yid = response["id"]
    db.update_video(video_id, youtube_id=yid, status="uploaded", error=None)
    db.event("info", "upload", f"投稿しました: https://youtube.com/shorts/{yid}（{status['privacyStatus']}）", video_id)
    return yid
