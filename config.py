"""設定を .env ファイル（または環境変数）から読み込むモジュール。

.env は「キー=値」を1行ずつ書いたテキストファイルです。
トークンなどの秘密の値をプログラムの中に直接書かないために使います。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

from modules.recommend import LevelRange, parse_clear_types, parse_level_range

# このファイルがあるフォルダ（＝プロジェクトのフォルダ）。どこから実行しても同じ場所を指す
BASE_DIR = Path(__file__).resolve().parent

POST_VISIBILITIES = ("public", "home", "followers")


def _get(name: str, default: str) -> str:
    """環境変数を読む。無い・空なら default。"""
    value = os.getenv(name)
    return value.strip() if value and value.strip() else default


def _get_bool(name: str, default: bool) -> bool:
    return _get(name, str(default)).lower() in {"1", "true", "yes", "on"}


def _get_int(name: str, default: int) -> int:
    text = _get(name, str(default))
    if not text.isdigit():
        raise ValueError(f"{name} は0以上の整数で書いてください: {text!r}")
    return int(text)


def _path(name: str, default: str) -> Path:
    path = Path(_get(name, default))
    return path if path.is_absolute() else BASE_DIR / path


def _parse_difficulties(text: str) -> frozenset[str]:
    """'HYPER,ANOTHER' → {"HYPER", "ANOTHER"}。"""
    allowed = {"HYPER", "ANOTHER", "LEGGENDARIA"}
    values = frozenset(t.strip().upper() for t in text.split(",") if t.strip())
    if not values or values - allowed:
        raise ValueError(f"TARGET_DIFFICULTIES は HYPER / ANOTHER / LEGGENDARIA をカンマ区切りで: {text!r}")
    return values


@dataclass(frozen=True)
class Settings:
    misskey_host: str
    # repr=False：print(settings) してもトークンが表示されないようにする
    misskey_token: str = field(repr=False)
    enable_posting: bool
    post_visibility: str
    post_local_only: bool
    post_hashtags: tuple[str, ...]
    level_range: LevelRange  # おすすめする非公式難易度の範囲
    recommend_count: int  # 何曲おすすめするか
    target_clears: frozenset[str]  # おすすめ対象にするクリアタイプ
    target_difficulties: frozenset[str]  # おすすめ対象にする譜面（HYPER / ANOTHER / LEGGENDARIA）
    no_repeat_days: int  # 同じ譜面をおすすめしない日数
    table_cache_hours: float  # 難易度表を取り直す間隔（時間）
    http_timeout: float
    db_path: Path
    table_cache_path: Path
    past_table_cache_path: Path  # 過去作の表（削除曲の難易度）の保存先
    past_table_cache_days: float  # 過去作の表を取り直す間隔（日）
    aliases_path: Path
    readings_path: Path  # 曲名の読み仮名の上書き表（並び替え用）
    clear_rate_dir: Path | None  # クリアレートの CSV のフォルダ（サイト用データを作るときだけ使う）
    site_url: str  # 連携サイトの URL（例 https://example.com/dp/）。サイトから CSV を取りに行くとき使う
    site_bot_secret: str = field(repr=False)  # サイトの bot_secret と同じ合言葉（表示しない）
    log_dir: Path
    timezone: str  # 「今日」を決めるタイムゾーン（定期投稿の二重投稿防止に使う）
    enable_reply: bool  # メンションへの返信（CSV 取り込み）を実際に行うか
    owner_username: str  # CSV を送れる人（このサーバーのユーザー名。@ は付けない）
    max_csv_bytes: int  # 受け取る CSV の大きさの上限
    infinitas_list_path: Path  # INFINITAS 全曲リスト（BEMANIWiki）の保存先
    infinitas_list_days: float  # 全曲リストを取り直す間隔（日）

    @property
    def has_misskey(self) -> bool:
        return bool(self.misskey_host) and self.misskey_host != "misskey.example.com" \
            and bool(self.misskey_token) and self.misskey_token != "your-token-here"


def load_settings(env_file: Path | None = None) -> Settings:
    load_dotenv(env_file or BASE_DIR / ".env", override=False)

    visibility = _get("POST_VISIBILITY", "public").lower()
    if visibility not in POST_VISIBILITIES:
        raise ValueError(f"POST_VISIBILITY は {' / '.join(POST_VISIBILITIES)} のどれかにしてください")

    host = _get("MISSKEY_HOST", "").lower()
    if "/" in host:
        raise ValueError("MISSKEY_HOST はドメインだけを書いてください（https:// や / は不要）")

    return Settings(
        misskey_host=host,
        misskey_token=_get("MISSKEY_TOKEN", ""),
        enable_posting=_get_bool("ENABLE_POSTING", False),
        post_visibility=visibility,
        post_local_only=_get_bool("POST_LOCAL_ONLY", True),
        post_hashtags=tuple(_get("POST_HASHTAGS", "").replace(",", " ").split()),
        level_range=parse_level_range(_get("LEVEL_RANGE", "8.5-10.2")),
        recommend_count=_get_int("RECOMMEND_COUNT", 4),
        target_clears=parse_clear_types(_get("TARGET_CLEARS", "NO PLAY,FAILED")),
        target_difficulties=_parse_difficulties(_get("TARGET_DIFFICULTIES", "HYPER,ANOTHER,LEGGENDARIA")),
        no_repeat_days=_get_int("NO_REPEAT_DAYS", 7),
        table_cache_hours=float(_get("TABLE_CACHE_HOURS", "24")),
        http_timeout=float(_get("HTTP_TIMEOUT", "20")),
        db_path=_path("DB_PATH", "database/dpbot.sqlite3"),
        table_cache_path=_path("TABLE_CACHE_PATH", "data/table_cache.json"),
        past_table_cache_path=_path("PAST_TABLE_CACHE_PATH", "data/table_cache_past.json"),
        past_table_cache_days=float(_get("PAST_TABLE_CACHE_DAYS", "30")),
        aliases_path=_path("TITLE_ALIASES_PATH", "data/title_aliases.json"),
        readings_path=_path("TITLE_READINGS_PATH", "data/title_readings.json"),
        clear_rate_dir=_path("CLEAR_RATE_DIR", "") if _get("CLEAR_RATE_DIR", "") else None,
        site_url=_get("SITE_URL", ""),
        site_bot_secret=_get("SITE_BOT_SECRET", ""),
        log_dir=BASE_DIR / "logs",
        timezone=_get("TIMEZONE", "Asia/Tokyo"),
        enable_reply=_get_bool("ENABLE_REPLY", False),
        owner_username=_get("OWNER_USERNAME", "").lstrip("@"),
        max_csv_bytes=_get_int("MAX_CSV_KB", 2048) * 1024,
        infinitas_list_path=_path("INFINITAS_LIST_PATH", "data/infinitas_songs.json"),
        infinitas_list_days=float(_get("INFINITAS_LIST_DAYS", "7")),
    )
