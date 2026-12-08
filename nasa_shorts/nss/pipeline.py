"""動画1本を作る一連の処理。各段階の結果を DB とファイルに保存し、途中で落ちても続きから再開できる。"""
from __future__ import annotations

import json
import os
import random
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

from . import assets as assets_mod
from . import config, db, factcheck, log, metadata, qc, render, research, script_gen, tts

L = log.get("pipeline")


class Lock:
    """多重起動防止（タスクスケジューラと手動実行が重なっても安全）。古いロックは2時間で無効。"""

    def __init__(self, name: str = "run"):
        self.path = config.DATA_DIR / f"{name}.lock"

    def __enter__(self):
        config.ensure_dirs()
        if self.path.exists():
            age = time.time() - self.path.stat().st_mtime
            if age < 7200:
                raise RuntimeError("別の処理が実行中です（data/run.lock）。")
            self.path.unlink(missing_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return self

    def __exit__(self, *a):
        self.path.unlink(missing_ok=True)


def new_video_id() -> str:
    return datetime.now().strftime("nss-%Y%m%d-%H%M%S-") + f"{random.randint(0, 0xffff):04x}"


def load_topics() -> list[dict]:
    return config.load_json("facts.json")["topics"]


def topic_by_id(tid: str) -> dict:
    for t in load_topics():
        if t["id"] == tid:
            return t
    raise KeyError(f"テーマが見つかりません: {tid}")


def create_video(topic_id: str | None = None, seed: int | None = None, video_id: str | None = None) -> str:
    """動画を1本作成する。承認待ち（または承認済み）まで進める。戻り値: video_id"""
    settings = config.load_settings()
    db.init()
    if topic_id is None:
        topic_id = research.choose_topic(settings)
    topic = factcheck.verify_topic(topic_by_id(topic_id))
    vid = video_id or new_video_id()
    seed = seed if seed is not None else random.randint(1, 10_000_000)
    work = config.WORK_DIR / vid
    work.mkdir(parents=True, exist_ok=True)
    if not db.get_video(vid):
        with db.connect() as con:
            con.execute("INSERT INTO videos(id, topic_id, theme, status, created_at, updated_at) VALUES (?,?,?,?,?,?)",
                        (vid, topic_id, topic.get("theme"), "planned", db.now_utc(), db.now_utc()))
    db.event("info", "plan", f"テーマ「{topic['name']}」で作成開始", vid)
    try:
        # 1) 素材
        pool = assets_mod.gather(topic, settings, need=4)
        if len(pool) < 2:
            raise RuntimeError(f"承認済みの素材が不足しています（{len(pool)}件）。管理画面の素材一覧で保留中の素材を確認してください。")
        db.event("info", "assets", f"承認済み素材 {len(pool)} 件", vid)

        # 2) 台本 → 3) ナレーション（長さが範囲外なら事実の数を変えて作り直す）
        perf = research.hook_performance()
        narr = None
        for attempt in range(4):
            script = script_gen.generate(topic, settings, seed + attempt * 101, perf)
            texts = [s["text"] for s in script["segments"]]
            narr_wav = work / "narration.wav"
            try:
                narr = tts.narrate(texts, settings, narr_wav)
            except tts.VoiceError as e:
                if "不適切" in str(e):
                    db.event("warn", "voice", str(e), vid)
                    continue
                raise
            total = narr["duration"] + render.TAIL
            vs = settings["video"]
            if vs["min_seconds"] <= total <= vs["max_seconds"]:
                break
            db.event("info", "voice", f"長さ {total:.1f}秒 が範囲外のため台本を調整", vid)
            narr = None
        if narr is None:
            raise RuntimeError("指定の長さに収まる台本を作れませんでした")
        (work / "script.json").write_text(json.dumps(script, ensure_ascii=False, indent=1), encoding="utf-8")
        (work / "narration.json").write_text(json.dumps(narr, ensure_ascii=False, indent=1), encoding="utf-8")
        db.update_video(vid, status="voiced", script_json=json.dumps(script, ensure_ascii=False),
                        hook_pattern=script["hook_key"], script_engine=script["engine"])

        # 4) 編集・書き出し
        out = config.OUT_DIR / f"{vid}.mp4"
        res = render.render(script, narr, narr_wav, topic, pool, settings, work, out, seed)
        used_ids = list(dict.fromkeys(s["asset_id"] for s in res["scenes"]))
        used_assets = [a for a in pool if a["id"] in used_ids]
        db.update_video(vid, status="rendered", video_path=str(out), thumb_path=res["poster"], duration=res["duration"])

        # 5) 品質審査
        report = qc.check(out, settings, script, used_assets)
        rng = random.Random(seed)
        title = metadata.title_for(topic, script, rng, used_assets)
        desc = metadata.description_for(vid, topic, script, used_assets, narr)
        tags = metadata.tags_for(topic)
        with db.connect() as con:
            for aid in used_ids:
                con.execute("INSERT OR IGNORE INTO video_assets(video_id, asset_id) VALUES (?,?)", (vid, aid))
                con.execute("UPDATE assets SET use_count = use_count + 1 WHERE id=?", (aid,))
        if not report["passed"]:
            db.update_video(vid, status="qc_failed", qc_json=json.dumps(report, ensure_ascii=False), title=title,
                            description=desc, tags=json.dumps(tags, ensure_ascii=False))
            db.event("error", "qc", "品質審査に不合格: " + ", ".join(c["name"] for c in report["checks"] if not c["ok"]), vid)
            return vid
        script_gen.mark_hook_used(script["hook_key"])
        needs_approval = settings["automation"]["require_approval"] or script["engine"].startswith("llm")
        db.update_video(vid, status="awaiting_approval" if needs_approval else "approved",
                        qc_json=json.dumps(report, ensure_ascii=False), title=title, description=desc,
                        tags=json.dumps(tags, ensure_ascii=False), error=None)
        db.event("info", "render", f"完成: {title}（{res['duration']:.1f}秒）", vid)
        # 作業ファイルは最小限残す（台本・ナレーション情報は再生成用に保持）
        for f in work.glob("scene_*.mp4"):
            f.unlink(missing_ok=True)
        (work / "base.mp4").unlink(missing_ok=True)
        return vid
    except Exception as e:
        L.exception("動画作成に失敗: %s", vid)
        db.update_video(vid, status="failed", error=str(e)[:2000])
        db.event("error", "pipeline", f"失敗: {e}", vid)
        raise


def regenerate(video_id: str) -> str:
    """同じテーマで作り直す（未投稿のものだけ）。元の動画は rejected にする。"""
    v = db.get_video(video_id)
    if not v:
        raise KeyError(video_id)
    if v["youtube_id"]:
        raise RuntimeError("投稿済みの動画は作り直せません")
    db.update_video(video_id, status="rejected")
    return create_video(v["topic_id"])


def assets_still_approved(video_id: str) -> list[str]:
    """動画に使った素材のうち、現在は承認されていないものを返す（権利の再判定で外れた場合など）。"""
    with db.connect() as con:
        rows = con.execute("SELECT a.id, a.license_status FROM assets a JOIN video_assets va ON va.asset_id=a.id "
                           "WHERE va.video_id=?", (video_id,)).fetchall()
    return [r["id"] for r in rows if r["license_status"] != "approved"]
