"""おすすめ曲を選ぶモジュール。

選び方:
    1. 難易度表の譜面のうち、非公式難易度が指定の範囲（例 11.0〜11.4）に入るもの
    2. そのうち、INFINITAS の CSV に曲がある（＝ INFINITAS で選曲できる）もの
    3. そのうち、クリアタイプが「対象」（初期設定は CLEAR 未満＝未プレイ・未クリア）のもの
    4. 最近おすすめした譜面はなるべく避けて、ランダムに4曲
"""

from __future__ import annotations

import random
from dataclasses import dataclass

from modules.difficulty_table import Chart
from modules.infinitas_csv import CLEAR_TYPES


@dataclass(frozen=True)
class LevelRange:
    """非公式難易度の範囲（両端を含む）。"""

    low: float
    high: float

    def __contains__(self, level: float) -> bool:
        # __contains__ を書くと「level in 範囲」という書き方ができるようになる
        return self.low <= level <= self.high

    def label(self) -> str:
        return f"{self.low:.1f}" if self.low == self.high else f"{self.low:.1f}〜{self.high:.1f}"


def parse_level_range(text: str) -> LevelRange:
    """'11.6' → 11.6だけ、'11.0-11.4' や '11.0〜11.4' → その範囲、'12' → 12.0〜12.7（☆12全部）。"""
    cleaned = text.strip().replace("〜", "-").replace("～", "-").replace("~", "-")
    low_text, sep, high_text = cleaned.partition("-")  # "-" の前と後ろに分ける
    try:
        low = float(low_text)
        high = float(high_text) if sep else low
    except ValueError as exc:
        raise ValueError(f"難易度の範囲は 11.6 や 11.0-11.4 の形で書いてください: {text!r}") from exc
    # 整数だけ書かれたら「その☆全部」とみなす（12 → 12.0〜12.9）
    if not sep and "." not in low_text:
        high = low + 0.9
    if low > high:
        low, high = high, low  # 逆に書かれていたら入れ替える
    return LevelRange(round(low, 1), round(high, 1))


def parse_clear_types(text: str) -> frozenset[str]:
    """'NO PLAY,FAILED' → {"NO PLAY", "FAILED"}。'<CLEAR' → CLEAR より弱いもの全部。"""
    text = text.strip().upper()
    if text.startswith("<"):
        border = text[1:].strip()
        if border not in CLEAR_TYPES:
            raise ValueError(f"知らないクリアタイプです: {border!r}")
        return frozenset(CLEAR_TYPES[: CLEAR_TYPES.index(border)])
    types = frozenset(t.strip() for t in text.split(",") if t.strip())
    unknown = types - set(CLEAR_TYPES)
    if unknown or not types:
        raise ValueError(f"知らないクリアタイプです: {', '.join(sorted(unknown)) or '（空）'}")
    return types


@dataclass(frozen=True)
class Candidate:
    chart: Chart
    clear_type: str


def find_candidates(charts: list[Chart], clears: dict[tuple[str, str], str],
                    level_range: LevelRange, target_clears: frozenset[str], *,
                    infinitas_titles: set[str] | None = None) -> list[Candidate]:
    """条件に合う譜面をすべて返す。

    CSV（clears）に無い曲の扱い:
        infinitas_titles を渡さないとき … 対象外
        infinitas_titles を渡したとき   … その中にある曲（INFINITAS にある曲）なら、未プレイとして対象にする
            （公式 CSV には、BIT で解禁していない曲などが載らないことがあるため）
    """
    result = []
    for chart in charts:
        if chart.unofficial_level not in level_range:
            continue
        clear = clears.get((chart.title_key, chart.difficulty))
        if clear is not None:
            if clear in target_clears:
                result.append(Candidate(chart, clear))
            continue
        # ここから下は CSV に無い曲
        if infinitas_titles is not None and chart.title_key in infinitas_titles and "NO PLAY" in target_clears:
            result.append(Candidate(chart, "NO PLAY"))
    return result


def pick(candidates: list[Candidate], count: int, *, avoid: set[str] = frozenset(),
         rng: random.Random | None = None) -> list[Candidate]:
    """候補から count 曲をランダムに選ぶ。

    avoid（最近おすすめした譜面ID）に入っていないものを優先し、
    足りなければ avoid のものからも選ぶ。
    rng はテストで結果を固定するために外から渡せるようにしている。
    """
    rng = rng or random.Random()
    fresh = [c for c in candidates if c.chart.chart_id not in avoid]
    used = [c for c in candidates if c.chart.chart_id in avoid]
    chosen = rng.sample(fresh, min(count, len(fresh)))
    if len(chosen) < count:
        chosen += rng.sample(used, min(count - len(chosen), len(used)))
    # 難易度の低い順に並べて返す（sorted の key に「並べる基準」を渡す）
    return sorted(chosen, key=lambda c: (c.chart.unofficial_level, c.chart.title))
