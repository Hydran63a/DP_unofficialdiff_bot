"""クリア状態とおすすめ履歴を SQLite（ファイル1つで動くデータベース）に保存するモジュール。

テーブル（表）の構成:
    clears          … 「誰の」「どの曲の」「どの難易度が」「どのクリアタイプか」
    imports         … CSV を取り込んだ記録（いつ・何曲・ファイルの指紋）
    recommendations … おすすめした履歴（同じ曲ばかり出さないため）

user_key（ユーザーの識別子）について:
    今は Bot の持ち主1人だけなので "owner" を使います。
    将来、自作サイトに CSV を送って更新する仕組みを作るときは、
    Misskey のユーザーID などを user_key にすれば、複数人のデータを分けて保存できます。
"""

from __future__ import annotations

import hashlib
import sqlite3
import time
from pathlib import Path

from modules.infinitas_csv import PlayRecord

DEFAULT_USER = "owner"

# SQL 文。CREATE TABLE IF NOT EXISTS は「無ければ作る」
_SCHEMA = """
CREATE TABLE IF NOT EXISTS clears (
    user_key    TEXT NOT NULL,
    title_key   TEXT NOT NULL,   -- 比較用の曲名（titles.normalize_title）
    title       TEXT NOT NULL,   -- 表示用の曲名
    difficulty  TEXT NOT NULL,
    clear_type  TEXT NOT NULL,
    score       INTEGER NOT NULL,
    miss_count  INTEGER,
    play_count  INTEGER NOT NULL,
    last_played TEXT,                -- 最終プレー日時
    updated_at  INTEGER NOT NULL,    -- この行を取り込んだ日時（UNIX 時刻）
    score_updated TEXT,              -- 最終スコア更新時刻
    version     TEXT,                -- CSV の「バージョン」列
    PRIMARY KEY (user_key, title_key, difficulty)   -- この3つの組み合わせで1行
);
CREATE TABLE IF NOT EXISTS imports (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_key    TEXT NOT NULL,
    imported_at INTEGER NOT NULL,
    source      TEXT NOT NULL,   -- "cli" / 将来は "web" など
    sha256      TEXT NOT NULL,   -- ファイルの指紋（同じファイルかどうかの確認用）
    songs       INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS recommendations (
    user_key        TEXT NOT NULL,
    chart_id        TEXT NOT NULL,
    recommended_at  INTEGER NOT NULL
);
-- Bot の状態（「最後に読んだメンションのID」「最後に定期投稿した日」など）を キー=値 で持つ
CREATE TABLE IF NOT EXISTS state (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
-- 処理したメンション（同じメンションを2回処理しないため）
CREATE TABLE IF NOT EXISTS handled_mentions (
    note_id     TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL,
    handled_at  INTEGER NOT NULL,
    result      TEXT NOT NULL      -- "imported" / "error" / "skipped" など
);
"""


class Store:
    """データベースの読み書きをまとめたクラス。

    使い方:
        with Store(Path("database/dpbot.sqlite3")) as store:
            store.import_records(records, data)
    """

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.executescript(_SCHEMA)
        self._add_missing_columns()

    def _add_missing_columns(self) -> None:
        """前の版で作ったデータベースに、あとから増やした列を足す。

        CREATE TABLE IF NOT EXISTS は「表が無いときだけ」作るので、
        すでにある表に新しい列は増えない。そこで足りない列を ALTER TABLE で追加する。
        """
        # PRAGMA table_info は表の列の一覧を返す（2番目の値が列名）
        columns = {row[1] for row in self.conn.execute("PRAGMA table_info(clears)")}
        if "score_updated" not in columns:
            self.conn.execute("ALTER TABLE clears ADD COLUMN score_updated TEXT")
        if "version" not in columns:
            self.conn.execute("ALTER TABLE clears ADD COLUMN version TEXT")

    # __enter__ / __exit__ があると with 文で使える（抜けるときに自動で close）
    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc: object) -> None:
        self.conn.close()

    # ------------------------------------------------------------------
    # CSV の取り込み
    # ------------------------------------------------------------------

    def import_records(self, records: list[PlayRecord], raw: bytes, *,
                       user_key: str = DEFAULT_USER, source: str = "cli") -> int:
        """CSV のプレー記録で、そのユーザーのクリア状態を丸ごと置き換える。戻り値は曲数。

        「置き換え」にしているのは、CSV が「その時点の全曲の状態」だからです。
        """
        now = int(time.time())
        # with self.conn: … ブロック内の変更をまとめて確定（途中で失敗したら全部取り消し）
        with self.conn:
            self.conn.execute("DELETE FROM clears WHERE user_key = ?", (user_key,))
            # ? の部分に値が入る（「プレースホルダ」）。文字列を直接つなげないのは、
            # 曲名に ' などが入っていても壊れないようにするため（SQL インジェクション対策）
            self.conn.executemany(
                # 列の名前を書いておくと、列の並び順が変わっても正しい列に入る
                "INSERT OR REPLACE INTO clears (user_key, title_key, title, difficulty, clear_type, score,"
                " miss_count, play_count, last_played, updated_at, score_updated, version)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (user_key, r.title_key, r.title, r.difficulty, r.clear_type, r.score,
                     r.miss_count, r.play_count, r.last_played, now, r.score_updated, r.version)
                    for r in records
                ],
            )
            songs = len({r.title_key for r in records})  # {...} は set（重複なしの集まり）
            self.conn.execute(
                "INSERT INTO imports (user_key, imported_at, source, sha256, songs) VALUES (?, ?, ?, ?, ?)",
                (user_key, now, source, hashlib.sha256(raw).hexdigest(), songs),
            )
        return songs

    def load_clears(self, user_key: str = DEFAULT_USER) -> dict[tuple[str, str], str]:
        """{(比較用曲名, 難易度): クリアタイプ} の辞書を返す。"""
        rows = self.conn.execute(
            "SELECT title_key, difficulty, clear_type FROM clears WHERE user_key = ?", (user_key,)
        )
        return {(title_key, diff): clear for title_key, diff, clear in rows}

    def last_import(self, user_key: str = DEFAULT_USER) -> tuple[int, int] | None:
        """最後に取り込んだ (日時, 曲数)。まだ無ければ None。"""
        row = self.conn.execute(
            "SELECT imported_at, songs FROM imports WHERE user_key = ? ORDER BY id DESC LIMIT 1", (user_key,)
        ).fetchone()
        return (row[0], row[1]) if row else None

    # ------------------------------------------------------------------
    # おすすめ履歴
    # ------------------------------------------------------------------

    def recent_recommendations(self, days: int, user_key: str = DEFAULT_USER) -> set[str]:
        """直近 days 日におすすめした譜面IDの集まり。"""
        since = int(time.time()) - days * 86400  # 1日 = 86400秒
        rows = self.conn.execute(
            "SELECT chart_id FROM recommendations WHERE user_key = ? AND recommended_at >= ?", (user_key, since)
        )
        return {chart_id for (chart_id,) in rows}

    def save_recommendations(self, chart_ids: list[str], user_key: str = DEFAULT_USER) -> None:
        now = int(time.time())
        with self.conn:
            self.conn.executemany(
                "INSERT INTO recommendations VALUES (?, ?, ?)", [(user_key, cid, now) for cid in chart_ids]
            )

    # ------------------------------------------------------------------
    # Bot の状態
    # ------------------------------------------------------------------

    def get_state(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_state(self, key: str, value: str) -> None:
        with self.conn:
            # INSERT ... ON CONFLICT ... DO UPDATE：無ければ追加、あれば上書き
            self.conn.execute("INSERT INTO state (key, value) VALUES (?, ?)"
                              " ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))

    def is_handled(self, note_id: str) -> bool:
        return self.conn.execute("SELECT 1 FROM handled_mentions WHERE note_id = ?", (note_id,)).fetchone() is not None

    def mark_handled(self, note_id: str, user_id: str, result: str) -> None:
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO handled_mentions VALUES (?, ?, ?, ?)",
                              (note_id, user_id, int(time.time()), result))
