"""コマンドライン。

  python -m nss check            環境チェック（Phase 1）
  python -m nss init             データベース初期化
  python -m nss topics           テーマのスコア一覧
  python -m nss factcheck        事実バンクを出典ページと照合
  python -m nss make [topic_id]  動画を1本作る（承認待ちになる）
  python -m nss approve <id>     動画を承認
  python -m nss upload <id>      承認済み動画を今すぐ投稿（公開設定がOFFなら非公開）
  python -m nss auth             YouTube の OAuth 認証（ブラウザが開く）
  python -m nss stats            再生数を取得
  python -m nss cycle            定期実行（タスクスケジューラ用）
  python -m nss dashboard        管理画面を起動
"""
from __future__ import annotations

import json
import sys


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 0
    cmd, args = argv[0], argv[1:]
    from . import config, db
    config.ensure_dirs()
    db.init()
    if cmd == "check":
        from . import envcheck
        rep = envcheck.run()
        envcheck.print_report(rep)
        return 0 if rep["ok"] else 1
    if cmd == "init":
        print("OK:", config.DB_PATH)
        return 0
    if cmd == "topics":
        from . import research
        for r in research.score_topics(config.load_settings()):
            print(f"{r['score']:6.2f}  {r['topic_id']:20s} {r['name']}  {json.dumps(r['breakdown'], ensure_ascii=False)}")
        return 0
    if cmd == "factcheck":
        from . import factcheck, pipeline
        bad = 0
        for t in pipeline.load_topics():
            v = factcheck.verify_topic(t)
            ok = len(v["facts"])
            bad += len(t["facts"]) - ok
            print(f"{t['id']:20s} {ok}/{len(t['facts'])}")
        return 1 if bad else 0
    if cmd == "make":
        from . import pipeline
        vid = pipeline.create_video(args[0] if args else None)
        v = db.get_video(vid)
        print(vid, v["status"], v["title"], v["video_path"])
        return 0
    if cmd == "approve":
        from . import pipeline
        bad = pipeline.assets_still_approved(args[0])
        if bad:
            print("承認されていない素材を含むため承認できません:", bad)
            return 1
        db.update_video(args[0], status="approved")
        print("承認しました:", args[0])
        return 0
    if cmd == "upload":
        from . import youtube
        print(youtube.upload(args[0], None, config.load_settings()))
        return 0
    if cmd == "auth":
        from . import youtube
        youtube.credentials(interactive=True)
        print("認証しました:", youtube.channel_info()["title"])
        return 0
    if cmd == "stats":
        from . import analytics
        print(analytics.fetch_all())
        return 0
    if cmd == "cycle":
        from . import scheduler
        print(json.dumps(scheduler.safe_cycle(), ensure_ascii=False, default=str))
        return 0
    if cmd == "dashboard":
        from .web.app import run
        run()
        return 0
    print("不明なコマンド:", cmd)
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
