"""日本語管理画面（Flask）。http://127.0.0.1:8765 で開く。PC の中だけで使う（外部公開しない）。"""
from __future__ import annotations

import json
import threading
import traceback
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import Flask, abort, flash, redirect, render_template, request, send_file, url_for

from .. import analytics, config, db, log, pipeline, research, scheduler, tts, youtube

L = log.get("web")
JST = ZoneInfo("Asia/Tokyo")
app = Flask(__name__)
app.secret_key = "local-dashboard"   # ローカル専用（セッションはフラッシュ表示にのみ使用）

STATUS_JA = {
    "planned": "企画中", "voiced": "音声作成済み", "rendered": "書き出し済み", "qc_failed": "品質審査NG",
    "awaiting_approval": "承認待ち", "approved": "承認済み（投稿待ち）", "uploading": "投稿中", "uploaded": "投稿済み",
    "failed": "失敗", "rejected": "却下",
}
LICENSE_JA = {"approved": "承認済み", "pending": "保留（要確認）", "rejected": "除外"}


@app.template_filter("jst")
def jst(s):
    if not s:
        return "—"
    try:
        return datetime.fromisoformat(s).astimezone(JST).strftime("%m/%d %H:%M")
    except Exception:
        return s


@app.template_filter("num")
def num(v):
    return "取得不可" if v is None else f"{int(v):,}"


@app.context_processor
def common():
    return {"STATUS_JA": STATUS_JA, "LICENSE_JA": LICENSE_JA, "job": db.kv_get("job", None)}


# ---------------- バックグラウンド処理 ----------------
_job_lock = threading.Lock()


def run_job(name: str, fn, *a):
    if not _job_lock.acquire(blocking=False):
        flash("別の処理が実行中です。終わるまでお待ちください。", "warn")
        return False

    def target():
        db.kv_set("job", {"name": name, "state": "running", "at": db.now_utc()})
        try:
            with pipeline.Lock():
                res = fn(*a)
            db.kv_set("job", {"name": name, "state": "done", "at": db.now_utc(), "result": str(res)[:300]})
        except Exception as e:
            L.error("job failed: %s", traceback.format_exc())
            db.kv_set("job", {"name": name, "state": "error", "at": db.now_utc(), "result": str(e)[:500]})
        finally:
            _job_lock.release()

    threading.Thread(target=target, daemon=True).start()
    return True


# ---------------- 画面 ----------------
@app.route("/")
def dashboard():
    settings = config.load_settings()
    s = analytics.summary()
    today = datetime.now(JST).date()
    with db.connect() as con:
        vids = [dict(r) for r in con.execute("SELECT * FROM videos ORDER BY created_at DESC LIMIT 200")]
        errors = con.execute("SELECT COUNT(*) c FROM events WHERE level='error' AND at >= datetime('now','-7 days')").fetchone()["c"]
        recent_events = [dict(r) for r in con.execute("SELECT * FROM events ORDER BY id DESC LIMIT 8")]
    uploaded = [v for v in vids if v["youtube_id"]]
    today_count = scheduler.count_on_day(today)
    slots = scheduler.upcoming_slots(settings)
    taken = {v["scheduled_at"]: v for v in uploaded if v["scheduled_at"]}
    next_items = []
    for sl in slots[:4]:
        key = sl.astimezone(timezone.utc).isoformat()
        next_items.append({"slot": sl.strftime("%m/%d %H:%M"), "video": taken.get(key)})
    counts = {}
    for v in vids:
        counts[v["status"]] = counts.get(v["status"], 0) + 1
    topics = {t["id"]: t["name"] for t in pipeline.load_topics()}
    trend = s["trend"]
    return render_template("dashboard.html", s=s, settings=settings, today_count=today_count, total=len(uploaded),
                           errors=errors, next_items=next_items, counts=counts, uploaded=uploaded[:20], topics=topics,
                           trend=trend, recent_events=recent_events, heartbeat=db.kv_get("heartbeat"),
                           authorized=youtube.is_authorized(), stats_at=db.kv_get("stats_fetched_at"),
                           suggest=analytics.suggest_slots(settings))


@app.route("/videos")
def videos():
    status = request.args.get("status")
    with db.connect() as con:
        if status:
            vids = [dict(r) for r in con.execute("SELECT * FROM videos WHERE status=? ORDER BY created_at DESC", (status,))]
        else:
            vids = [dict(r) for r in con.execute("SELECT * FROM videos ORDER BY created_at DESC LIMIT 300")]
    topics = {t["id"]: t["name"] for t in pipeline.load_topics()}
    return render_template("videos.html", vids=vids, topics=topics, status=status)


@app.route("/videos/<vid>")
def video_detail(vid):
    v = db.get_video(vid)
    if not v:
        abort(404)
    script = json.loads(v["script_json"]) if v["script_json"] else None
    qc = json.loads(v["qc_json"]) if v["qc_json"] else None
    with db.connect() as con:
        used = [dict(r) for r in con.execute(
            "SELECT a.* FROM assets a JOIN video_assets va ON va.asset_id=a.id WHERE va.video_id=?", (vid,))]
        events = [dict(r) for r in con.execute("SELECT * FROM events WHERE video_id=? ORDER BY id DESC", (vid,))]
        st = con.execute("SELECT * FROM stats WHERE youtube_id=? ORDER BY fetched_at DESC LIMIT 1", (v["youtube_id"],)).fetchone() if v["youtube_id"] else None
    return render_template("video.html", v=v, script=script, qc=qc, used=used, events=events,
                           stat=dict(st) if st else None, tags=json.loads(v["tags"] or "[]"))


@app.route("/videos/<vid>/action", methods=["POST"])
def video_action(vid):
    act = request.form.get("act")
    v = db.get_video(vid)
    if not v:
        abort(404)
    if act == "approve":
        bad = pipeline.assets_still_approved(vid)
        if bad:
            db.update_video(vid, status="qc_failed", error=f"承認が外れた素材を含むため投稿できません: {bad}")
            flash("この動画には、現在は承認されていない素材が含まれています。「作り直す」を押してください。", "warn")
        elif v["status"] == "awaiting_approval":
            db.update_video(vid, status="approved")
            db.event("info", "approve", "管理画面で承認", vid)
            flash("承認しました。次の投稿枠で投稿されます（自動投稿がONの場合）。", "ok")
        else:
            flash("この状態の動画は承認できません。", "warn")
    elif act == "reject":
        if not v["youtube_id"]:
            db.update_video(vid, status="rejected")
            db.event("info", "reject", "管理画面で却下", vid)
            flash("却下しました。", "ok")
    elif act == "regenerate":
        if run_job(f"再生成 {vid}", pipeline.regenerate, vid):
            flash("同じテーマで作り直しています（数分かかります）。", "ok")
    elif act == "upload_now":
        if v["status"] != "approved":
            flash("承認済みの動画だけ投稿できます。", "warn")
        elif run_job(f"投稿 {vid}", youtube.upload, vid, None, config.load_settings()):
            flash("投稿を開始しました。公開設定がOFFのため非公開で投稿されます。" if not config.load_settings()["automation"]["public_enabled"] else "投稿を開始しました。", "ok")
    elif act == "edit_meta":
        db.update_video(vid, title=request.form.get("title", v["title"])[:100],
                        description=request.form.get("description", v["description"])[:4900])
        flash("タイトル・説明欄を保存しました。", "ok")
    return redirect(url_for("video_detail", vid=vid))


@app.route("/media/<vid>.mp4")
def media(vid):
    v = db.get_video(vid)
    if not v or not v["video_path"] or not Path(v["video_path"]).exists():
        abort(404)
    return send_file(v["video_path"], mimetype="video/mp4", conditional=True)


@app.route("/poster/<vid>.jpg")
def poster(vid):
    v = db.get_video(vid)
    if not v or not v["thumb_path"] or not Path(v["thumb_path"]).exists():
        abort(404)
    return send_file(v["thumb_path"], mimetype="image/jpeg")


@app.route("/make", methods=["GET", "POST"])
def make():
    settings = config.load_settings()
    if request.method == "POST":
        tid = request.form.get("topic") or None
        if run_job("動画の手動生成", pipeline.create_video, tid):
            flash("動画の作成を開始しました。完成すると「承認待ち」に表示されます（3〜10分）。", "ok")
        return redirect(url_for("make"))
    ranked = research.score_topics(settings)
    return render_template("make.html", ranked=ranked)


@app.route("/assets")
def assets_page():
    status = request.args.get("status", "pending")
    with db.connect() as con:
        rows = [dict(r) for r in con.execute(
            "SELECT * FROM assets WHERE license_status=? ORDER BY fetched_at DESC LIMIT 300", (status,))]
        counts = {r["license_status"]: r["c"] for r in con.execute("SELECT license_status, COUNT(*) c FROM assets GROUP BY 1")}
    return render_template("assets.html", rows=rows, status=status, counts=counts)


@app.route("/assets/action", methods=["POST"])
def asset_action():
    aid = request.form["id"]
    act = request.form["act"]
    note = request.form.get("note", "").strip()
    if act == "approve":
        if not note:
            flash("手動で承認する場合は、確認した内容（例: 出典ページで権利表示がないことを確認）を入力してください。", "warn")
            return redirect(url_for("assets_page", status=request.form.get("back", "pending")))
        with db.connect() as con:
            con.execute("UPDATE assets SET license_status='approved', license_reason=? WHERE id=?",
                        (f"手動承認: {note}", aid))
        flash("承認しました。ファイルが未取得の場合は次回の作成時に取得します。", "ok")
    elif act == "reject":
        with db.connect() as con:
            con.execute("UPDATE assets SET license_status='rejected', license_reason=? WHERE id=?",
                        (f"手動除外: {note or '管理画面で除外'}", aid))
        flash("除外しました。", "ok")
    return redirect(url_for("assets_page", status=request.form.get("back", "pending")))


@app.route("/settings", methods=["GET", "POST"])
def settings_page():
    settings = config.load_settings()
    if request.method == "POST":
        f = request.form
        try:
            slots = [x.strip() for x in f.get("slots", "").split(",") if x.strip()]
            for x in slots:
                datetime.strptime(x, "%H:%M")
            changes = {
                "automation": {
                    "enabled": f.get("enabled") == "on",
                    "max_per_day": max(1, min(10, int(f.get("max_per_day", 3)))),
                    "slots_jst": slots or settings["automation"]["slots_jst"],
                    "require_approval": f.get("require_approval") == "on",
                },
                "video": {"min_seconds": int(f.get("min_seconds", 25)), "max_seconds": min(59, int(f.get("max_seconds", 45))),
                          "target_seconds": int(f.get("target_seconds", 35)), "preset": f.get("preset", "medium")},
                "topics": {"pinned_topic": f.get("pinned_topic", ""),
                           "explore_ratio": max(0.0, min(1.0, float(f.get("explore_ratio", 0.3))))},
                "voice": {"speaker_name": f.get("speaker_name"), "style_name": f.get("style_name"),
                          "speed": float(f.get("speed", 1.12))},
                "subtitle": {"font_size": int(f.get("font_size", 64)), "highlight_color": f.get("highlight_color"),
                             "box_opacity": float(f.get("box_opacity", 0))},
                "audio": {"bgm_style": f.get("bgm_style", "auto"), "bgm_volume_db": int(f.get("bgm_volume_db", -22)),
                          "sfx": f.get("sfx") == "on"},
                "llm": {"use_llm": f.get("use_llm") == "on", "model": f.get("llm_model", "qwen2.5:7b")},
            }
            # 公開の自動投稿は、確認チェックを入れたときだけ ON にできる
            if f.get("public_enabled") == "on":
                if f.get("public_confirm") == "on" or settings["automation"]["public_enabled"]:
                    changes["automation"]["public_enabled"] = True
                else:
                    flash("公開投稿を有効にするには、確認のチェックを入れてください。", "warn")
            else:
                changes["automation"]["public_enabled"] = False
            if changes["video"]["min_seconds"] >= changes["video"]["max_seconds"]:
                raise ValueError("動画時間の最小は最大より短くしてください")
            config.save_settings(changes)
            flash("設定を保存しました。", "ok")
        except Exception as e:
            flash(f"保存できませんでした: {e}", "warn")
        return redirect(url_for("settings_page"))
    voices = []
    try:
        vv = tts.Voicevox(settings["voice"]["engine_url"])
        voices = [{"name": s["name"], "styles": [st["name"] for st in s["styles"]]} for s in vv.speakers()]
    except Exception:
        pass
    lic = db.kv_get("voice_licenses", {}) or {}
    topics = pipeline.load_topics()
    return render_template("settings.html", s=settings, voices=voices, lic=lic, topics=topics)


@app.route("/voice/check", methods=["POST"])
def voice_check():
    settings = config.load_settings()
    name = request.form.get("speaker_name")
    try:
        vv = tts.Voicevox(settings["voice"]["engine_url"])
        info = vv.check_license(vv.resolve(name, request.form.get("style_name", "ノーマル")))
        flash(f"{name}: {'商用利用可（クレジット ' + info['credit'] + '）' if info['commercial_ok'] else '収益化での利用は規約上確認が必要なため使用不可'}"
              + ("／企業が関わる場合は事前確認が必要" if info["needs_prior_check"] else ""), "ok" if info["commercial_ok"] else "warn")
    except Exception as e:
        flash(f"確認できませんでした: {e}", "warn")
    return redirect(url_for("settings_page"))


@app.route("/logs")
def logs():
    level = request.args.get("level")
    with db.connect() as con:
        if level:
            ev = [dict(r) for r in con.execute("SELECT * FROM events WHERE level=? ORDER BY id DESC LIMIT 300", (level,))]
        else:
            ev = [dict(r) for r in con.execute("SELECT * FROM events ORDER BY id DESC LIMIT 300")]
    return render_template("logs.html", events=ev, level=level)


@app.route("/youtube", methods=["GET", "POST"])
def youtube_page():
    if request.method == "POST":
        if run_job("YouTube 認証", youtube.credentials, True):
            flash("ブラウザで Google アカウントを選び、許可してください。", "ok")
        return redirect(url_for("youtube_page"))
    info, err = None, None
    if youtube.is_authorized():
        try:
            info = youtube.channel_info()
        except Exception as e:
            err = str(e)
    return render_template("youtube.html", info=info, err=err, has_client=youtube.CLIENT_SECRET.exists(),
                           client_path=str(youtube.CLIENT_SECRET))


@app.route("/run/cycle", methods=["POST"])
def run_cycle():
    if run_job("定期処理（手動実行）", scheduler_cycle_nolock):
        flash("定期処理を実行しています。", "ok")
    return redirect(url_for("dashboard"))


def scheduler_cycle_nolock():
    # run_job が Lock を取るので、ここではロックなしで実行する
    import contextlib
    orig = pipeline.Lock
    pipeline.Lock = lambda *a, **k: contextlib.nullcontext()
    try:
        return scheduler.cycle()
    finally:
        pipeline.Lock = orig


def run():
    config.ensure_dirs()
    db.init()
    s = config.load_settings()["dashboard"]
    print(f"管理画面: http://{s['host']}:{s['port']}  （終了するにはこのウィンドウを閉じる）")
    app.run(host=s["host"], port=int(s["port"]), debug=False, threaded=True)
