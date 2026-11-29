"""テスト。`python -m pytest` で実行します。

テストは「この入力ならこの結果になるはず」をプログラムで確かめるものです。
assert 〇〇 は「〇〇が正しくなければ失敗にする」という意味です。
"""

import random
import sys
from pathlib import Path

import pytest

# tests フォルダの1つ上（プロジェクトのフォルダ）から modules を import できるようにする
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from modules.difficulty_table import parse_table  # noqa: E402
from modules.infinitas_csv import CsvFormatError, decode_csv_bytes, parse_csv  # noqa: E402
from modules.recommend import find_candidates, parse_clear_types, parse_level_range, pick  # noqa: E402
from modules.store import Store  # noqa: E402
from modules.titles import normalize_title  # noqa: E402

TABLE_HTML = """
<table class="run">
<tr><th colspan="4">ZINRAI ALL MUSIC</th></tr>
<tr><th colspan="4">substream</th></tr>
<tr><td class="rank"><a class="music" href="music.php?id=01009-5-0"><span class="H">☆4 (5.9)</span></a></td><td class="rank"><a class="music" href="music.php?id=01009-7-0"><span class="A">☆9 (9.0)</span></a></td><td class="rank"><a class="music" href="music.php?id=01009-9-0"><span class="L">☆12 (12.2)</span></a></td><td class="music">RUGGED ASH</td></tr>
<tr><td class="rank"><a class="music" href="music.php?id=01005-5-1"><span class="H">☆3 (5.9)</span></a></td><td class="rank">-</td><td class="rank">-</td><td class="music">KEEP ON MOVIN&apos;</td></tr>
</table>
"""

CSV_TEXT = (
    "﻿バージョン,タイトル,アーティスト,"
    + ",".join(f"{d} スコア,{d} 最終スコア更新時刻,{d} ミスカウント,{d} クリアタイプ,{d} プレー回数,{d} 最終プレー日時"
               for d in ("BEGINNER", "NORMAL", "HYPER", "ANOTHER", "LEGGENDARIA"))
    + ",\n"
    + "1st&substream,RUGGED ASH,x,0,---,---,NO PLAY,0,---,0,---,---,NO PLAY,0,---,"
      "900,2026-01-01 00:00,5,HARD CLEAR,3,2026-01-01 00:00,"
      "500,2026-01-02 00:00,40,FAILED,2,2026-01-05 21:30,"
      "0,---,---,NO PLAY,0,---\n"
)


def test_normalize_title():
    assert normalize_title("ＡＢＣ　～ｍｉｘ～") == normalize_title("ABC ~mix~")
    assert normalize_title("KEEP ON MOVIN&apos;") == normalize_title("KEEP ON MOVIN'")
    # 大文字・小文字は区別する（別の曲がある）
    assert normalize_title("SHOOTING STAR") != normalize_title("Shooting Star")


PAST_HTML = """
<table class="rank_p1"><tr><th class="rank"></th><th>1st</th><th>DJT</th><th>CS 6th</th></tr>
<tr class="tile_1">
<td class="rank">10.2</td>
<td>
<a class="music" href="music.php?id=10003-7-0"><span class="A">A-JAX (3-WAY MIX) [A]</span></a><br>
<a class="music" href="music.php?id=00018-5-1"><span class="H">GAMBOL (DJT) [H]</span></a><br>
<a class="music" href="music.php?id=08001-5-0"><span class="H">jelly kiss (CS 6th) [H]</span></a><br>
</td>
</tr>
</table>
"""


def test_parse_past_table():
    from modules.difficulty_table import merge_past_charts, parse_past_table
    past = parse_past_table(PAST_HTML)
    # (3-WAY MIX) は曲名の一部なので残し、(DJT) や (CS 6th) の注記は外す
    assert [c.title for c in past] == ["A-JAX (3-WAY MIX)", "GAMBOL", "jelly kiss"]
    assert past[0].unofficial_level == 10.2 and past[0].official_level == 0
    # 今の表にある曲（GAMBOL）は今の表の値を使い、無い曲だけ足す
    current = parse_table(TABLE_HTML)
    merged = merge_past_charts(current, past)
    assert len(merged) == len(current) + 3  # GAMBOL は今の表（テスト用）に無いので足される


def test_parse_table():
    charts = parse_table(TABLE_HTML)
    assert len(charts) == 4  # RUGGED ASH の H/A/L と KEEP ON MOVIN' の H
    leg = [c for c in charts if c.difficulty == "LEGGENDARIA"][0]
    assert (leg.title, leg.official_level, leg.unofficial_level, leg.version) == ("RUGGED ASH", 12, 12.2, "substream")
    assert charts[-1].title == "KEEP ON MOVIN'"


def test_parse_csv():
    records = parse_csv(decode_csv_bytes(CSV_TEXT.encode("utf-8")))
    by_diff = {r.difficulty: r for r in records}
    assert by_diff["HYPER"].clear_type == "HARD CLEAR"
    assert by_diff["ANOTHER"].miss_count == 40
    assert by_diff["LEGGENDARIA"].last_played is None
    # 最終プレー日時と最終スコア更新時刻は別々に読む
    assert by_diff["ANOTHER"].last_played == "2026-01-05 21:30"
    assert by_diff["ANOTHER"].score_updated == "2026-01-02 00:00"


def test_parse_csv_rejects_other_file():
    with pytest.raises(CsvFormatError):
        parse_csv("a,b,c\n1,2,3\n")


def test_level_range():
    assert parse_level_range("11.6").label() == "11.6"
    r = parse_level_range("12.0〜12.2")
    assert 12.1 in r and 12.3 not in r
    assert 12.7 in parse_level_range("12")


def test_clear_types():
    assert parse_clear_types("<CLEAR") == {"NO PLAY", "FAILED", "ASSIST CLEAR", "EASY CLEAR"}
    assert parse_clear_types("no play,failed") == {"NO PLAY", "FAILED"}


def test_recommend_flow(tmp_path):
    """CSV 取り込み → 候補探し → 選曲 の一連の流れ。"""
    charts = parse_table(TABLE_HTML)
    raw = CSV_TEXT.encode("utf-8")
    with Store(tmp_path / "test.sqlite3") as store:
        store.import_records(parse_csv(decode_csv_bytes(raw)), raw)
        clears = store.load_clears()
    candidates = find_candidates(charts, clears, parse_level_range("5.9-12.7"), parse_clear_types("<CLEAR"))
    # HYPER は HARD CLEAR なので対象外。KEEP ON MOVIN' は CSV に無いので対象外
    assert {(c.chart.difficulty, c.clear_type) for c in candidates} == {("ANOTHER", "FAILED"),
                                                                        ("LEGGENDARIA", "NO PLAY")}
    picks = pick(candidates, 4, rng=random.Random(0))
    assert len(picks) == 2  # 候補が2つしかなければ2曲だけ


def test_pick_avoids_recent():
    charts = parse_table(TABLE_HTML)
    from modules.recommend import Candidate
    candidates = [Candidate(c, "NO PLAY") for c in charts]
    recent = {candidates[0].chart.chart_id}
    for seed in range(20):
        picks = pick(candidates, 3, avoid=recent, rng=random.Random(seed))
        assert candidates[0] not in picks  # 候補が足りていれば最近のものは選ばれない


def test_merge_fills_missing_chart_of_existing_song():
    """今の表に曲はあるが譜面が足りないとき（jelly kiss の ANOTHER など）は、その譜面だけ足す。"""
    from modules.difficulty_table import Chart, merge_past_charts
    current = parse_table(TABLE_HTML)  # KEEP ON MOVIN' は HYPER だけ
    past = [
        Chart("KEEP ON MOVIN'", "ANOTHER", 0, 9.0, "", "c0001-7-0"),  # 足りない譜面 → 足す
        Chart("KEEP ON MOVIN'", "HYPER", 0, 7.0, "", "c0001-5-0"),  # 今の表にある → 足さない（今の値を使う）
    ]
    merged = merge_past_charts(current, past)
    keep = {c.difficulty: c for c in merged if c.title == "KEEP ON MOVIN'"}
    assert keep["HYPER"].unofficial_level == 5.9  # 今の表の値のまま
    assert keep["ANOTHER"].unofficial_level == 9.0
    assert keep["ANOTHER"].version == "substream"  # 今の表にある曲のバージョン名を使う


def test_infinitas_version_song_in_table_is_imported(tmp_path):
    """CSV のバージョンが INFINITAS でも、難易度表にある曲（1116 など）は取り込んで候補にする。"""
    from modules.importer import records_from_csv
    csv_text = CSV_TEXT.replace("1st&substream,RUGGED ASH", "INFINITAS,RUGGED ASH")
    records = records_from_csv(csv_text.encode("utf-8"), tmp_path / "no-aliases.json")
    assert {r.title for r in records} == {"RUGGED ASH"}
    clears = {(r.title_key, r.difficulty): r.clear_type for r in records}
    found = find_candidates(parse_table(TABLE_HTML), clears, parse_level_range("5.9-12.7"), parse_clear_types("<CLEAR"))
    assert found  # 候補に出る
