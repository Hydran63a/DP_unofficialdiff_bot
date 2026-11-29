"""DP非公式難易度表（SNJ@KMZS）を読み込むモジュール。

取得元: https://zasa.sakura.ne.jp/dp/run.php （全曲表）

全曲表の HTML は、1曲が1行（<tr>）になっていて、次のような形です。

    <tr>
      <td class="rank"><a href="music.php?id=01009-5-0"><span class="H">☆4 (5.9)</span></a></td>  ← HYPER
      <td class="rank"><a href="music.php?id=01009-7-0"><span class="A">☆9 (9.0)</span></a></td>  ← ANOTHER
      <td class="rank"><a href="music.php?id=01009-9-0"><span class="L">☆12 (12.2)</span></a></td> ← LEGGENDARIA
      <td class="music">RUGGED ASH</td>                                                          ← 曲名
    </tr>

「☆4 (5.9)」の ☆4 が公式難易度、(5.9) が非公式難易度です。
譜面が無いところは「-」になっています。

サイトに負担をかけないための決まり:
    - 取得した HTML はファイルに保存（キャッシュ）し、決まった時間がたつまで再取得しない
    - User-Agent で「何のプログラムか」を名乗る
"""

from __future__ import annotations

import html
import json
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx

from modules.misskey import make_ssl_context
from modules.titles import normalize_title

TABLE_URL = "https://zasa.sakura.ne.jp/dp/run.php"
USER_AGENT = "iidx-dp-recommend-bot (unofficial; personal use)"

# span の class 名 → 譜面の種類
DIFFICULTY_BY_CLASS = {"H": "HYPER", "A": "ANOTHER", "L": "LEGGENDARIA"}


# @dataclass を付けると、「データを入れておく箱」のクラスを短く書けます。
# frozen=True は「作ったあと中身を書き換えられない」設定（うっかり変更を防ぐ）。
@dataclass(frozen=True)
class Chart:
    """難易度表の1譜面ぶんのデータ。"""

    title: str  # 曲名（表示用）
    difficulty: str  # "HYPER" / "ANOTHER" / "LEGGENDARIA"
    official_level: int  # 公式の☆（1〜12）。0 は不明（過去作の表から補った削除曲）
    unofficial_level: float  # 非公式難易度（5.9〜12.7）
    version: str  # 収録バージョン（"1st style" など）
    chart_id: str  # サイト内の譜面ID（"01009-9-0" など）

    @property
    def title_key(self) -> str:
        """比較用の曲名（titles.normalize_title を参照）。"""
        return normalize_title(self.title)


# ---------------------------------------------------------------------------
# HTML を読み解く（パース）
# ---------------------------------------------------------------------------

# 正規表現の読み方（ざっくり）:
#   .*?      … 何でもいいので、できるだけ短く
#   (...)    … () で囲んだ部分をあとで取り出せる（グループ）
#   (?P<name>...) … 名前付きグループ。match["name"] で取り出せる
_ROW = re.compile(r"<tr>(.*?)</tr>", re.S)  # re.S は「. が改行にもマッチする」設定
_SECTION = re.compile(r'<th colspan="4">(?P<name>[^<]*)</th>')
_CELL_RANK = re.compile(
    r'href="music\.php\?id=(?P<id>[0-9-]+)"><span class="(?P<cls>[HAL])">'
    r"☆(?P<official>\d+) \((?P<unofficial>[\d.]+)\)</span>"
)
_CELL_TITLE = re.compile(r'<td class="music">(?P<title>.*?)</td>', re.S)


def parse_table(page: str) -> list[Chart]:
    """全曲表の HTML から、譜面の一覧（list[Chart]）を作る。"""
    charts: list[Chart] = []
    version = ""
    for row_match in _ROW.finditer(page):  # finditer：マッチした所を順番に1つずつ取り出す
        row = row_match.group(1)

        # 見出しの行（<th>）ならバージョン名を覚えておく
        section = _SECTION.search(row)
        if section:
            name = html.unescape(section["name"]).strip()
            if name != "ZINRAI ALL MUSIC":  # 表全体のタイトル行は無視
                version = name
            continue

        title_match = _CELL_TITLE.search(row)
        if not title_match:
            continue
        # 曲名の中にタグ（<span> など）があっても消して、文字だけにする
        title = html.unescape(re.sub(r"<[^>]+>", "", title_match["title"])).strip()

        for cell in _CELL_RANK.finditer(row):
            charts.append(
                Chart(
                    title=title,
                    difficulty=DIFFICULTY_BY_CLASS[cell["cls"]],
                    official_level=int(cell["official"]),
                    unofficial_level=float(cell["unofficial"]),
                    version=version,
                    chart_id=cell["id"],
                )
            )
    return charts


# ---------------------------------------------------------------------------
# 取得とキャッシュ
# ---------------------------------------------------------------------------


def _client(timeout: float) -> httpx.Client:
    return httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=timeout, verify=make_ssl_context())


def fetch_table_html(*, timeout: float = 20.0) -> str:
    """サイトから全曲表の HTML をダウンロードする。"""
    # with 文：ブロックを抜けると自動で接続を閉じてくれる書き方
    with _client(timeout) as client:
        response = client.get(TABLE_URL)
        response.raise_for_status()  # 404 や 500 などのときはここで例外（エラー）を起こす
        return response.text


# ---------------------------------------------------------------------------
# 過去作の表（AC から削除された曲の難易度を補うため）
# ---------------------------------------------------------------------------
#
# 全曲表（run.php）には今の AC に入っている曲しか載っていない。
# 削除された曲は、難易度表（rank.php）で「環境」に過去のバージョンを選ぶと載っている。
#
# rank.php（表組1）の形:
#   <tr><td class="rank">10.2</td> <td> <a href="music.php?id=10003-7-0"><span class="A">A-JAX (3-WAY MIX) [A]</span></a> ...
# ・☆（公式難易度）は載っていない → 過去作だけの譜面は official_level=0（不明）にする
# ・曲名の後ろに (DJT) や (CS 6th) のような注記が付くことがある（譜面が変わったバージョン）

PAST_TABLE_URL = "https://zasa.sakura.ne.jp/dp/rank.php"
REQUEST_INTERVAL_SECONDS = 3  # サイトに負担をかけないよう、1回ごとに待つ秒数

# 「環境」の選択肢。a〜 は AC（a330 = Sparkle Shower など）、c〜 は CS（c160 = CS EMPRESS など）
_ENV_OPTION = re.compile(r'<option value="(?P<env>[ac]\d+)"(?P<selected> selected)?>')
_PAST_ROW = re.compile(r'<td class="rank">(?P<level>[\d.]+)</td>(?P<body>.*?)</tr>', re.S)
_PAST_ENTRY = re.compile(
    r'href="music\.php\?id=(?P<id>[0-9-]+)"><span class="(?P<cls>[HAL])">(?P<title>.*?) \[[HAL]\]</span>'
)
_HEADER_CELL = re.compile(r"<th>([^<]+)</th>")
_NOTE = re.compile(r" \((?P<note>[^()]+)\)$")  # 末尾の「 (〜)」


def strip_version_note(title: str, abbreviations: set[str]) -> str:
    """'GAMBOL (HSKY)' → 'GAMBOL'。注記がバージョンの略号や 'CS 〜' のときだけ外す。

    '(step mix)' のように曲名の一部であるカッコは外さない。
    """
    match = _NOTE.search(title)
    if match and (match["note"] in abbreviations or match["note"].startswith("CS ")):
        return title[: match.start()]
    return title


def parse_past_table(page: str) -> list[Chart]:
    """過去作の難易度表（rank.php 表組1）から譜面の一覧を作る。"""
    abbreviations = set(_HEADER_CELL.findall(page))  # 表の見出し（1st, sub, ..., DJT, SIR, ...）
    charts = []
    for row in _PAST_ROW.finditer(page):
        level = float(row["level"])
        for entry in _PAST_ENTRY.finditer(row["body"]):
            title = strip_version_note(html.unescape(entry["title"]).strip(), abbreviations)
            charts.append(Chart(title=title, difficulty=DIFFICULTY_BY_CLASS[entry["cls"]], official_level=0,
                                unofficial_level=level, version="", chart_id=entry["id"]))
    return charts


def fetch_past_charts(*, timeout: float = 20.0, sleep=time.sleep, progress=None) -> list[Chart]:
    """過去作の表を新しいバージョンから順にすべて取得する（数十回の通信。月1回程度で十分）。

    同じ曲・同じ譜面が複数のバージョンにあるときは、いちばん新しいものを使う。
    progress を渡すと、1ページ取るごとに progress("メッセージ") を呼ぶ（画面に進み具合を出すため）。
    """
    seen: dict[tuple[str, str], Chart] = {}
    with _client(timeout) as client:
        form = client.get(PAST_TABLE_URL)
        form.raise_for_status()
        # 「環境」の選択肢から、AC（a〜）と CS（c〜）のバージョンを取り出す。
        # selected（今の AC のバージョン）は全曲表で取れているので除く
        envs = [m["env"] for m in _ENV_OPTION.finditer(form.text) if not m["selected"]]
        # AC を新しい順（a330 → a320 → …）、そのあとに CS を新しい順（c160 → c150 → …）。
        # 同じ譜面があれば先に取った方を使うので、AC の値が優先される
        envs = sorted([e for e in envs if e.startswith("a")], reverse=True) + \
            sorted([e for e in envs if e.startswith("c")], reverse=True)
        if progress:
            progress(f"過去作の難易度表を取得します（{len(envs)}ページ・約{len(envs) * REQUEST_INTERVAL_SECONDS // 60 + 1}分）")
        # enumerate(…, start=1)：1, 2, 3 … と番号を付けながら順に取り出す
        for number, env in enumerate(envs, start=1):
            if progress:
                progress(f"  {number}/{len(envs)} を取得中（{env}）")
            sleep(REQUEST_INTERVAL_SECONDS)
            form_data = {"env": env, "cat": "0", "mode": "p1", "offi": "0", "submit": "表示"}  # 「表示」ボタンを押した形
            # 待っている間にサーバーが接続を切ることがあるので、毎回新しい接続にする（Connection: close）
            # それでも失敗したら、少し待って1回だけやり直す
            for attempt in range(2):
                try:
                    response = client.post(PAST_TABLE_URL, data=form_data, headers={"Connection": "close"})
                    break
                except httpx.TransportError:
                    if attempt == 1:
                        raise
                    sleep(REQUEST_INTERVAL_SECONDS * 3)
            response.raise_for_status()
            for chart in parse_past_table(response.text):
                seen.setdefault((chart.title_key, chart.difficulty), chart)  # 先に見つけた（新しい）方を残す
    return list(seen.values())


def merge_past_charts(current: list[Chart], past: list[Chart]) -> list[Chart]:
    """今の全曲表に、今の表に無い譜面を過去作・CS の表から足す。

    曲ごとではなく「曲＋譜面の種類」ごとに見る。
    たとえば jelly kiss は HYPER は AC の表にあるが、ANOTHER は CS EMPRESS の表にしか無いので、
    ANOTHER だけを足す。今の表にある譜面は、今の表の値をそのまま使う。
    """
    have = {(c.title_key, c.difficulty) for c in current}
    # 譜面IDの先頭2桁はバージョン番号（"10003-7-0" → 10th style）。今の表から対応を作る
    version_by_prefix = {c.chart_id[:2]: c.version for c in current}
    # 今の表にある曲は、そのバージョン名を使う（CS の表の譜面IDは、AC の番号と合わないことがあるため）
    version_by_title = {c.title_key: c.version for c in current}
    added = [
        Chart(title=c.title, difficulty=c.difficulty, official_level=0, unofficial_level=c.unofficial_level,
              version=version_by_title.get(c.title_key) or version_by_prefix.get(c.chart_id[:2], ""),
              chart_id=c.chart_id)
        for c in past
        if (c.title_key, c.difficulty) not in have
    ]
    return current + added


# ---------------------------------------------------------------------------
# キャッシュ付きの読み込み
# ---------------------------------------------------------------------------


def _cached(path: Path, max_age_hours: float, force: bool, fetch) -> list[Chart]:
    """キャッシュが新しければそれを返し、古ければ fetch() で取り直して保存する。"""
    if not force and path.exists():
        age_hours = (time.time() - path.stat().st_mtime) / 3600  # ファイルの更新からの経過時間
        if age_hours < max_age_hours:
            return _read_cache(path)
    try:
        charts = fetch()
    except httpx.HTTPError:
        # 取得に失敗しても、古いキャッシュがあればそれで動かす（サイトが落ちていても止まらないように）
        if path.exists():
            return _read_cache(path)
        raise
    if not charts:
        raise ValueError("難易度表から譜面を1つも読み取れませんでした（サイトの形が変わった可能性があります）")
    _write_cache(path, charts)
    return charts


def load_charts(cache_path: Path, *, past_cache_path: Path | None = None, max_age_hours: float = 24,
                past_max_age_hours: float = 24 * 30, force: bool = False, timeout: float = 20.0,
                progress=None) -> list[Chart]:
    """難易度表を読み込む（全曲表 ＋ 過去作の表で補った削除曲）。

    cache_path          : 全曲表の保存先（例 data/table_cache.json）。max_age_hours ごとに取り直す
    past_cache_path     : 過去作の表の保存先。None なら過去作は使わない。past_max_age_hours ごとに取り直す
    force               : True ならキャッシュを無視して必ず取り直す
    """
    current = _cached(cache_path, max_age_hours, force, lambda: parse_table(fetch_table_html(timeout=timeout)))
    if past_cache_path is None:
        return current
    # lambda は「その場で作る小さな関数」。_cached の中で必要になったときだけ呼ばれる
    past = _cached(past_cache_path, past_max_age_hours, force, lambda: fetch_past_charts(timeout=timeout, progress=progress))
    return merge_past_charts(current, past)


def _read_cache(path: Path) -> list[Chart]:
    data = json.loads(path.read_text(encoding="utf-8"))
    # **item は「辞書の中身をキーワード引数として渡す」書き方。Chart(title=..., difficulty=..., ...) と同じ
    return [Chart(**item) for item in data["charts"]]


def _write_cache(path: Path, charts: list[Chart]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"source": TABLE_URL, "fetched_at": int(time.time()), "charts": [asdict(c) for c in charts]}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
