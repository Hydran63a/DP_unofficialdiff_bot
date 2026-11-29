"""CSV の取り込みで、コマンド（import-csv）とメンション（reply）の両方が使う処理をまとめたモジュール。

同じ処理を2か所に書くと、片方だけ直し忘れることがあるので、1か所にまとめています。
"""

from __future__ import annotations

import dataclasses
import json
from dataclasses import dataclass
from pathlib import Path

from modules.infinitas_csv import CLEAR_TYPES, PlayRecord, decode_csv_bytes, parse_csv
from modules.titles import normalize_title

# CSV の「バージョン」列が INFINITAS の曲。
# INFINITAS 限定曲のほか、INFINITAS に先に入ってあとで AC に入った曲（1116 など）も含まれる。
# そのため、この値で取り込みから外すことはしない（難易度表にあるかどうかで決まる）。
# 「難易度表に見つからない曲」の一覧から外すためだけに使う（限定曲は見つからなくて当然なので）
INFINITAS_ONLY_VERSION = "INFINITAS"


def load_aliases(path: Path) -> dict[str, str]:
    """曲名の読み替え表（data/title_aliases.json）を読む。{ 比較用のCSV曲名: 難易度表の曲名 }"""
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    # キーが "_" で始まるものは説明用のメモとして無視する
    return {normalize_title(k): v for k, v in data.items() if not k.startswith("_")}


def apply_aliases(records: list[PlayRecord], aliases: dict[str, str]) -> list[PlayRecord]:
    """読み替え表にある曲名を、難易度表側の曲名に置き換える。"""
    # dataclasses.replace：frozen の dataclass の一部だけ変えた「コピー」を作る
    return [dataclasses.replace(r, title=aliases[r.title_key]) if r.title_key in aliases else r
            for r in records]


def records_from_csv(raw: bytes, aliases_path: Path) -> list[PlayRecord]:
    """CSV のバイト列 → 取り込む記録の一覧（曲名を読み替え済み）。

    INFINITAS 限定曲も取り込む。難易度表に無いので、表示やおすすめには自然に出てこない。

    CSV の形が違うときは CsvFormatError が起きる（呼んだ側で受け止める）。
    """
    records = parse_csv(decode_csv_bytes(raw))
    return apply_aliases(records, load_aliases(aliases_path))


@dataclass(frozen=True)
class LampChange:
    """前回の取り込みからランプが上がった譜面。"""

    title: str
    difficulty: str
    before: str | None  # 前回のクリアタイプ（前回の記録が無ければ None）
    after: str


def lamp_changes(before: dict[tuple[str, str], str], records: list[PlayRecord]) -> list[LampChange]:
    """前回のクリア状態 before と、今回の records を比べて、ランプが上がった譜面を返す。

    BEGINNER / NORMAL は難易度表の対象外なので数えない。
    """
    changes = []
    for r in records:
        if r.difficulty not in ("HYPER", "ANOTHER", "LEGGENDARIA"):
            continue
        old = before.get((r.title_key, r.difficulty))
        old_rank = CLEAR_TYPES.index(old) if old else 0
        if r.clear_rank > old_rank:
            changes.append(LampChange(r.title, r.difficulty, old, r.clear_type))
    return changes
