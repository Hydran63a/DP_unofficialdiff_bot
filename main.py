"""IIDX DP おすすめ Bot のエントリーポイント（最初に実行するファイル）。

使い方（PowerShell で .venv を有効にしてから）:
    python main.py check                       # 設定と準備状況の確認
    python main.py update-table [--force]      # 難易度表を取り直す（通常は24時間キャッシュ）
    python main.py import-csv ファイル.csv     # 公式 CSV を取り込んでクリア状態を更新
    python main.py unmatched                   # CSV にあるのに難易度表で見つからない曲の一覧
    python main.py recommend                   # おすすめを表示（ENABLE_POSTING=true なら投稿）
    python main.py recommend --range 12.0-12.2 # 難易度帯を指定
    python main.py recommend --dry-run         # 投稿せず表示だけ
    python main.py export-site                 # 連携サイト用の site/data/table.js を書き出す（PC で実行）
    python main.py check-readings              # 曲名の読み仮名（並び替え用）を確かめる
    python main.py post [--dry-run]            # 定期投稿（1日1回まで。VPS のタイマーから 19:00 に呼ぶ）
    python main.py reply [--dry-run]           # メンションの CSV を取り込んで返信（タイマーから1分ごとに呼ぶ）
    python main.py sync-site                   # 連携サイトにアップロードされた CSV を取り込む（5分ごと）
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from zoneinfo import ZoneInfo

from config import Settings, load_settings
from modules.catalog import Catalog, build_catalog
from modules.difficulty_table import Chart, load_charts
from modules.infinitas_list import load_song_list
from modules.importer import INFINITAS_ONLY_VERSION, load_aliases, records_from_csv
from modules.infinitas_csv import CsvFormatError
from modules.post_text import build_post
from modules.recommend import find_candidates, parse_level_range, pick
from modules.store import Store

logger = logging.getLogger("dpbot")


def setup_logging(settings: Settings) -> None:
    """ログを画面と logs/bot.log に出す。"""
    settings.log_dir.mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    file_handler = RotatingFileHandler(settings.log_dir / "bot.log", maxBytes=1_000_000, backupCount=3,
                                       encoding="utf-8")
    file_handler.setFormatter(fmt)
    logger.handlers = [file_handler]
    logger.setLevel(logging.INFO)


def table_charts(settings: Settings, *, force: bool = False) -> list[Chart]:
    """難易度表（全曲表＋過去作の表で補った削除曲）を読み込む。"""
    return load_charts(settings.table_cache_path, past_cache_path=settings.past_table_cache_path,
                       max_age_hours=settings.table_cache_hours,
                       past_max_age_hours=settings.past_table_cache_days * 24,
                       force=force, timeout=settings.http_timeout, progress=show_progress)


def load_catalog(settings: Settings, *, force: bool = False) -> Catalog:
    """難易度表と INFINITAS の全曲リスト（BEMANIWiki）を合わせて、INFINITAS にある譜面の一覧を作る。"""
    songs = load_song_list(settings.infinitas_list_path, max_age_hours=settings.infinitas_list_days * 24,
                           force=force, timeout=max(settings.http_timeout, 60))
    return build_catalog(table_charts(settings, force=force), songs, load_aliases(settings.aliases_path))


def find_targets(settings: Settings, catalog: Catalog, clears: dict, level_range=None):
    """おすすめの候補（設定の難易度帯・クリアタイプ・譜面の種類に合う、INFINITAS にある譜面）。"""
    targets = [c for c in catalog.charts if c.difficulty in settings.target_difficulties]
    # CSV に無い曲でも、INFINITAS にある曲なら未プレイとして候補にする
    return find_candidates(targets, clears, level_range or settings.level_range, settings.target_clears,
                           infinitas_titles=set(catalog.unlock))


def show_progress(message: str) -> None:
    """時間のかかる処理の進み具合を画面とログに出す。

    画面（標準出力）は投稿文などの結果に使うので、進み具合は標準エラー出力（stderr）に出す。
    flush=True で、すぐに表示する（ためこまない）。
    """
    print(message, file=sys.stderr, flush=True)
    logger.info(message.strip())


# ---------------------------------------------------------------------------
# 各コマンド
# ---------------------------------------------------------------------------


def cmd_check(settings: Settings) -> int:
    print("=== DP おすすめ Bot 設定チェック ===")
    print(f"Python        : {sys.version.split()[0]}")
    print(f"Misskey       : {'設定済み（' + settings.misskey_host + '）' if settings.has_misskey else '未設定'}")
    print(f"投稿          : {'有効' if settings.enable_posting else '無効（表示だけ）'}")
    print(f"難易度帯      : {settings.level_range.label()}")
    print(f"曲数          : {settings.recommend_count}")
    print(f"対象クリア    : {', '.join(sorted(settings.target_clears))}")
    print(f"対象譜面      : {', '.join(sorted(settings.target_difficulties))}")
    print(f"公開範囲      : {settings.post_visibility}{'・連合なし' if settings.post_local_only else ''}")
    print(f"CSVを送れる人 : {'@' + settings.owner_username if settings.owner_username else '未設定（OWNER_USERNAME）'}")
    print(f"返信          : {'有効' if settings.enable_reply else '無効（表示だけ）'}")
    print(f"難易度表      : {'キャッシュあり' if settings.table_cache_path.exists() else '未取得（update-table）'}")
    with Store(settings.db_path) as store:
        last = store.last_import()
    if last:
        print(f"CSV取り込み   : {datetime.fromtimestamp(last[0]):%Y-%m-%d %H:%M}（{last[1]}曲）")
    else:
        print("CSV取り込み   : まだ（import-csv）")
    return 0


def cmd_update_table(settings: Settings, force: bool) -> int:
    catalog = load_catalog(settings, force=force)
    print(f"難易度表：{len(table_charts(settings))}譜面（うち INFINITAS にある譜面 {len(catalog.charts)}）")
    logger.info("table loaded: %d charts in INFINITAS", len(catalog.charts))
    return 0


def cmd_import_csv(settings: Settings, path: Path) -> int:
    raw = path.read_bytes()  # ファイルをバイト列のまま読む（文字コードの判定は decode_csv_bytes で）
    try:
        # INFINITAS 限定曲を除き、曲名を読み替えた記録にする（modules/importer.py）
        records = records_from_csv(raw, settings.aliases_path)
    except CsvFormatError as exc:
        print(f"取り込めませんでした：{exc}")
        return 1
    with Store(settings.db_path) as store:
        songs = store.import_records(records, raw)
    print(f"取り込みました：{songs}曲")
    logger.info("csv imported: %d songs", songs)
    return 0


def _load_all(settings: Settings) -> tuple[list[Chart], dict[tuple[str, str], str]]:
    charts = table_charts(settings)
    with Store(settings.db_path) as store:
        clears = store.load_clears()
    return charts, clears


def cmd_unmatched(settings: Settings) -> int:
    charts, clears = _load_all(settings)
    table_titles = {c.title_key for c in charts}
    with Store(settings.db_path) as store:
        rows = store.conn.execute(
            "SELECT DISTINCT title_key, title, version FROM clears WHERE user_key='owner' ORDER BY title")
        # INFINITAS 限定曲は難易度表に無くて当然なので、一覧には出さない
        missing = [title for key, title, version in rows
                   if key not in table_titles and version != INFINITAS_ONLY_VERSION]
    print(f"難易度表に見つからない曲：{len(missing)}曲（おすすめの対象外になります）")
    for title in missing:
        print(f"  {title}")
    print("曲名の書き方が違うだけの曲は data/title_aliases.json に追加すると一致させられます")
    return 0


def make_recommendation(settings: Settings, store: Store, range_text: str | None = None, *,
                        heading: str = "🎧 今日のDPおすすめ"):
    """おすすめを選んで (投稿文, 選んだ譜面) を返す。CSV が未取り込みなら None。

    range_text は難易度帯（"10.2" や "9.6-10.2"）。None なら .env の LEVEL_RANGE。
    """
    clears = store.load_clears()
    if not clears:
        return None
    level_range = parse_level_range(range_text) if range_text else settings.level_range
    candidates = find_targets(settings, load_catalog(settings), clears, level_range)
    picks = pick(candidates, settings.recommend_count, avoid=store.recent_recommendations(settings.no_repeat_days))
    text = build_post(picks, level_range, total=len(candidates), hashtags=settings.post_hashtags, heading=heading)
    return text, picks


def recommend_reply(settings: Settings, store: Store, range_text: str) -> str:
    """メンションの「おすすめ」への返信の文。range_text が空ならいつもの難易度帯。"""
    try:
        made = make_recommendation(settings, store, range_text or None, heading="🎧 DPおすすめ")
    except ValueError:
        return "難易度は「おすすめ 10.2」「おすすめ 9.6-10.2」「おすすめ 10」のように書いてください"
    if made is None:
        return "先に CSV を取り込んでください（CSV を添付してメンションするか、サイトからアップロード）"
    return made[0]  # 返信のおすすめは、定期投稿の「最近おすすめした譜面」には記録しない


def post_note(settings: Settings, text: str, *, sleep=time.sleep, visibility: str | None = None,
              local_only: bool | None = None):
    """Misskey に投稿する。一時的な失敗（サーバーの混雑など）なら1分待って1回だけやり直す。

    visibility・local_only を渡さなければ、.env の POST_VISIBILITY・POST_LOCAL_ONLY を使う。
    """
    from modules.misskey import AuthenticationError, MisskeyClient, MisskeyError, PermissionDeniedError

    visibility = visibility or settings.post_visibility
    local_only = settings.post_local_only if local_only is None else local_only
    with MisskeyClient(settings.misskey_host, settings.misskey_token, timeout=settings.http_timeout) as client:
        try:
            return client.create_note(text, visibility=visibility, local_only=local_only)
        except (AuthenticationError, PermissionDeniedError):
            raise  # トークンの問題。やり直しても同じ
        except MisskeyError as exc:
            if exc.status is not None and exc.status < 500 and exc.status != 429:
                raise  # 送った内容の問題。やり直しても同じ
            logger.warning("投稿に失敗したので60秒後にやり直します: %s", exc)
            sleep(60)
            return client.create_note(text, visibility=visibility, local_only=local_only)


def cmd_recommend(settings: Settings, range_text: str | None, dry_run: bool) -> int:
    """おすすめを表示する（ENABLE_POSTING=true で --dry-run でなければ投稿もする）。手で試す用。"""
    from modules.misskey import MisskeyError

    with Store(settings.db_path) as store:
        made = make_recommendation(settings, store, range_text)
        if made is None:
            print("先に import-csv で CSV を取り込んでください")
            return 1
        text, picks = made
        print(text)
        if dry_run or not settings.enable_posting:
            print("\n（表示のみ。投稿はしていません）")
            return 0
        if not settings.has_misskey:
            print("\nMISSKEY_HOST と MISSKEY_TOKEN を .env に設定してください")
            return 1
        try:
            note = post_note(settings, text)
        except MisskeyError as exc:
            print(f"\n投稿に失敗しました：{exc}")
            logger.error("post failed: %s", exc)
            return 1
        store.save_recommendations([c.chart.chart_id for c in picks])
    print(f"\n投稿しました（note id: {note.get('id')}）")
    logger.info("posted note %s", note.get("id"))
    return 0


LAST_POST_DATE_KEY = "last_post_date"


def cmd_post(settings: Settings, dry_run: bool) -> int:
    """定期投稿。VPS のタイマーから毎日 19:00 に呼ばれる。同じ日に2回は投稿しない。"""
    from modules.misskey import MisskeyError

    today = datetime.now(ZoneInfo(settings.timezone)).date().isoformat()  # 例 "2026-11-29"
    will_post = settings.enable_posting and not dry_run
    with Store(settings.db_path) as store:
        if will_post and store.get_state(LAST_POST_DATE_KEY) == today:
            logger.info("今日（%s）はすでに投稿済みのため、投稿しません", today)
            return 0
        made = make_recommendation(settings, store)
        if made is None:
            logger.error("CSV が取り込まれていないため、投稿できません")
            print("先に CSV を取り込んでください（import-csv かメンション）")
            return 1
        text, picks = made
        if not will_post:
            print(text)
            print(f"\n（投稿していません：{'--dry-run' if dry_run else 'ENABLE_POSTING=false'}）")
            return 0
        if not settings.has_misskey:
            logger.error("MISSKEY_HOST と MISSKEY_TOKEN を .env に設定してください")
            return 1
        try:
            note = post_note(settings, text)
        except MisskeyError as exc:
            logger.error("定期投稿に失敗しました: %s", exc)
            return 1
        store.save_recommendations([c.chart.chart_id for c in picks])
        store.set_state(LAST_POST_DATE_KEY, today)
    logger.info("定期投稿しました: https://%s/notes/%s", settings.misskey_host, note.get("id"))
    return 0


def cmd_sync_site(settings: Settings) -> int:
    """連携サイトにアップロードされた CSV を取り込む。VPS のタイマーから数分ごとに呼ばれる。"""
    from modules.infinitas_csv import CsvFormatError
    from modules.site_sync import SiteSyncError, sync_from_site

    if not (settings.site_url and settings.site_bot_secret):
        print("SITE_URL と SITE_BOT_SECRET を .env に設定してください")
        return 1
    try:
        with Store(settings.db_path) as store:
            result = sync_from_site(store, settings.site_url, settings.site_bot_secret, settings.aliases_path,
                                    timeout=settings.http_timeout)
            clears = store.load_clears()
    except (SiteSyncError, CsvFormatError) as exc:
        logger.error("サイトからの取り込みに失敗しました: %s", exc)
        print(exc)
        return 1
    print(result.message)
    if not result.imported:
        return 0  # 新しい CSV が無いときは、ログにも投稿にも残さない（数分ごとに動くため）
    logger.info(result.message)
    announce_site_import(settings, result, clears)
    return 0


def announce_site_import(settings: Settings, result, clears) -> None:
    """サイトの CSV を取り込んだことを、ローカルタイムラインに投稿する（公開・連合なし）。

    文の形はメンションで CSV を送ったときの返信と同じ（ランプが上がった譜面・残りの譜面数）。
    投稿に失敗しても、取り込み自体は済んでいるので、エラーとして止めない。
    """
    from modules.misskey import MisskeyError
    from modules.reply_bot import build_import_reply

    remaining = len(find_targets(settings, load_catalog(settings), clears))
    text = build_import_reply(result.songs, result.changes, remaining, settings.level_range.label(),
                              first=result.first, title="サイトからCSVを取り込みました")
    if not settings.enable_posting or not settings.has_misskey:
        print(text)
        print("（投稿していません：ENABLE_POSTING=false か、MISSKEY_HOST・MISSKEY_TOKEN が未設定）")
        return
    try:
        # visibility="public" と local_only=True で「ローカルタイムラインだけ（連合なし）」
        note = post_note(settings, text, visibility="public", local_only=True)
        logger.info("取り込みのお知らせを投稿しました: %s", note.get("id"))
    except MisskeyError as exc:
        logger.error("取り込みのお知らせを投稿できませんでした: %s", exc)


def cmd_reply(settings: Settings, dry_run: bool) -> int:
    """メンションで送られた CSV を取り込んで返信する。VPS のタイマーから1分ごとに呼ばれる。"""
    from modules.misskey import AuthenticationError, MisskeyClient, MisskeyError, PermissionDeniedError
    from modules.reply_bot import ImportContext, run_replies

    dry_run = dry_run or not settings.enable_reply
    if not settings.has_misskey:
        logger.error("MISSKEY_HOST と MISSKEY_TOKEN を .env に設定してください")
        print("MISSKEY_HOST と MISSKEY_TOKEN を .env に設定してください")
        return 1
    if not settings.owner_username:
        print("OWNER_USERNAME（CSV を送れるあなたのユーザー名）を .env に設定してください")
        return 1

    ctx = ImportContext(
        aliases_path=settings.aliases_path,
        max_csv_bytes=settings.max_csv_bytes,
        timeout=settings.http_timeout,
        count_remaining=lambda clears: len(find_targets(settings, load_catalog(settings), clears)),
        level_label=settings.level_range.label(),
        recommend=lambda store, range_text: recommend_reply(settings, store, range_text),
    )
    now = datetime.now(ZoneInfo(settings.timezone))
    try:
        with MisskeyClient(settings.misskey_host, settings.misskey_token, timeout=settings.http_timeout) as client, \
                Store(settings.db_path) as store:
            result = run_replies(client, store, ctx, settings.owner_username, now, dry_run=dry_run)
    except (AuthenticationError, PermissionDeniedError) as exc:
        logger.error("トークンの問題で中止しました: %s", exc)
        return 1
    except MisskeyError as exc:
        logger.error("メンションの取得に失敗しました: %s", exc)
        return 1

    if dry_run:
        for preview in result.previews:
            print(preview + "\n")
        reason = "--dry-run" if settings.enable_reply else "ENABLE_REPLY=false"
        print(f"（返信・取り込みはしていません：{reason}。対象 {len(result.previews)} 件）")
    elif result.initialized:
        print("初期化しました。これから送るメンションを処理します")
    elif result.imported or result.skipped:
        logger.info("取り込み %d 件・処理しなかった %d 件", result.imported, len(result.skipped))
    return 0


def cmd_check_readings(settings: Settings) -> int:
    """曲名の読み仮名が正しそうか、BEMANIWiki の全曲リストの並びと比べて確かめる。"""
    from modules.infinitas_list import load_song_list
    from modules.readings import find_order_mismatches, load_readings

    songs = load_song_list(settings.infinitas_list_path, max_age_hours=settings.infinitas_list_days * 24)
    mismatches = find_order_mismatches([s.title for s in songs], load_readings(settings.readings_path))
    print(f"全曲リストの並びと食い違う所：{len(mismatches)}か所")
    for before, after in mismatches:
        print(f"  {before}  →  {after}")
    print("読み仮名が間違っている曲は data/title_readings.json に追加してください")
    print("（IIDX の並べ方の癖で、読みが正しくても食い違うことがあります）")
    return 0


def cmd_export_site(settings: Settings, out: Path, clear_rate_dir: Path | None = None) -> int:
    """連携サイト用の難易度表データ（JSON）を書き出す。

    サイト（site/）は PHP を使わない静的なページなので、難易度表のデータを
    このファイルから読み込みます。書き出したら FTP でロリポップにアップロードします。
    """
    charts = table_charts(settings)
    catalog = load_catalog(settings)
    # INFINITAS にある譜面を {(曲名, 譜面): 譜面} で引けるようにする（☆は INFINITAS の値）
    in_infinitas = {(c.title_key, c.difficulty): c for c in catalog.charts}
    # 曲名の並び替え用のキー（読み仮名入り）。サイトでは表示せず、並べるときだけ使う
    from modules.readings import load_readings, sort_key
    readings = load_readings(settings.readings_path)
    # クリアレート（あれば）。{(比較用曲名, 譜面): クリア率%}
    rates = None
    if clear_rate_dir:
        from modules.clear_rates import load_clear_rates
        rates = load_clear_rates(clear_rate_dir, load_aliases(settings.aliases_path))
    # 全曲を読みの順に並べ、その順番（0, 1, 2, …）を y として持たせる。
    # 読み仮名そのものを入れるよりファイルが小さく、サイトでは数の小さい順に並べるだけでよい
    title_order = {title: number for number, title in
                   enumerate(sorted({c.title for c in charts}, key=lambda t: sort_key(t, readings)))}

    def entry(c: Chart) -> dict:
        # ファイルを小さくするため、キーは1文字にしている
        #   t=曲名 d=譜面(H/A/L) o=公式☆ u=非公式難易度 v=バージョン i=譜面ID
        #   n=1 なら INFINITAS にある譜面、k=入手方法（default / bit / pack / other）
        #   y=曲名の順番（英字 → 数字 → かな・漢字の読みの順に並べたときの番号）
        inf = in_infinitas.get((c.title_key, c.difficulty))
        item = {"t": c.title, "d": c.difficulty[0], "o": inf.official_level if inf else c.official_level,
                "u": c.unofficial_level, "v": c.version, "i": c.chart_id, "y": title_order[c.title]}
        #   r=クリアレート（%）。データが無い譜面には付けない
        rate = rates.rates.get((c.title_key, c.difficulty)) if rates else None
        if rate is not None:
            item["r"] = rate
        if inf:
            item["n"] = 1
            item["k"] = catalog.unlock.get(c.title_key, "other")
        return item

    data = {
        "source": "https://zasa.sakura.ne.jp/dp/",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "charts": [entry(c) for c in charts],
        # 曲名の読み替え表（{比較用のCSV曲名: 難易度表の曲名}）。サイト側の突き合わせでも使う
        "aliases": load_aliases(settings.aliases_path),
        # このバージョンの曲は「難易度表に見つからない曲」の一覧に出さない（INFINITAS 限定曲のため）
        "exclude_versions": [INFINITAS_ONLY_VERSION],
        # クリアレートの調査日（サイトで「○月○日時点」と表示する）
        "clear_rate_date": rates.survey_date if rates else None,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    # JSON ではなく「JavaScript のファイル」として書き出す。
    # <script src="data/table.js"> で読み込めるので、index.html をダブルクリックで開いても
    # （file:// のときブラウザは fetch での読み込みを止めてしまう）表示できる。
    # separators で余分な空白を省き、ファイルを小さくする
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    out.write_text("window.DP_TABLE = " + body + ";\n", encoding="utf-8")
    print(f"書き出しました：{out}（{len(charts)}譜面・{out.stat().st_size // 1024}KB）")
    if rates is None:
        print("  ※ クリアレートは入れていません（--clear-rates か .env の CLEAR_RATE_DIR でフォルダを指定）")
    _bump_table_version(out)
    return 0


def _bump_table_version(table_path: Path) -> None:
    """index.html の <script src="data/table.js?v=…"> の版番号を、書き出した日時に書き換える。

    ブラウザ（特に Safari）は、同じ名前のファイルを覚えていて（キャッシュ）、
    新しい table.js を上げても古いものを使い続けることがある。
    ?v= の後ろが変わると「別のファイル」とみなされ、必ず新しいものを読み込む。
    """
    import re

    index = table_path.parent.parent / "index.html"  # site/data/table.js → site/index.html
    if not index.exists():
        return
    version = datetime.now().strftime("%Y%m%d%H%M")
    html = index.read_text(encoding="utf-8")
    new_html = re.sub(r'src="data/table\.js(\?v=\d+)?"', f'src="data/table.js?v={version}"', html)
    if new_html != html:
        index.write_text(new_html, encoding="utf-8")
        print(f"  index.html の table.js の版番号を v={version} にしました（index.html も一緒にアップロードしてください）")


# ---------------------------------------------------------------------------
# コマンドライン引数の読み取り
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    # argparse：「python main.py recommend --range 12.0」のような引数を読み取る標準ライブラリ
    parser = argparse.ArgumentParser(description="IIDX DP おすすめ Bot")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="設定の確認")
    p = sub.add_parser("update-table", help="難易度表を取り直す")
    p.add_argument("--force", action="store_true", help="キャッシュを無視して取り直す")
    p = sub.add_parser("import-csv", help="公式 CSV を取り込む")
    p.add_argument("path", type=Path)
    sub.add_parser("unmatched", help="難易度表に無い曲の一覧")
    p = sub.add_parser("recommend", help="おすすめを出す")
    p.add_argument("--range", help="非公式難易度の範囲（例 11.6 / 12.0-12.2 / 12）")
    p.add_argument("--dry-run", action="store_true", help="投稿せず表示だけ")
    sub.add_parser("check-readings", help="曲名の読み仮名を BEMANIWiki の並びと比べて確かめる")
    p = sub.add_parser("export-site", help="連携サイト用の難易度表データを書き出す")
    p.add_argument("--out", type=Path, default=Path(__file__).resolve().parent / "site" / "data" / "table.js")
    p.add_argument("--clear-rates", type=Path, default=None,
                   help="クリアレートの CSV（level01.csv〜）のフォルダ。省略時は .env の CLEAR_RATE_DIR")
    p = sub.add_parser("post", help="定期投稿（1日1回まで）")
    p.add_argument("--dry-run", action="store_true", help="投稿せず表示だけ")
    p = sub.add_parser("reply", help="メンションの CSV を取り込んで返信する")
    p.add_argument("--dry-run", action="store_true", help="取り込み・返信をせず、返信の文を表示だけ")
    sub.add_parser("sync-site", help="連携サイトにアップロードされた CSV を取り込む")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = load_settings()
    setup_logging(settings)
    if args.command == "check":
        return cmd_check(settings)
    if args.command == "update-table":
        return cmd_update_table(settings, args.force)
    if args.command == "import-csv":
        return cmd_import_csv(settings, args.path)
    if args.command == "unmatched":
        return cmd_unmatched(settings)
    if args.command == "post":
        return cmd_post(settings, args.dry_run)
    if args.command == "reply":
        return cmd_reply(settings, args.dry_run)
    if args.command == "sync-site":
        return cmd_sync_site(settings)
    if args.command == "check-readings":
        return cmd_check_readings(settings)
    if args.command == "export-site":
        return cmd_export_site(settings, args.out, args.clear_rates or settings.clear_rate_dir)
    return cmd_recommend(settings, args.range, args.dry_run)


# このファイルを直接実行したときだけ main() を動かす（import されたときは動かない）
if __name__ == "__main__":
    sys.exit(main())
