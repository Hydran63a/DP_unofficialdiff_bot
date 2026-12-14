"""メンションで送られた CSV を取り込んで、結果を返信するモジュール。

1回の実行で「前回の続きから新しいメンションを取得 → CSV を取り込む → 返信 → 記録」を行って終わる。
VPS の systemd タイマーから1分ごとに呼ぶ想定です（saizeriya-bot と同じ作り）。

使い方（Misskey 側）:
    Bot に、e-amusement からダウンロードした DP の CSV を添付してメンションする
    （公開範囲は「ダイレクト」がおすすめ。返信も同じ範囲で返す）
    「おすすめ」とメンションすると、その場でおすすめを返す
      例「@bot おすすめ」（いつもの難易度帯）「@bot おすすめ 10.2」「@bot おすすめ 9.6-10.2」「@bot おすすめ 10」

安全のための決まり:
    - CSV を取り込むのは持ち主（.env の OWNER_USERNAME）だけ。ほかの人のメンションには反応しない
    - Bot・自分自身・ほかのサーバーのユーザーは対象外
    - 同じメンションは1回だけ処理する（処理したノートIDを記録）
    - 1時間より古いメンションは処理しない
    - 初めての実行では過去のメンションを処理せず、その時刻を記録するだけ
    - CSV の大きさに上限を付ける（.env の MAX_CSV_KB）
"""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable

import httpx

from modules.importer import lamp_changes, records_from_csv
from modules.infinitas_csv import CsvFormatError
from modules.misskey import AuthenticationError, MisskeyClient, MisskeyError, PermissionDeniedError, make_ssl_context
from modules.store import Store

logger = logging.getLogger("dpbot")

LAST_MENTION_KEY = "last_mention_id"
INITIALIZED_AT_KEY = "reply_initialized_at_ms"
MAX_MENTION_AGE = timedelta(hours=1)
MAX_CHANGES_SHOWN = 5  # 返信に並べる「ランプが上がった譜面」の最大数

SHORT_DIFF = {"HYPER": "H", "ANOTHER": "A", "LEGGENDARIA": "L"}
SHORT_LAMP = {
    "NO PLAY": "NO PLAY", "FAILED": "FAILED", "ASSIST CLEAR": "ASSIST", "EASY CLEAR": "EASY",
    "CLEAR": "CLEAR", "HARD CLEAR": "HARD", "EX HARD CLEAR": "EX HARD", "FULLCOMBO CLEAR": "FC",
}

HELP_TEXT = ("使い方：\n"
             "・DP の CSV を添付してメンション → 未プレイ・未クリアの状況を更新\n"
             "・「おすすめ」とメンション → その場でおすすめ（例「おすすめ 10.2」「おすすめ 9.6-10.2」）")

# 「おすすめ」の書き方のゆれ
RECOMMEND_WORD = re.compile(r"おすすめ|オススメ|お勧め|お薦め")
# 難易度帯：10.2 / 9.6-10.2 / 9.6〜10.2 / 10（全角の数字は、先に半角にしてから探す）
RANGE_PATTERN = re.compile(r"\d{1,2}(?:\.\d)?(?:\s*[-~〜～]\s*\d{1,2}(?:\.\d)?)?")


def recommend_request(text: str | None) -> str | None:
    """メンションの文が「おすすめ」の依頼なら、難易度帯の文字（指定が無ければ ""）を返す。依頼でなければ None。

    "@dpbot おすすめ 9.6-10.2" → "9.6-10.2"、"@dpbot おすすめ" → ""、"こんにちは" → None
    """
    body = unicodedata.normalize("NFKC", text or "")  # 全角の数字「１０．２」も半角に
    body = re.sub(r"@\S+", " ", body)  # 「@名前」を消す（名前の中の数字を、難易度と間違えないように）
    if not RECOMMEND_WORD.search(body):
        return None
    match = RANGE_PATTERN.search(body)
    return match.group(0) if match else ""


class CsvDownloadError(Exception):
    """添付ファイルを受け取れなかったとき。"""


@dataclass
class RunResult:
    imported: int = 0
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (ノートID, 理由)
    previews: list[str] = field(default_factory=list)  # お試し運転で表示した返信
    initialized: bool = False


def parse_created_at(note: dict[str, Any]) -> datetime:
    # Misskey の createdAt は "2026-11-22T01:02:03.456Z" の形（末尾の Z は UTC の意味）
    return datetime.fromisoformat(note["createdAt"].replace("Z", "+00:00"))


def reply_visibility(note: dict[str, Any]) -> tuple[str, list[str] | None]:
    """返信の公開範囲。ダイレクトにはダイレクトで、フォロワー限定には同じ範囲で、それ以外はホームで返す。"""
    visibility = note.get("visibility")
    if visibility == "specified":
        return "specified", [note["userId"]]
    if visibility == "followers":
        return "followers", None
    return "home", None


def skip_reason(note: dict[str, Any], me_id: str, owner_username: str, store: Store, now: datetime) -> str | None:
    """処理しない理由（処理してよければ None）。"""
    user = note.get("user") or {}
    if note.get("userId") == me_id:
        return "自分のノート"
    if user.get("isBot"):
        return "Botアカウント"
    if user.get("host"):
        return "ほかのサーバーのユーザー"
    if not owner_username or user.get("username") != owner_username:
        return "持ち主以外"
    if store.is_handled(note["id"]):
        return "処理済み"
    if now - parse_created_at(note) > MAX_MENTION_AGE:
        return "1時間より古いメンション"
    return None


def find_csv_file(note: dict[str, Any]) -> dict[str, Any] | None:
    """ノートの添付ファイルから、最初の CSV を探す。"""
    for file in note.get("files") or []:
        if (file.get("name") or "").lower().endswith(".csv"):
            return file
    return None


def download_file(url: str, max_bytes: int, *, timeout: float) -> bytes:
    """添付ファイルをダウンロードする。max_bytes を超えたら途中でやめる。"""
    try:
        with httpx.Client(timeout=timeout, verify=make_ssl_context(), follow_redirects=True) as client, \
                client.stream("GET", url) as response:
            response.raise_for_status()
            data = bytearray()
            # 少しずつ受け取り、大きすぎたらすぐやめる（巨大なファイルでメモリを使い切らないため）
            for chunk in response.iter_bytes():
                data.extend(chunk)
                if len(data) > max_bytes:
                    raise CsvDownloadError(f"ファイルが大きすぎます（上限 {max_bytes // 1024}KB）")
            return bytes(data)
    except httpx.HTTPError as exc:
        raise CsvDownloadError(f"ファイルを受け取れませんでした（{type(exc).__name__}）") from exc


@dataclass(frozen=True)
class ImportContext:
    """CSV を取り込んで返信の文を作るのに必要なもの。"""

    aliases_path: Any
    max_csv_bytes: int
    timeout: float
    # クリア状態を渡すと「おすすめの対象として残っている譜面の数」を返す関数（main.py で作る）
    count_remaining: Callable[[dict], int]
    level_label: str  # 返信に書く難易度帯（例 "8.5〜10.2"）
    download: Callable[..., bytes] = download_file  # テストで差し替えられるように
    # (Store, 難易度帯の文字) を渡すと、おすすめの返信の文を返す関数（main.py で作る）
    recommend: Callable[[Store, str], str] | None = None


def respond_to_note(note: dict[str, Any], store: Store, ctx: ImportContext, *, save: bool) -> tuple[str, str]:
    """メンション1件への返信の文と結果を決める。CSV 付きなら取り込み、「おすすめ」ならおすすめ、それ以外は使い方。"""
    if find_csv_file(note) is not None:
        return import_from_note(note, store, ctx, save=save)
    range_text = recommend_request(note.get("text"))
    if range_text is not None and ctx.recommend is not None:
        return ctx.recommend(store, range_text), "recommended"
    return HELP_TEXT, "help"


def import_from_note(note: dict[str, Any], store: Store, ctx: ImportContext, *, save: bool) -> tuple[str, str]:
    """メンションの CSV を取り込み、(返信の文, 結果) を返す。save=False なら保存しない（お試し運転）。"""
    file = find_csv_file(note)
    if file is None:
        return HELP_TEXT, "no_csv"
    if (file.get("size") or 0) > ctx.max_csv_bytes:
        return f"ファイルが大きすぎます（上限 {ctx.max_csv_bytes // 1024}KB）", "error"
    try:
        raw = ctx.download(file["url"], ctx.max_csv_bytes, timeout=ctx.timeout)
        records = records_from_csv(raw, ctx.aliases_path)
    except (CsvDownloadError, CsvFormatError) as exc:
        return f"取り込めませんでした：{exc}", "error"

    before = store.load_clears()
    changes = lamp_changes(before, records) if before else []
    if save:
        songs = store.import_records(records, raw, source="mention")
        clears = store.load_clears()
    else:
        songs = len({r.title_key for r in records})
        clears = {(r.title_key, r.difficulty): r.clear_type for r in records}

    remaining = ctx.count_remaining(clears)
    return build_import_reply(songs, changes, remaining, ctx.level_label, first=not before), "imported"


def build_import_reply(songs: int, changes: list, remaining: int, level_label: str, *, first: bool,
                       title: str = "CSVを取り込みました") -> str:
    lines = [f"{title}（{songs}曲）"]
    if not first:
        if changes:
            lines.append(f"ランプが上がった譜面：{len(changes)}")
            for c in changes[:MAX_CHANGES_SHOWN]:
                before = SHORT_LAMP.get(c.before, "NO PLAY") if c.before else "NO PLAY"
                lines.append(f"・{c.title} [{SHORT_DIFF[c.difficulty]}] {before} → {SHORT_LAMP[c.after]}")
            if len(changes) > MAX_CHANGES_SHOWN:
                lines.append(f"ほか {len(changes) - MAX_CHANGES_SHOWN}譜面")
        else:
            lines.append("前回からランプが上がった譜面はありませんでした")
    lines.append(f"非公式 {level_label} の未プレイ・未クリア：残り {remaining}譜面")
    return "\n".join(lines)


def run_replies(client: MisskeyClient, store: Store, ctx: ImportContext, owner_username: str,
                now: datetime, *, dry_run: bool) -> RunResult:
    result = RunResult()
    me_id = client.get_me()["id"]
    last_id = store.get_state(LAST_MENTION_KEY)
    initialized_at = store.get_state(INITIALIZED_AT_KEY)

    if dry_run and last_id is None and initialized_at is None:
        # お試し運転で、まだ一度も本番で動かしていない：最新の数件で返信の文を見せるだけ
        mentions = list(reversed(client.get_mentions(limit=5)))
    elif last_id is None and initialized_at is None:
        # 初めての本番実行：過去のメンションは処理せず、今の時刻を記録して終わる
        store.set_state(INITIALIZED_AT_KEY, str(int(now.timestamp() * 1000)))
        logger.info("返信機能を初期化しました（これより前のメンションは処理しません）")
        result.initialized = True
        return result
    elif last_id:
        mentions = client.get_mentions(since_id=last_id)  # 古い順で返る
    else:
        mentions = client.get_mentions(since_date_ms=int(initialized_at))

    for note in mentions:
        reason = skip_reason(note, me_id, owner_username, store, now)
        if reason:
            if dry_run:
                result.previews.append(f"■ @{(note.get('user') or {}).get('username')}（処理しない：{reason}）")
                continue
            result.skipped.append((note["id"], reason))
            if reason != "処理済み":
                store.mark_handled(note["id"], note["userId"], "skipped")
            store.set_state(LAST_MENTION_KEY, note["id"])
            continue

        text, outcome = respond_to_note(note, store, ctx, save=not dry_run)
        visibility, visible_user_ids = reply_visibility(note)
        if dry_run:
            result.previews.append(f"■ @{note['user']['username']} → 返信（{visibility}）\n{text}")
            continue

        try:
            client.create_note(text, visibility=visibility, local_only=True,
                               reply_id=note["id"], visible_user_ids=visible_user_ids)
        except (AuthenticationError, PermissionDeniedError):
            raise  # トークンの問題。続けても同じなので、実行全体を止める
        except MisskeyError as exc:
            # 取り込みはもう済んでいるので、返信できなくても「処理済み」にして先へ進む
            logger.warning("返信に失敗しました（%s）: %s", note["id"], exc)

        store.mark_handled(note["id"], note["userId"], outcome)
        store.set_state(LAST_MENTION_KEY, note["id"])
        if outcome == "imported":
            result.imported += 1
        logger.info("メンションを処理しました: %s（%s）", note["id"], outcome)
    return result
