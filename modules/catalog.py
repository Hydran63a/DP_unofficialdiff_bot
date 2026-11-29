"""難易度表と INFINITAS の全曲リスト（BEMANIWiki）を合わせて、「INFINITAS にある譜面」の一覧を作るモジュール。

    難易度表（SNJ@KMZS）          … 譜面ごとの非公式難易度
    INFINITAS 全曲リスト（BEMANIWiki）… INFINITAS にある曲・譜面、INFINITAS での公式☆、入手方法
                ↓ 曲名でつなぐ（読み替え表 data/title_aliases.json も使う）
    Catalog … INFINITAS にある譜面だけ（☆は INFINITAS の値）と、曲ごとの入手方法
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass

from modules.difficulty_table import Chart
from modules.infinitas_list import InfinitasSong
from modules.titles import normalize_title


@dataclass(frozen=True)
class Catalog:
    charts: list[Chart]  # INFINITAS にある譜面（official_level は INFINITAS での☆）
    unlock: dict[str, str]  # 比較用曲名 → 入手方法（"default" / "bit" / "pack" / "other"）


def build_catalog(charts: list[Chart], songs: list[InfinitasSong], aliases: dict[str, str]) -> Catalog:
    """難易度表の譜面のうち、INFINITAS にあるものだけを残す。

    aliases は { 比較用の曲名: 難易度表の曲名 }（CSV と同じ読み替え表を使う）。
    """
    by_key: dict[str, InfinitasSong] = {}
    for song in songs:
        key = song.title_key
        if key in aliases:
            key = normalize_title(aliases[key])  # 難易度表の書き方にそろえる
        by_key[key] = song

    in_infinitas = []
    for chart in charts:
        song = by_key.get(chart.title_key)
        # 全曲リストに曲が無い、またはその譜面が「-」（INFINITAS に無い）なら外す
        if song is None or chart.difficulty not in song.dp_levels:
            continue
        # ☆は INFINITAS の値にする（AC 削除曲で不明だった☆も、ここで分かる）
        in_infinitas.append(dataclasses.replace(chart, official_level=song.dp_levels[chart.difficulty]))
    return Catalog(charts=in_infinitas, unlock={key: song.unlock for key, song in by_key.items()})
