"""曲名の「ゆれ」をそろえるモジュール。

なぜ必要？
    難易度表サイトと KONAMI の CSV では、同じ曲でも書き方が少し違うことがあります。
    例：全角「Ａ」と半角「A」、「～」と「〜」、空白の有無、HTML の &apos; など。
    そのまま == で比べると「別の曲」と判定されてしまうので、
    比べる前に両方を同じルールで変換（正規化）してから比べます。
"""

from __future__ import annotations

import html  # HTML の &amp; や &apos; を普通の文字に戻す標準ライブラリ
import re  # 正規表現（文字のパターンで検索・置換する道具）
import unicodedata  # 全角→半角などの変換に使う標準ライブラリ

# 「見た目は似ているが文字コードが違う」記号を、1つの文字にまとめる表
# 辞書（dict）は { 変換前: 変換後 } の形で書きます
_SAME_CHARS = {
    "〜": "~", "～": "~", "∼": "~",
    "‐": "-", "－": "-", "−": "-", "–": "-", "—": "-", "―": "-",
    "’": "'", "‘": "'", "`": "'",
    "“": '"', "”": '"',
    "・": "･",
}

# 空白文字（半角スペース・全角スペース・タブなど）のパターン。\s は「空白っぽい文字全部」
_SPACES = re.compile(r"\s+")


def normalize_title(title: str) -> str:
    """曲名を比較用の形に変換して返す。

    例: normalize_title("Ｖ　（ｆｏｒ　ＩＩＤＸ）") → "V(forIIDX)"
    """
    text = html.unescape(title)  # "&apos;" → "'"
    # NFKC：全角英数字→半角、半角カナ→全角 などをまとめて行う Unicode の正規化
    text = unicodedata.normalize("NFKC", text)
    # 1文字ずつ見て、表にある文字なら置き換える（なければそのまま）
    text = "".join(_SAME_CHARS.get(ch, ch) for ch in text)
    text = _SPACES.sub("", text)  # 空白をすべて消す
    # 大文字・小文字は区別する（"SHOOTING STAR" と "Shooting Star" は別の曲のため）
    return text
