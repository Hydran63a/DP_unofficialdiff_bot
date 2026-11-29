"""曲名の「並び替え用のキー」を作るモジュール。

並び順（IIDX の選曲画面に近い順）:
    1. アルファベットで始まる曲（大文字・小文字は区別しない）  A → Z
    2. 数字で始まる曲                                       0 → 9
    3. かな・漢字の曲（読み仮名の あいうえお順）

漢字の読み仮名は pykakasi（漢字をひらがなに変換するライブラリ）で作る。
曲名は固有名詞が多く、読み間違えることがあるので、
data/title_readings.json に { "曲名": "よみがな" } を書くと、そちらを優先する。

キーは文字列なので、サイト（JavaScript）では「文字列として小さい順」に並べるだけでよい。
読み仮名はキーの中にだけ入り、サイトには表示しない。
"""

from __future__ import annotations

import json
import unicodedata
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)  # 変換の準備は重いので1回だけ行い、結果を使い回す
def _kakasi():
    import pykakasi  # PC で table.js を作るときだけ使う（VPS の Bot には不要）

    return pykakasi.kakasi()


def to_hiragana(text: str) -> str:
    """'灼熱Beach' → 'しゃくねつbeach'。カタカナもひらがなにする。"""
    return "".join(item["hira"] for item in _kakasi().convert(text))


def _first_meaningful_char(text: str) -> str:
    """先頭の記号（# 《 [ - など）を飛ばして、最初の文字・数字を返す。"""
    for ch in text:
        if ch.isalnum():
            return ch
    return ""


def _is_japanese(ch: str) -> bool:
    """ひらがな・カタカナ・漢字か。"""
    return ("぀" <= ch <= "ヿ") or ("一" <= ch <= "鿿") or ("㐀" <= ch <= "䶿")


# 小さい文字 → 大きい文字（辞書の並びでは「っ」は「つ」と同じに扱う）
_SMALL_TO_LARGE = str.maketrans("ぁぃぅぇぉっゃゅょゎゕゖ", "あいうえおつやゆよわかけ")
# 長音「ー」を前の文字の母音に置き換えるための表（"おー" → "おお"）
_VOWEL_ROWS = {
    "あ": "あかさたなはまやらわがざだばぱ", "い": "いきしちにひみりぎじぢびぴ",
    "う": "うくすつぬふむゆるぐずづぶぷゔ", "え": "えけせてねへめれげぜでべぺ", "お": "おこそとのほもよろをごぞどぼぽ",
}
_VOWEL_OF = {ch: vowel for vowel, chars in _VOWEL_ROWS.items() for ch in chars}


def collation_key(reading: str) -> str:
    """ひらがなの読み → 辞書の並び（あいうえお順）で比べるための文字列。

    日本語の辞書の並びに合わせて:
        - 濁点・半濁点を無視する（"ぱ" と "は" を同じに。完全に同じなら、あとで元の読みで比べる）
        - 小さい文字を大きい文字と同じにする（"っ" → "つ"）
        - 長音「ー」は前の文字の母音にする（"おーまい" → "おおまい"）
        - かな以外（空白・記号・英字）は無視する
    """
    # NFD で「ぱ」を「は」＋「゜」に分け、濁点・半濁点（U+3099・U+309A）を取り除く
    text = "".join(ch for ch in unicodedata.normalize("NFD", reading) if ch not in "゙゚")
    text = text.translate(_SMALL_TO_LARGE)
    result = []
    for ch in text:
        if ch == "ー":
            if result:
                result.append(_VOWEL_OF.get(result[-1], ""))
        elif "ぁ" <= ch <= "ゖ":  # ひらがなだけ残す
            result.append(ch)
    return "".join(result)


def sort_key(title: str, overrides: dict[str, str]) -> str:
    """曲名 → 並び替え用のキー。

    "0..." アルファベット / "1..." 数字 / "2..." かな・漢字（読み仮名の順） / "3..." それ以外（ΕΛΠΙΣ・∀ など）
    """
    text = unicodedata.normalize("NFKC", title).strip()
    first = _first_meaningful_char(text)
    if first.isascii() and first.isalpha():
        return "0" + text.lower()
    if first.isdigit():
        return "1" + text.lower()
    if title in overrides or (first and _is_japanese(first)):
        reading = overrides.get(title) or to_hiragana(text)
        # 「辞書の並び」で比べ、それが同じなら元の読み（濁点あり）で比べる。
        # 区切りの空白は、どのひらがなよりも小さい文字なので、「あ」が「あい」より先になる
        return "2" + collation_key(reading) + " " + reading.lower()
    return "3" + text.lower()


def load_readings(path: Path) -> dict[str, str]:
    """読み仮名の上書き表（data/title_readings.json）を読む。"""
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {k: v for k, v in data.items() if not k.startswith("_")}


def find_order_mismatches(titles_in_wiki_order: list[str], overrides: dict[str, str]) -> list[tuple[str, str]]:
    """BEMANIWiki の全曲リストの並び（バージョンごとに曲名順）と、自分のキーの並びが食い違う所を探す。

    全曲リストはバージョンごとのかたまりになっていて、かたまりの中は「英字 → 数字 → かな」の曲名順。
    かな・漢字の曲が続く所で、前の曲より自分のキーが小さくなっていたら、
    どちらかの読み仮名が間違っている可能性が高い。戻り値は (前の曲, 後の曲) の組の一覧。
    """
    mismatches = []
    previous = None
    for title in titles_in_wiki_order:
        key = sort_key(title, overrides)
        if previous is not None:
            prev_title, prev_key = previous
            # かな・漢字どうしで、順番が逆になっているか
            if key.startswith("2") and prev_key.startswith("2") and key < prev_key:
                mismatches.append((prev_title, title))
        previous = (title, key)
    return mismatches
