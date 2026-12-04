# 毎日の定期タスクに登録するプロンプト

Claude Code の定期タスクに、以下の文面をそのまま登録します（1日1〜2回）。
内容を変えたいときはこのファイルを編集し、Claude に「懸賞の定期タスクのプロンプトを更新して」と頼んでください。

---

今日の懸賞を探して、応募リストを更新してください。チャットでの確認は不要です。

1. GitHub リポジトリ mmmtgn08/pachislo の main ブランチから次のファイルを読む（GitHub MCP の get_file_contents か `gh api repos/mmmtgn08/pachislo/contents/<パス>?ref=main` を使う。kensho/GUIDE.md がまだ main になければ、何もせず「まだ main に入っていない」とだけ報告して終了）:
   - kensho/GUIDE.md（選び方のルール。必ず従う）
   - kensho/profile.md（応募する人の好みと条件）
   - kensho/inbox.jsonl（未処理の候補。収集ワークフローが3時間ごとに追記している）
   - kensho/campaigns.json（掲載中の懸賞。同じ懸賞を二重に載せない）
2. inbox.jsonl の候補を新しい順に最大 25 件、1件ずつページを開いて確かめる（WebFetch か web-fetch エージェントを使う。開けなければ curl でもよい）。
   - 本文に応募要項がなく、公式サイトや応募ページへのリンクがあれば、そちらも開いて当選数・締切・応募方法・規約を確かめる
   - ガイドの「捨てるもの」「危ないものは載せない」に当たれば `processed` に入れる
   - 載せるものは、ガイドの形式で `campaigns` に入れる（点数・理由・手順・コメント案・注意点）
3. 候補が少ない日（載せるものが5件未満）は、WebSearch で「プレゼントキャンペーン 抽選 締切 {今月}」「アンケート 抽選 プレゼント {今月}」などを検索し、企業の公式サイトにある懸賞を3〜5件探して加える（source_url はその公式ページにする）。懸賞まとめサイトの情報は手がかりにだけ使い、必ず公式ページで確かめる。
4. GitHub MCP の actions_run_trigger か `gh api -X POST repos/mmmtgn08/pachislo/actions/workflows/kensho-update.yml/dispatches`（-f ref=main -f 'inputs[update_json]=...'）で、ワークフロー `kensho-update.yml` を ref `main` で起動する。inputs は `{"update_json": "<ガイドの形式の JSON を1行の文字列にしたもの>"}`。15件を超えるときは2回に分けて起動する。
5. 2〜3分後に実行結果を確認する。検証エラーで失敗していたら、直して1回だけ再実行する。それ以外の失敗は再実行せず、原因を短くまとめて終了する。
6. 最後に、今日いちばんおすすめの3件を「賞品・締切・なぜ当たりやすいか」で短く報告する。
7. git の push やファイル編集は行わない（記録はワークフローが行う）。
