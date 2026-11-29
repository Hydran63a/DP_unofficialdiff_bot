"""KONAMI 公式の INFINITAS プレーデータ CSV（DP）を読み込むモジュール。

CSV の形（1行目が見出し、2行目から1曲1行）:
    バージョン,タイトル,アーティスト,
    BEGINNER スコア,BEGINNER 最終スコア更新時刻,BEGINNER ミスカウント,BEGINNER クリアタイプ,BEGINNER プレー回数,BEGINNER 最終プレー日時,
    NORMAL ...（同じ6列）, HYPER ..., ANOTHER ..., LEGGENDARIA ...,

注意点:
    - 文字コードは UTF-8（先頭に BOM という目印付き）→ "utf-8-sig" で読むと BOM が消える
    - ☆（難易度）の列は無い。譜面が存在するかどうかも分からない
      （LEGGENDARIA が無い曲も "NO PLAY" になっている）
      → 「譜面があるか・何☆か」は難易度表の側で判断する
    - 行の最後にカンマがあるので、名前の無い空の列が1つできる（無視してよい）
"""

from __future__ import annotations

import csv  # CSV を読む標準ライブラリ
import io
from dataclasses import dataclass

from modules.titles import normalize_title

DIFFICULTIES = ("BEGINNER", "NORMAL", "HYPER", "ANOTHER", "LEGGENDARIA")

# クリアタイプを「強さ」の順に並べたもの。左ほど弱い。
# index() で番号にすると、「CLEAR 以上か？」のような比較が数字でできる
CLEAR_TYPES = (
    "NO PLAY",
    "FAILED",
    "ASSIST CLEAR",
    "EASY CLEAR",
    "CLEAR",
    "HARD CLEAR",
    "EX HARD CLEAR",
    "FULLCOMBO CLEAR",
)

# 見出しに必ずあるはずの列。無ければ「違うファイルを渡された」と判断する
_REQUIRED = ("バージョン", "タイトル", "ANOTHER クリアタイプ")


class CsvFormatError(ValueError):
    """CSV の形が想定と違うときのエラー。"""


@dataclass(frozen=True)
class PlayRecord:
    """1曲の1譜面ぶんのプレー記録。"""

    title: str
    version: str
    difficulty: str  # "HYPER" など
    clear_type: str  # "EASY CLEAR" など
    score: int
    miss_count: int | None  # "---"（記録なし）のときは None
    play_count: int
    last_played: str | None  # 最終プレー日時。"2026-02-15 00:48" の形。記録なしは None
    score_updated: str | None = None  # 最終スコア更新時刻（形は同じ）

    @property
    def title_key(self) -> str:
        return normalize_title(self.title)

    @property
    def clear_rank(self) -> int:
        """クリアタイプの強さ（NO PLAY=0 〜 FULLCOMBO CLEAR=7）。"""
        return CLEAR_TYPES.index(self.clear_type)


def _to_int(text: str) -> int | None:
    """'123' → 123、'---' や '' → None。"""
    text = text.strip()
    return int(text) if text.isdigit() else None


def _to_datetime_text(text: str) -> str | None:
    """'2026-02-15 00:48' → そのまま、'---' や '' → None。"""
    text = text.strip()
    return None if text in ("", "---") else text


def decode_csv_bytes(data: bytes) -> str:
    """ファイルの中身（バイト列）を文字列にする。

    公式は UTF-8 だが、Excel で開いて保存し直すと Shift_JIS（cp932）になることがあるので、
    UTF-8 で読めなければ cp932 で読み直す。
    """
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp932")


def parse_csv(text: str) -> list[PlayRecord]:
    """CSV の文字列から、プレー記録の一覧を作る。

    将来、自作サイトに CSV をアップロードする仕組みを作るときも、
    受け取ったファイルをこの関数に渡せば同じように読み込めます。
    """
    # DictReader：各行を {見出し: 値} の辞書として読んでくれる
    reader = csv.DictReader(io.StringIO(text))
    header = reader.fieldnames or []
    missing = [name for name in _REQUIRED if name not in header]
    if missing:
        raise CsvFormatError(f"INFINITAS の DP の CSV ではないようです（見つからない列: {', '.join(missing)}）")

    records: list[PlayRecord] = []
    for row in reader:
        title = (row.get("タイトル") or "").strip()
        if not title:
            continue
        for diff in DIFFICULTIES:
            clear_type = (row.get(f"{diff} クリアタイプ") or "").strip()
            if not clear_type:
                continue  # その難易度の列が無い CSV でも動くように
            if clear_type not in CLEAR_TYPES:
                raise CsvFormatError(f"知らないクリアタイプです: {clear_type!r}（{title} {diff}）")
            records.append(
                PlayRecord(
                    title=title,
                    version=(row.get("バージョン") or "").strip(),
                    difficulty=diff,
                    clear_type=clear_type,
                    score=_to_int(row.get(f"{diff} スコア") or "") or 0,
                    miss_count=_to_int(row.get(f"{diff} ミスカウント") or ""),
                    play_count=_to_int(row.get(f"{diff} プレー回数") or "") or 0,
                    last_played=_to_datetime_text(row.get(f"{diff} 最終プレー日時") or ""),
                    score_updated=_to_datetime_text(row.get(f"{diff} 最終スコア更新時刻") or ""),
                )
            )
    if not records:
        raise CsvFormatError("CSV に曲が1つもありません")
    return records
