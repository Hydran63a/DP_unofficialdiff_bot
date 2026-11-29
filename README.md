# IIDX DP おすすめ Bot（非公式）

INFINITAS のプレーデータ（KONAMI 公式 CSV）と、[SNJ@KMZS DP非公式難易度表](https://zasa.sakura.ne.jp/dp/) を組み合わせて、
指定した非公式難易度帯から **未プレイ・未クリアの譜面を4曲** おすすめする Misskey Bot です。

コードの仕組みは [docs/コード解説.md](docs/コード解説.md) で説明しています。

## セットアップ（Windows / PowerShell）

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
Copy-Item .env.example .env
python main.py check
```

## 使い方

```powershell
python main.py update-table                       # 難易度表を取得（24時間はキャッシュを使う）
python main.py import-csv data\csv\XXXX_dp_score.csv  # 公式 CSV を取り込む
python main.py recommend                          # おすすめを表示（.env の LEVEL_RANGE）
python main.py recommend --range 12.0-12.2        # 難易度帯を指定
python main.py unmatched                          # 難易度表に見つからない曲の一覧
python -m pytest                                  # テスト
```

投稿するには `.env` に `MISSKEY_HOST`・`MISSKEY_TOKEN` を書き、`ENABLE_POSTING=true` にします。

## Bot（VPS で動かす）

```powershell
python main.py post --dry-run     # 定期投稿の文を確認（毎日 19:00 に VPS のタイマーから python main.py post）
python main.py reply --dry-run    # メンションの処理を試す（1分ごとに VPS のタイマーから python main.py reply）
```

- **定期投稿**：毎日 19:00 に、`LEVEL_RANGE`（初期値 8.5〜10.2）の未プレイ・未クリア（`TARGET_CLEARS=NO PLAY,FAILED`）から4譜面。公開範囲は public＋連合なし（ローカルタイムラインのみ）。1日1回まで
- **CSV の更新**：Bot に CSV を添付してメンションすると取り込み、結果（ランプが上がった譜面・残りの譜面数）を返信。反応するのは `OWNER_USERNAME` の人だけ
- 設置手順は [deploy/README.md](deploy/README.md)

## 仕様メモ

- **クリア状態** は公式 CSV から読みます。INFINITAS 限定曲は難易度表に無いので、表示やおすすめには出ません（CSV のバージョンが「INFINITAS」でも、1116 のようにあとで AC に入って難易度表にある曲は対象になります）
- **INFINITAS にある譜面と☆** は [BEMANIWiki の INFINITAS 全曲リスト](https://bemaniwiki.com/?beatmania+IIDX+INFINITAS/%E5%85%A8%E6%9B%B2%E3%83%AA%E3%82%B9%E3%83%88) で判断します（7日に1回取得）。LEGGENDARIA など INFINITAS に無い譜面は除き、☆は INFINITAS の値を使います
- 公式 CSV に無い曲（BIT で解禁していない曲など）も、INFINITAS にある曲なら未プレイ（NO PLAY）として扱います
- **未プレイ・未クリア** の初期設定は CLEAR 未満（NO PLAY / FAILED / ASSIST / EASY）。`TARGET_CLEARS` で変更できます
- 全曲表（run.php）は現行 AC（ZINRAI）収録曲だけなので、AC から削除された曲は**過去作の難易度表**（rank.php）から補います。過去作の表は30日に1回、3秒ずつ間を空けて取得します（`PAST_TABLE_CACHE_DAYS`）
- 過去作・CS の表（CS 3rd〜CS EMPRESS）でも補います。足りない譜面だけを譜面単位で補います
- 曲名の表記ゆれ（Amor De Verao / Amor De Verão など）は `data/title_aliases.json` で読み替えます。大文字・小文字は区別します（SHOOTING STAR と Shooting Star が別の曲のため）
- 同じ譜面は `NO_REPEAT_DAYS` 日のあいだ、なるべく再びおすすめしません

## 連携サイト（site/）

> このリポジトリには Bot だけを入れています。連携サイト（`site/`・`tools/serve_site.py`）は別に管理しています。

PHP を使わない静的なサイトです（HTML・CSS・JavaScript のみ）。ロリポップのどのプランでも動きます。

- CSV を選ぶと、**ブラウザの中だけで**読み込んで難易度表にクリアランプを表示します（サーバーには送りません。保存先はブラウザの localStorage）
- ライト／ダーク／自動（OS の設定に合わせる）のテーマ切り替えつき。テーマ色はピンク
- 「データを消す」は、押すと「本当に消しますか？ 消す／やめる」が出る2段階（10秒で自動的に取り消し）
- 保存は Cookie ではなく localStorage（Cookie は約4KBまでで、プレーデータが入らないため）。絞り込みの設定も保存して次回に復元。保存できないブラウザでは警告を表示
- 譜面の種類だけに色を付けています（NORMAL 水色・HYPER オレンジ〜黄色・ANOTHER 赤・LEGGENDARIA 紫）
- 最終プレーで絞り込めます（すべて／30日以内／30日以上前。プレー記録が無い譜面は30日の2つには入りません）
- クリアランプで絞り込めます（件数つき。「CLEAR未満」「EASY未満」のまとめて選ぶボタンあり）。難易度ごとの見出しにランプの内訳の帯を表示
- BP（BAD+POOR。CSV の「ミスカウント」）と、最終プレー日（今年は 11/02、去年以前は 25/11/02 の形）を表示します。日付にマウスを乗せると、最終プレー日時と最終スコア更新時刻を表示

### 更新とアップロード

```powershell
python main.py export-site        # site/data/table.js を作り直す（難易度表のデータ）
python tools/serve_site.py        # 自分の PC で確認 → http://localhost:8765/
```

`site/` フォルダの中身（`cgi-test/` 以外）を、FTP でロリポップの `public_html/dp/` などにアップロードします。
`style.css` や `app.js` を書き換えたら、`index.html` の `?v=1` の数字を増やしてください。

### CGI の動作確認（Bot との連携の準備）

`site/cgi-test/test.cgi` の先頭のコメントの手順で、ロリポップで Python の CGI が動くか確かめます。
動けば、次の段階で「サイトに送った CSV をサーバーに保存 → VPS の Bot が取りに行く」仕組みを作ります。

## 今後の予定

- [ ] メンションで難易度帯を指定（例「@bot 12.0-12.2」）
- [x] 連携サイト（表示のみ・CSV はブラウザ内で処理）
- [ ] サイトから CSV をサーバーに保存（Python CGI。ロリポップのプラン変更後）→ VPS の Bot が取得して `Store.import_records(..., source="web")`
- [x] 定期投稿（毎日 19:00・systemd タイマー）
- [x] メンションで CSV を送ってクリア状態を更新
