"""連携サイト（ロリポップ）にアップロードされた CSV を、Bot のデータベースに取り込むモジュール。

    サイトの api/bot.cgi に「新しい CSV はある？」と聞く（合言葉 SITE_BOT_SECRET 付き）
      → ファイルの指紋（sha256）が前回と違えば、CSV をダウンロードして取り込む

VPS には外から入る口を作らず、Bot の方からサイトへ取りに行く（そのほうが安全なため）。
VPS のタイマーから数分ごとに `python main.py sync-site` で呼ぶ。
"""

from __future__ import annotations

import logging

import httpx

from modules.importer import lamp_changes, records_from_csv
from modules.misskey import make_ssl_context
from modules.store import Store

logger = logging.getLogger("dpbot")

LAST_SHA_KEY = "site_csv_sha256"  # 前回取り込んだ CSV の指紋（Store の state 表に保存する）
USER_AGENT = "iidx-dp-recommend-bot (site sync)"


class SiteSyncError(Exception):
    """サイトに問い合わせできなかったとき。"""


def sync_from_site(store: Store, site_url: str, secret: str, aliases_path, *, timeout: float = 20.0,
                   transport: httpx.BaseTransport | None = None) -> str:
    """サイトに新しい CSV があれば取り込む。結果を短い文で返す（ログ用）。

    transport はテストで「にせのサイト」を差し込むためのもの。
    """
    api = site_url.rstrip("/") + "/api/bot.cgi"
    # 合言葉は X-Bot-Secret ヘッダーで送る（ロリポップの Apache は Authorization ヘッダーを CGI に渡さないため）
    headers = {"X-Bot-Secret": secret, "User-Agent": USER_AGENT}
    try:
        with httpx.Client(timeout=timeout, verify=make_ssl_context(), headers=headers, transport=transport) as client:
            info = client.get(api)
            info.raise_for_status()
            meta = info.json()
            if not meta.get("available"):
                return "サイトに CSV はありません"
            if meta.get("sha256") == store.get_state(LAST_SHA_KEY):
                return "新しい CSV はありません"
            download = client.get(api, params={"download": "1"})
            download.raise_for_status()
            raw = download.content
    except httpx.HTTPStatusError as exc:
        # サイトがエラーの番号を返したとき：番号と、サイトからの説明（あれば）を出す
        status = exc.response.status_code
        try:
            detail = exc.response.json().get("error", "")
        except ValueError:
            detail = ""
        hints = {
            401: "合言葉（SITE_BOT_SECRET と config.json の bot_secret）が違います",
            403: "ファイルのパーミッションか .htaccess を確認してください",
            404: "SITE_URL か、api/bot.cgi の置き場所が違います",
            500: "サイトの CGI でエラーが起きています（パーミッション・改行・config.json を確認）",
        }
        hint = detail or hints.get(status, "")
        raise SiteSyncError(f"サイトに問い合わせできませんでした（HTTP {status}" + (f"：{hint}" if hint else "") + "）") from exc
    except httpx.HTTPError as exc:
        raise SiteSyncError(f"サイトに問い合わせできませんでした（{type(exc).__name__}）") from exc

    records = records_from_csv(raw, aliases_path)  # CSV の形が違えば CsvFormatError
    before = store.load_clears()
    changes = lamp_changes(before, records) if before else []
    songs = store.import_records(records, raw, source="web")
    store.set_state(LAST_SHA_KEY, meta["sha256"])
    return f"サイトの CSV を取り込みました（{songs}曲・ランプが上がった譜面 {len(changes)}）"
