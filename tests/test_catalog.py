"""INFINITAS 全曲リスト（BEMANIWiki）の読み取りと、難易度表との突き合わせのテスト。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from modules.catalog import build_catalog  # noqa: E402
from modules.difficulty_table import parse_table  # noqa: E402
from modules.infinitas_list import parse_song_list  # noqa: E402
from modules.recommend import find_candidates, parse_clear_types, parse_level_range  # noqa: E402
from tests.test_core import TABLE_HTML  # noqa: E402


def row(category, bg, sp, dp, title):
    """全曲リストの1行（14列）をまねた HTML。"""
    style = f' style="background-color:{bg}; text-align:center;"' if bg else ' style="text-align:center;"'
    cells = [f'<td class="style_td"{style}>{category}</td>']
    cells += [f'<td class="style_td">{v}</td>' for v in sp + dp]
    cells += ['<td class="style_td">150</td>', '<td class="style_td">GENRE</td>',
              f'<td class="style_td">{title}</td>', '<td class="style_td">ARTIST</td>']
    return "<tr>" + "".join(cells) + "</tr>"


LIST_HTML = "<table>" + "".join([
    # RUGGED ASH：DP は N H A だけ（LEGGENDARIA は INFINITAS に無い）。BIT 解禁曲
    row("16/06", "lightblue", ["-", "4", "7", "9", "-"], ["5", "[CN]4", "9", "-"], "RUGGED ASH"),
    # 譜面ごとに名前が違う曲：最初の名前を使う。楽曲パックの曲
    row("PK3", "#FF9", ["-", "3", "5", "-", "-"], ["3", "3<span>[BSS]</span>", "-", "-"],
        "KEEP ON MOVIN&apos;[A]KEEP ON MOVIN&apos; (mix)"),
]) + "</table>"


def test_parse_song_list():
    songs = {s.title: s for s in parse_song_list(LIST_HTML)}
    assert songs["RUGGED ASH"].unlock == "bit"
    assert songs["RUGGED ASH"].dp_levels == {"NORMAL": 5, "HYPER": 4, "ANOTHER": 9}  # [CN] は読み飛ばす
    assert songs["KEEP ON MOVIN'"].unlock == "pack"


def test_catalog_keeps_only_infinitas_charts():
    catalog = build_catalog(parse_table(TABLE_HTML), parse_song_list(LIST_HTML), aliases={})
    found = {(c.title, c.difficulty): c.official_level for c in catalog.charts}
    # RUGGED ASH の LEGGENDARIA は INFINITAS に無いので外れる。☆は INFINITAS の値になる
    assert found == {("RUGGED ASH", "HYPER"): 4, ("RUGGED ASH", "ANOTHER"): 9, ("KEEP ON MOVIN'", "HYPER"): 3}


def test_songs_missing_from_csv_count_as_no_play():
    """CSV に無い曲でも、INFINITAS にある曲なら未プレイとして候補になる（BIT 未解禁の曲など）。"""
    catalog = build_catalog(parse_table(TABLE_HTML), parse_song_list(LIST_HTML), aliases={})
    everything = parse_level_range("5.9-12.7")
    no_play = parse_clear_types("NO PLAY,FAILED")
    found = find_candidates(catalog.charts, {}, everything, no_play, infinitas_titles=set(catalog.unlock))
    assert {(c.chart.title, c.chart.difficulty) for c in found} == {
        ("RUGGED ASH", "HYPER"), ("RUGGED ASH", "ANOTHER"), ("KEEP ON MOVIN'", "HYPER")}
    # infinitas_titles を渡さなければ、CSV に無い曲は候補にならない
    assert find_candidates(catalog.charts, {}, everything, no_play) == []


def test_title_sort_key():
    """曲名の並び：英字 → 数字 → かな・漢字（読みの あいうえお順） → 記号。"""
    from modules.readings import sort_key
    overrides = {"蛇神": "かがち"}
    titles = ["蛇神", "ΕΛΠΙΣ", "1116", "Abyss", "おーまい！らぶりー！すうぃーてぃ！だーりん！", "お菓子の王国", "ピアノ協奏曲", "開きたまえ！"]
    ordered = sorted(titles, key=lambda t: sort_key(t, overrides))
    # 長音「ー」は前の母音（おーまい → おおまい）、濁点・半濁点は無視（ぴあの → ひあの）して比べる
    assert ordered == ["Abyss", "1116", "おーまい！らぶりー！すうぃーてぃ！だーりん！", "お菓子の王国", "蛇神",
                       "ピアノ協奏曲", "開きたまえ！", "ΕΛΠΙΣ"]


def test_load_clear_rates(tmp_path):
    """クリアレートの CSV（☆ごと）を読み、曲名の読み替えもして {(曲名, 譜面): %} にする。"""
    from modules.clear_rates import load_clear_rates
    from modules.titles import normalize_title
    (tmp_path / "level09.csv").write_text(
        "﻿title,folder,difficulty,clear_rate,survey_date,note\n"
        "RUGGED ASH,beatmania IIDX substream,DPA,81.5,,提供データ\n"
        "Amor De Verao,beatmania IIDX 25 CANNON BALLERS,DPH,90.1,2026-12-02,\n"
        "壊れた行,x,DPX,abc,,\n",
        encoding="utf-8")
    rates = load_clear_rates(tmp_path, {normalize_title("Amor De Verao"): "Amor De Verão"})
    assert rates.rates == {(normalize_title("RUGGED ASH"), "ANOTHER"): 81.5,
                           (normalize_title("Amor De Verão"), "HYPER"): 90.1}
    assert rates.survey_date == "2026-12-02"
