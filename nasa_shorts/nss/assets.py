"""映像素材の収集・権利判定・品質判定・キャッシュ。

流れ: 検索 → メタデータで権利判定（license.classify）→ 承認済みのみダウンロード
      → 解像度・黒画面・テロップを解析 → 品質スコア → DB に保存（出典URL・作者・判定理由つき）
権利が自動確認できない素材は pending（保留）として保存だけし、動画には使わない。
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from . import analyze, config, db, license, log, net
from .sources import nasa_images, svs

L = log.get("assets")


def _local_path(asset_id: str, url: str) -> Path:
    ext = Path(url.split("?")[0]).suffix.lower() or ".bin"
    h = hashlib.sha1(asset_id.encode()).hexdigest()[:10]
    safe = re.sub(r"[^A-Za-z0-9_-]+", "_", asset_id)[:60]
    return config.ASSET_DIR / f"{safe}_{h}{ext}"


def _save(row: dict) -> None:
    cols = list(row)
    with db.connect() as con:
        con.execute(
            f"INSERT INTO assets({','.join(cols)}) VALUES ({','.join('?' * len(cols))}) "
            f"ON CONFLICT(id) DO UPDATE SET {','.join(f'{c}=excluded.{c}' for c in cols if c not in ('id', 'use_count'))}",
            [row[c] for c in cols])


def _known(asset_id: str) -> dict | None:
    with db.connect() as con:
        r = con.execute("SELECT * FROM assets WHERE id=?", (asset_id,)).fetchone()
    return dict(r) if r else None


PRODUCED_TITLE = re.compile(r"this week @nasa|sciencecasts|what's up|nasa explorers|nasa science live|"
                            r"behind the spacecraft|ask an astronomer|q&a|tour|episode|trailer|news|update|"
                            r"directors cut|short version|explainer|in a minute|nasa 360|press|briefing", re.I)


def _produced_feature(it: dict) -> str | None:
    """編集済みの解説動画（字幕・ナレーション・人物・図表を含む）を除外する。
    これらを切り貼りすると「再利用されたコンテンツ」に近づき、人物の肖像の問題も出やすい。"""
    if it["media_type"] != "video":
        return None
    nid = it["nasa_id"] or ""
    if re.match(r"^(GSFC|JSC|KSC|MSFC|ARC|LARC|GRC|AFRC|HQ|JPL)_\d{8}_.*_m\d+", nid) or re.search(r"_m\d{4,}", nid):
        return "編集済みの解説動画（字幕・ナレーション・人物を含むため不使用）"
    if PRODUCED_TITLE.search(it["title"] or ""):
        return "番組・解説動画のため不使用"
    if len(it.get("description") or "") > 1500:
        return "長い解説付きの編集動画のため不使用"
    return None


GLOBAL_EXCLUDE = ["saturn v", "saturn ib", "saturn 1b", "saturn-v", "juno beach", "mercury program", "project mercury",
                  "mercury seven", "mercury-redstone", "mercury-atlas", "apollo", "artemis", "launch", "rocket",
                  "logo", "poster", "infographic", "chart", "graph", "diagram", "map of", "spacesuit"]


def _relevant(item_text: str, keywords: list[str], exclude: list[str] | None = None, title: str = "") -> bool:
    """テーマとの関連性。タイトルかキーワードに含まれることを優先し、紛らわしい語（Saturn V など）は除外。"""
    t = item_text.lower()
    for x in GLOBAL_EXCLUDE + (exclude or []):
        if x in t and not any(x in k.lower() for k in keywords):
            return False
    return any(k.lower() in t for k in keywords)


def collect_nasa_images(topic: dict, settings: dict, want: int = 6) -> list[dict]:
    src = settings["sources"]
    found = []
    for q in topic["queries"]:
        for media_type in ("video", "image"):
            try:
                items = nasa_images.search(q, media_type, page_size=25)
            except Exception as e:
                L.warning("NASA 検索失敗 %s: %s", q, e)
                continue
            for it in items:
                if not it["nasa_id"]:
                    continue
                aid = f"nasa_images:{it['nasa_id']}"
                known = _known(aid)
                if known:
                    if known["license_status"] == "approved" and known["local_path"] and Path(known["local_path"]).exists():
                        found.append(known)
                    continue
                text = " ".join([it["title"] or "", it["description"] or "", " ".join(it["keywords"])])
                if not _relevant(text, topic["keywords"], topic.get("exclude")):
                    continue
                produced = _produced_feature(it)
                if produced:
                    _save({"id": aid, "source": "nasa_images", "media_type": media_type, "title": it["title"],
                           "description": (it["description"] or "")[:3000], "keywords": json.dumps(it["keywords"], ensure_ascii=False),
                           "creator": it.get("secondary_creator") or it.get("center") or "", "center": it.get("center"),
                           "date_created": it.get("date_created"), "page_url": it["page_url"], "media_url": None,
                           "local_path": None, "width": None, "height": None, "duration": None,
                           "license_status": "rejected", "license_reason": produced, "visual_kind": "unknown",
                           "quality_score": 0, "topic_hint": topic["id"], "fetched_at": db.now_utc()})
                    continue
                meta = dict(it)
                meta["creator"] = it.get("secondary_creator") or it.get("photographer")
                status, reason, visual = license.classify(meta)
                rights = {}
                if status == "approved":
                    # メタデータ（XMP/Exif）の権利項目も確認する
                    try:
                        rm = nasa_images.rights_metadata(it["nasa_id"])
                        rights = rm["fields"]
                        meta["rights"] = " ".join(f"{k} {v}" for k, v in rights.items() if "right" in k.lower())
                        meta["credit"] = " ".join(v for k, v in rights.items() if "credit" in k.lower())
                        status, reason, visual = license.classify(meta)
                    except Exception as e:
                        status, reason = "pending", f"メタデータを取得できない（{e.__class__.__name__}）"
                row = {
                    "id": aid, "source": "nasa_images", "media_type": media_type,
                    "title": it["title"], "description": (it["description"] or "")[:3000],
                    "keywords": json.dumps(it["keywords"], ensure_ascii=False),
                    "creator": meta.get("credit") or meta.get("creator") or it.get("center") or "",
                    "center": it.get("center"), "date_created": it.get("date_created"),
                    "page_url": it["page_url"], "media_url": None, "local_path": None,
                    "width": None, "height": None, "duration": None,
                    "license_status": status, "license_reason": reason, "visual_kind": visual,
                    "quality_score": 0, "topic_hint": topic["id"], "fetched_at": db.now_utc(),
                }
                if status != "approved":
                    _save(row)
                    continue
                try:
                    files = nasa_images.asset_files(it["nasa_id"])
                    url = nasa_images.pick_file(files, media_type)
                    if not url:
                        row.update(license_status="rejected", license_reason="適切な画質のファイルがない")
                        _save(row)
                        continue
                    # 大きすぎる原本は一段小さいファイルにする
                    size = net.head_size(url)
                    if size and size > src["max_download_mb"] * 1024 * 1024 * 0.5 and media_type == "video":
                        alt = next((f for f in files if f.lower().endswith("~large.mp4")), None)
                        url = alt or url
                    path = net.download(url, _local_path(aid, url), src["max_download_mb"])
                    row.update(media_url=url, local_path=str(path))
                    _qualify(row, src)
                except Exception as e:
                    row.update(license_status="pending", license_reason=f"取得失敗: {e}"[:300])
                _save(row)
                if row["license_status"] == "approved":
                    found.append(row)
                if len(found) >= want:
                    return found
    return found


def collect_svs(topic: dict, settings: dict, want: int = 2) -> list[dict]:
    src = settings["sources"]
    found = []
    for q in topic["queries"][:2]:
        try:
            results = svs.search(q, limit=12)
        except Exception as e:
            L.warning("SVS 検索失敗 %s: %s", q, e)
            continue
        for r in results:
            aid = f"svs:{r['id']}"
            known = _known(aid)
            if known:
                if known["license_status"] == "approved" and known["local_path"] and Path(known["local_path"]).exists():
                    found.append(known)
                continue
            if r.get("result_type") not in ("Visualization", "Animation", "B-Roll", "Produced Video"):
                continue
            try:
                d = svs.detail(r["id"])
            except Exception:
                continue
            vids = [v for v in svs.videos_of(d) if (v.get("height") or 0) >= src["min_video_height"]]
            # 音声（音楽・ナレーション）は使わないので Music 表記は判定から外す
            desc = re.sub(r"Music:.*?(?:\.|$)", "", (d.get("description") or "") + " " + (vids[0]["alt"] if vids else ""))
            kws = d.get("keywords") or []
            text = " ".join([d.get("title") or "", desc, " ".join(kws)])
            if not _relevant(text, topic["keywords"], topic.get("exclude")):
                continue
            credit = svs.credit_text(d)
            meta = {"title": d.get("title"), "description": desc, "keywords": kws,
                    "creator": "NASA Scientific Visualization Studio; " + credit}
            status, reason, visual = license.classify(meta)
            if d.get("page_type") == "Visualization" and visual == "unknown":
                visual = "cg"
            row = {
                "id": aid, "source": "svs", "media_type": "video", "title": d.get("title"),
                "description": desc[:3000], "keywords": json.dumps(kws, ensure_ascii=False),
                "creator": "NASA's Scientific Visualization Studio", "center": "GSFC",
                "date_created": d.get("release_date"), "page_url": f"https://svs.gsfc.nasa.gov/{r['id']}/",
                "media_url": None, "local_path": None, "width": None, "height": None, "duration": None,
                "license_status": status, "license_reason": reason + "（素材の音声は使用しない）",
                "visual_kind": visual, "quality_score": 0, "topic_hint": topic["id"], "fetched_at": db.now_utc(),
            }
            if status == "approved" and vids:
                # 縦型（VERT）の完成動画はそのまま流用に近くなるので避け、横長の可視化を優先
                vids.sort(key=lambda v: ("vert" in v["url"].lower(), -(v.get("height") or 0)))
                url = vids[0]["url"]
                try:
                    path = net.download(url, _local_path(aid, url), src["max_download_mb"])
                    row.update(media_url=url, local_path=str(path))
                    _qualify(row, src)
                except Exception as e:
                    row.update(license_status="pending", license_reason=f"取得失敗: {e}"[:300])
            elif status == "approved":
                row.update(license_status="rejected", license_reason="十分な解像度の動画がない")
            _save(row)
            if row["license_status"] == "approved":
                found.append(row)
            if len(found) >= want:
                return found
    return found


def _qualify(row: dict, src: dict) -> None:
    """解像度・長さ・中身を確認して品質スコアを付ける。基準未満は rejected。"""
    p = Path(row["local_path"])
    if row["media_type"] == "video":
        info = analyze.ffprobe(p)
        row.update(width=info["width"], height=info["height"], duration=info["duration"])
        if min(info["width"], info["height"]) < src["min_video_height"]:
            row.update(license_status="rejected", license_reason=f"低画質 ({info['width']}x{info['height']})")
            return
        if info["duration"] < 4:
            row.update(license_status="rejected", license_reason="短すぎる")
            return
        an = analyze.analyze_video(p, step=1.0, max_samples=240)
        good = [s for s in an["samples"] if s["mean"] >= 10 and s["text"] <= 0.5]
        if len(good) < 4:
            row.update(license_status="rejected", license_reason="使える映像区間が少ない（黒画面・テロップが多い）")
            return
        sharp = sum(min(s["sharp"] / 400, 2) for s in good) / len(good)
        row["quality_score"] = round(sharp + min(info["height"], 2160) / 1080 + len(good) / len(an["samples"]), 3)
        _cache_analysis(p, an)
    else:
        a = analyze.analyze_image(p)
        row.update(width=a["width"], height=a["height"])
        if max(a["width"], a["height"]) < src["min_image_width"] or min(a["width"], a["height"]) < 1000:
            row.update(license_status="rejected", license_reason=f"低解像度 ({a['width']}x{a['height']})")
            return
        if a["score"] < 0:
            row.update(license_status="rejected", license_reason="黒画面・文字中心の画像")
            return
        row["quality_score"] = round(a["score"] - (1.0 if row.get("visual_kind") == "falsecolor" else 0), 3)


def _cache_analysis(path: Path, an: dict) -> None:
    out = path.with_suffix(".analysis.json")
    out.write_text(json.dumps(an, ensure_ascii=False), encoding="utf-8")


def load_analysis(path: Path) -> dict:
    """詳細解析（0.5秒間隔）。キャッシュがあれば使う。"""
    fine = path.with_suffix(".analysis05.json")
    if fine.exists():
        return json.loads(fine.read_text(encoding="utf-8"))
    an = analyze.analyze_video(path, step=0.5, max_samples=900)
    fine.write_text(json.dumps(an, ensure_ascii=False), encoding="utf-8")
    return an


def approved_for_topic(topic: dict, max_uses: int) -> list[dict]:
    with db.connect() as con:
        rows = con.execute(
            "SELECT * FROM assets WHERE license_status='approved' AND local_path IS NOT NULL AND use_count < ? "
            "AND (topic_hint=? ) ORDER BY quality_score DESC", (max_uses, topic["id"])).fetchall()
    return [dict(r) for r in rows if Path(r["local_path"]).exists()]


def gather(topic: dict, settings: dict, need: int = 4) -> list[dict]:
    """テーマに使える承認済み素材を集める（キャッシュ優先、足りなければ取得）。"""
    max_uses = settings["sources"]["max_asset_uses"]
    have = approved_for_topic(topic, max_uses)
    if len(have) < need:
        collect_nasa_images(topic, settings, want=need + 2)
        have = approved_for_topic(topic, max_uses)
    if len(have) < need:
        collect_svs(topic, settings, want=2)
        have = approved_for_topic(topic, max_uses)
    # 動画を優先しつつ静止画も混ぜる
    vids = [a for a in have if a["media_type"] == "video"]
    imgs = [a for a in have if a["media_type"] == "image"]
    ordered = []
    while vids or imgs:
        if vids:
            ordered.append(vids.pop(0))
        if vids:
            ordered.append(vids.pop(0))
        if imgs:
            ordered.append(imgs.pop(0))
    return ordered


def recheck_licenses() -> int:
    """判定ルールの更新後、承認済み素材を最新ルールで再判定する。承認が外れた素材は以後使わない。"""
    from . import license as lic
    changed = 0
    with db.connect() as con:
        rows = [dict(r) for r in con.execute("SELECT * FROM assets WHERE license_status='approved'")]
    for r in rows:
        meta = {"title": r["title"], "description": r["description"], "creator": r["creator"], "center": r["center"],
                "keywords": json.loads(r["keywords"] or "[]")}
        st, reason, _ = lic.classify(meta)
        if st != "approved":
            with db.connect() as con:
                con.execute("UPDATE assets SET license_status=?, license_reason=? WHERE id=?",
                            (st, "再判定: " + reason, r["id"]))
            changed += 1
    return changed
