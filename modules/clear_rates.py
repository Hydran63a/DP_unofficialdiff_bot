"""INFINITAS DP のクリアレート（譜面ごとのクリア率）の CSV を読み込むモジュール。

CSV の置き場所（☆ごとに1ファイル）:
    level01.csv 〜 level12.csv

CSV の形:
    title,folder,difficulty,clear_rate,survey_date,note
    5.1.1.,beatmania IIDX,DPA,87.57,,提供データ
    era (nostalmix),beatmania IIDX 3rd style,DPH,61.6,2026-12-02,

    difficulty … DPN / DPH / DPA / DPL（DP の NORMAL / HYPER / ANOTHER / LEGGENDARIA）
    clear_rate … クリア率（%）
    survey_date … 調査日。空欄の行もある（提供データ）

サイトでは「クリアレート順の並び替え」と「長押しで表示」に使う。
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

from modules.titles import normalize_title

DIFFICULTY_BY_CODE = {"DPN": "NORMAL", "DPH": "HYPER", "DPA": "ANOTHER", "DPL": "LEGGENDARIA"}


@dataclass(frozen=True)
class ClearRates:
    rates: dict[tuple[str, str], float]  # {(比較用曲名, 譜面): クリア率%}
    survey_date: str | None  # データの調査日（いちばん新しい日付）


def load_clear_rates(folder: Path, aliases: dict[str, str]) -> ClearRates:
    """フォルダの level*.csv をすべて読む。aliases は曲名の読み替え表（CSV と同じもの）。"""
    rates: dict[tuple[str, str], float] = {}
    dates: set[str] = set()
    for path in sorted(folder.glob("level*.csv")):
        # utf-8-sig：先頭の BOM（目に見えない目印）を取り除いて読む
        with path.open(encoding="utf-8-sig", newline="") as file:
            for row in csv.DictReader(file):
                difficulty = DIFFICULTY_BY_CODE.get((row.get("difficulty") or "").strip())
                try:
                    rate = float(row.get("clear_rate") or "")
                except ValueError:
                    continue  # 数字でない行は使わない
                if difficulty is None:
                    continue
                key = normalize_title(row.get("title") or "")
                if key in aliases:
                    key = normalize_title(aliases[key])  # 難易度表の書き方にそろえる
                rates[(key, difficulty)] = rate
                if (row.get("survey_date") or "").strip():
                    dates.add(row["survey_date"].strip())
    return ClearRates(rates=rates, survey_date=max(dates) if dates else None)
