# VPS への設置手順（systemd タイマーで動かす）

saizeriya-bot と同じ VPS（Ubuntu）に置く手順です。コマンドは特に書いていなければ VPS 上で実行します。

動くもの:

| タイマー | 何をするか |
|---|---|
| `dpbot-post.timer` | 毎日 19:00（日本時間）におすすめ譜面を投稿（ローカルタイムラインのみ・連合なし） |
| `dpbot-reply.timer` | 1分ごとにメンションを確認し、持ち主から送られた CSV を取り込んで返信 |

## 0. Bot 用の Misskey アカウントの準備

1. Bot 用アカウントのプロフィール設定で **Bot フラグをオン**
2. 設定 > API > アクセストークンの発行 で、権限「**アカウントの情報を見る**」「**ノートを作成・削除する**」の2つだけを付けて発行

## 1. Bot 専用のユーザーを作る

```bash
sudo useradd --system --no-create-home --shell /usr/sbin/nologin dpbot
```

## 2. プログラムを置く

PC（PowerShell）で、DPbot フォルダの中から実行します。`.venv`・データベース・CSV・`.env` は送りません（`dpbot.tar.gz` は1つ上の misskey-bots フォルダにできます）。
（`ユーザー名@VPSのアドレス` は自分のものに置き換え）

```powershell
tar --exclude=.venv --exclude=database --exclude=logs --exclude=*.csv --exclude=__pycache__ --exclude=.pytest_cache --exclude=docs --exclude=.env --exclude=.claude -czf ../dpbot.tar.gz -C .. DPbot
scp ../dpbot.tar.gz ユーザー名@VPSのアドレス:/tmp/
```

VPS 側で展開します。

```bash
sudo mkdir -p /opt/dpbot
sudo tar -xzf /tmp/dpbot.tar.gz -C /opt/dpbot --strip-components=1
sudo mkdir -p /opt/dpbot/logs /opt/dpbot/database
sudo chown -R dpbot:dpbot /opt/dpbot
rm /tmp/dpbot.tar.gz
```

## 3. 仮想環境とライブラリ

```bash
cd /opt/dpbot
sudo -u dpbot python3 -m venv .venv
sudo -u dpbot .venv/bin/pip install --no-cache-dir -r requirements.txt
```

## 4. `.env` を置く（トークンを含むので取り扱いに注意）

PC の `.env` に `MISSKEY_HOST`・`MISSKEY_TOKEN`・`OWNER_USERNAME` を書いてから、VPS にコピーします。

```powershell
scp .env ユーザー名@VPSのアドレス:/tmp/dpbot.env
```

```bash
sudo mv /tmp/dpbot.env /opt/dpbot/.env
sudo chown dpbot:dpbot /opt/dpbot/.env
sudo chmod 600 /opt/dpbot/.env
```

## 5. 動作確認（投稿しない）

```bash
cd /opt/dpbot
sudo -u dpbot .venv/bin/python main.py check
sudo -u dpbot .venv/bin/python main.py update-table      # 難易度表を取得（初回は過去作の表も取るので2分ほどかかる）
sudo -u dpbot .venv/bin/python main.py reply --dry-run   # メンションの処理を試す（取り込み・返信はしない）
```

## 6. 最初の CSV を入れる

どちらかの方法で。

- **メンションで送る**（手順 7 のあと）：Bot に CSV を添付してメンション（公開範囲は「ダイレクト」がおすすめ）
- **PC のデータベースを送る**：PC の `database/dpbot.sqlite3` を `/opt/dpbot/database/` にコピーして `sudo chown dpbot:dpbot`

## 7. 返信（CSV の取り込み）を始める

`.env` の `ENABLE_REPLY=false` を `true` にしてから:

```bash
sudo cp /opt/dpbot/deploy/dpbot-reply.service /opt/dpbot/deploy/dpbot-reply.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now dpbot-reply.timer
systemctl list-timers dpbot-reply.timer
```

- 最初の1回は初期化だけです（過去のメンションを一斉に処理しないため）。**タイマーを有効にしてから1〜2分待ち、そのあとに送ったメンション**から取り込まれます。
- 返信には「取り込んだ曲数」「前回からランプが上がった譜面」「設定した難易度帯の未プレイ・未クリアの残り数」が書かれます。

## 8. 定期投稿を始める

まず投稿の文を確認します。

```bash
sudo -u dpbot .venv/bin/python main.py post --dry-run
```

問題なければ `.env` の `ENABLE_POSTING=false` を `true` にして:

```bash
sudo cp /opt/dpbot/deploy/dpbot-post.service /opt/dpbot/deploy/dpbot-post.timer /etc/systemd/system/
sudo systemctl daemon-reload
systemd-analyze calendar "*-*-* 19:00:00 Asia/Tokyo"   # 次の実行時刻が表示されれば OK
sudo systemctl enable --now dpbot-post.timer
systemctl list-timers dpbot-post.timer                  # NEXT に次の 19:00 が出ていれば OK
```

- 同じ日に2回は投稿しません（サーバーが止まっていて 19:00 を過ぎた日は、起動したときに1回だけ投稿します）。

## 9. 運用

| やりたいこと | コマンド |
|---|---|
| 次の実行時刻を見る | `systemctl list-timers 'dpbot-*'` |
| 実行結果のログ | `sudo journalctl -u dpbot-post.service -n 50` / `sudo journalctl -u dpbot-reply.service -n 50` |
| Bot のログ | `sudo tail -n 50 /opt/dpbot/logs/bot.log` |
| 今すぐ投稿（今日まだなら） | `sudo systemctl start dpbot-post.service` |
| 止める | `sudo systemctl disable --now dpbot-post.timer dpbot-reply.timer` |

### 難易度帯や対象を変える

`/opt/dpbot/.env` の `LEVEL_RANGE`（例 `9.3` → `9.6`）や `TARGET_CLEARS` を書き換えるだけです。次の実行から反映されます（再起動は不要）。

### プログラムを更新する

手順 2 と同じ方法で新しいファイルを送り、上書きで展開します（`.env`・`database`・`logs` は消えません）。
`deploy/` の設定ファイルが変わったときだけ、手順 7・8 の `cp` と `daemon-reload` をやり直してください。
