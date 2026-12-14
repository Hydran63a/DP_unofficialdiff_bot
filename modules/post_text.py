"""Misskey に投稿する文章を作るモジュール。"""

from __future__ import annotations

from modules.recommend import Candidate, LevelRange

# 難易度の略号（IIDX でよく使う書き方）
SHORT_DIFF = {"HYPER": "H", "ANOTHER": "A", "LEGGENDARIA": "L"}

# クリアタイプを短く日本語で
CLEAR_LABEL = {
    "NO PLAY": "未プレイ",
    "FAILED": "未クリア",
    "ASSIST CLEAR": "アシスト",
    "EASY CLEAR": "イージー",
}


def build_post(picks: list[Candidate], level_range: LevelRange, *, total: int,
               hashtags: tuple[str, ...] = (), heading: str = "🎧 今日のDPおすすめ") -> str:
    """おすすめの投稿文を作る。total は条件に合う候補の総数。heading は1行目の見出し。"""
    lines = [f"{heading}（非公式 {level_range.label()}）", ""]
    if not picks:
        lines.append("この難易度帯の未クリア曲はありませんでした🎉")
    for c in picks:
        chart = c.chart
        status = CLEAR_LABEL.get(c.clear_type, c.clear_type)
        # f"..." は f文字列。{ } の中に変数や式を書くと、その値が埋め込まれる
        # 公式の☆が不明（0）な AC 削除曲は、非公式難易度だけを書く
        star = f"☆{chart.official_level}" if chart.official_level else ""
        lines.append(f"・{chart.title} [{SHORT_DIFF[chart.difficulty]}] "
                     f"{star}({chart.unofficial_level:.1f}) {status}")
    lines += ["", f"対象 {total}譜面から選曲", "難易度: SNJ@KMZS DP非公式難易度表"]
    if hashtags:
        lines.append(" ".join(hashtags))
    return "\n".join(lines)  # リストの各行を改行でつなげて1つの文字列にする
