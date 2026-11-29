"""BEMANIWiki の「beatmania IIDX INFINITAS/全曲リスト」を読み込むモジュール。

取得元: https://bemaniwiki.com/?beatmania+IIDX+INFINITAS/全曲リスト

なぜ必要？
    公式 CSV に載るのは「今あなたが選曲できる曲」だけ（BIT で解禁していない曲や、
    買っていない楽曲パックの曲は載らない）。また CSV からは、譜面が INFINITAS に
    あるかどうか（LEGGENDARIA など）も分からない。
    この全曲リストには、INFINITAS に入っている全曲と、譜面ごとの☆（無い譜面は「-」）、
    入手方法（区分）が載っているので、これで補う。

表の1行（1曲）の形:
    区分 | SP: B N H A L | DP: N H A L | BPM | GENRE | TITLE | ARTIST
    例: 16/06 | - 5 7 8 - | 7 9 10 - | 138 | HOUSE | Blueberry Stream | dj TAKA

区分のセルの背景色で、入手方法が分かる:
    背景なし   … デフォルト曲（最初から遊べる）
    lightblue … BIT 解禁曲（ゲーム内のポイント BIT で解禁する）
    #FF9      … 楽曲パック配信曲（パックを買うと遊べる）

サイトに負担をかけないための決まり:
    - ページが大きい（約2.5MB）ので、保存（キャッシュ）して、決まった日数がたつまで取り直さない
"""

from __future__ import annotations

import html
import json
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import httpx

from modules.misskey import make_ssl_context
from modules.titles import normalize_title

LIST_URL = "https://bemaniwiki.com/?beatmania+IIDX+INFINITAS/%E5%85%A8%E6%9B%B2%E3%83%AA%E3%82%B9%E3%83%88"
USER_AGENT = "iidx-dp-recommend-bot (unofficial; personal use)"

# 区分のセルの背景色 → 入手方法
UNLOCK_BY_COLOR = {"": "default", "lightblue": "bit", "#ff9": "pack"}
DP_DIFFICULTIES = ("NORMAL", "HYPER", "ANOTHER", "LEGGENDARIA")


@dataclass(frozen=True)
class InfinitasSong:
    """INFINITAS の1曲。"""

    title: str
    unlock: str  # "default"（デフォルト） / "bit"（BIT 解禁） / "pack"（楽曲パック） / "other"
    category: str  # 区分の文字（"16/06"、"PK3"、"jb1" など）
    # DP の譜面ごとの公式☆。譜面が無ければ入れない（例 {"HYPER": 9, "ANOTHER": 10}）
    dp_levels: dict[str, int] = field(default_factory=dict)

    @property
    def title_key(self) -> str:
        return normalize_title(self.title)


# ---------------------------------------------------------------------------
# HTML を読み解く
# ---------------------------------------------------------------------------

_ROW = re.compile(r"<tr>(.*?)</tr>", re.S)
_CELL = re.compile(r"<td([^>]*)>(.*?)</td>", re.S)
_BG = re.compile(r"background-color:\s*([^;\"]+)")
_NOTE_LINK = re.compile(r'<a[^>]*class="note_super"[^>]*>.*?</a>', re.S)  # 脚注へのリンク（*1 など）
_TAG = re.compile(r"<[^>]+>")
_LEADING_NUMBER = re.compile(r"^\s*(\d+)")


def _text(cell_html: str) -> str:
    """セルの HTML から文字だけを取り出す（脚注のリンクとタグを消す）。"""
    text = _NOTE_LINK.sub("", cell_html)
    text = _TAG.sub("", text)
    return html.unescape(text).strip()


_BRACKET_NOTE = re.compile(r"\[[^\]]*\]")  # [CN] [BSS] [CN?] などの注記
# 譜面ごとに曲名が違う曲の書き方（例 "Evans[B][N][H] Evans -prototype-[A]Evans"）の [N] や [DPA] の部分
_PER_CHART_TITLE = re.compile(r"\[(?:SP|DP)?[BNHAL]\]")


def _level(cell_html: str) -> int | None:
    """'10'、'[CN]5'、'<span ...>11</span>' → 数字。'-' → None（譜面なし）。"""
    text = _BRACKET_NOTE.sub("", _text(cell_html))  # 先に [CN] などの注記を消す
    match = _LEADING_NUMBER.match(text)
    return int(match.group(1)) if match else None


def _base_title(title: str) -> str:
    """譜面ごとに曲名が違う曲は、最初の名前（基本の曲名）を使う。

    "Evans[B][N][H] Evans -prototype-[A]Evans" → "Evans"
    "CODE:1 [revision1.0.1]" のような、曲名の一部の [ ] はそのまま
    """
    match = _PER_CHART_TITLE.search(title)
    return title[: match.start()].strip() if match else title


def parse_song_list(page: str) -> list[InfinitasSong]:
    """全曲リストの HTML から曲の一覧を作る。"""
    songs: dict[str, InfinitasSong] = {}
    for row in _ROW.finditer(page):
        cells = _CELL.findall(row.group(1))
        # 曲の行は14列：区分・SP 5列・DP 4列・BPM・GENRE・TITLE・ARTIST
        if len(cells) != 14:
            continue
        attrs, category_html = cells[0]
        category = _text(category_html)
        title = _base_title(_text(cells[12][1]))
        if not title or category in ("区分", "Ver."):
            continue
        bg = _BG.search(attrs)
        unlock = UNLOCK_BY_COLOR.get(bg.group(1).strip().lower() if bg else "", "other")
        dp_levels = {}
        for diff, (_, cell) in zip(DP_DIFFICULTIES, cells[6:10]):
            level = _level(cell)
            if level is not None:
                dp_levels[diff] = level
        song = InfinitasSong(title=title, unlock=unlock, category=category, dp_levels=dp_levels)
        songs.setdefault(song.title_key, song)  # 同じ曲が2回あれば最初のもの
    return list(songs.values())


# ---------------------------------------------------------------------------
# 取得とキャッシュ
# ---------------------------------------------------------------------------


def fetch_song_list(*, timeout: float = 60.0) -> list[InfinitasSong]:
    with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=timeout, verify=make_ssl_context(),
                      follow_redirects=True) as client:
        response = client.get(LIST_URL)
        response.raise_for_status()
        return parse_song_list(response.text)


def load_song_list(cache_path: Path, *, max_age_hours: float = 24 * 7, force: bool = False,
                   timeout: float = 60.0) -> list[InfinitasSong]:
    """全曲リストを読み込む。キャッシュが新しければそれを使い、古ければ取り直す。"""
    if not force and cache_path.exists():
        if (time.time() - cache_path.stat().st_mtime) / 3600 < max_age_hours:
            return _read_cache(cache_path)
    try:
        songs = fetch_song_list(timeout=timeout)
    except httpx.HTTPError:
        # 取得に失敗しても、古いキャッシュがあればそれで動かす
        if cache_path.exists():
            return _read_cache(cache_path)
        raise
    if len(songs) < 500:
        # 極端に少ないときはページの形が変わった可能性が高い。古いキャッシュを使い続ける
        if cache_path.exists():
            return _read_cache(cache_path)
        raise ValueError(f"INFINITAS の全曲リストを正しく読み取れませんでした（{len(songs)}曲）")
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    data = {"source": LIST_URL, "fetched_at": int(time.time()), "songs": [asdict(s) for s in songs]}
    cache_path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return songs


def _read_cache(path: Path) -> list[InfinitasSong]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return [InfinitasSong(**item) for item in data["songs"]]
