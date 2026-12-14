"""メンションでの CSV 取り込み（modules/reply_bot.py）のテスト。

本物の Misskey にはつながず、「にせのクライアント」（FakeClient）を使って動きを確かめます。
"""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from modules.difficulty_table import parse_table  # noqa: E402
from modules.recommend import find_candidates, parse_clear_types, parse_level_range  # noqa: E402
from modules.reply_bot import ImportContext, run_replies  # noqa: E402
from modules.store import Store  # noqa: E402
from tests.test_core import CSV_TEXT, TABLE_HTML  # noqa: E402

NOW = datetime(2026, 11, 29, 19, 0, tzinfo=timezone.utc)
ME = "bot-id"


def mention(note_id, username, *, files=(), host=None, minutes_ago=1, visibility="specified"):
    """Misskey のメンションのノートの形をまねたもの。"""
    return {
        "id": note_id,
        "userId": f"id-{username}",
        "user": {"username": username, "host": host, "isBot": False},
        "createdAt": (NOW - timedelta(minutes=minutes_ago)).isoformat().replace("+00:00", "Z"),
        "visibility": visibility,
        "text": "@dpbot",
        "files": list(files),
    }


CSV_FILE = {"name": "XXXX_dp_score.csv", "url": "https://example.invalid/csv", "size": 1000}


class FakeClient:
    """MisskeyClient の代わり。投稿した内容を posted に記録するだけ。"""

    def __init__(self, mentions):
        self.mentions = mentions
        self.posted = []

    def get_me(self):
        return {"id": ME}

    def get_mentions(self, *, since_id=None, since_date_ms=None, limit=100):
        return self.mentions

    def create_note(self, text, **kwargs):
        self.posted.append((text, kwargs))
        return {"id": "new"}


def make_ctx():
    return ImportContext(
        aliases_path=Path("no-such-file.json"),
        max_csv_bytes=2_000_000,
        timeout=5,
        # 残りの譜面数は、難易度表の全譜面から未プレイ・未クリアを数える（本物は main.py の find_targets）
        count_remaining=lambda clears: len(find_candidates(
            parse_table(TABLE_HTML), clears, parse_level_range("5.9-12.7"), parse_clear_types("NO PLAY,FAILED"))),
        level_label="5.9〜12.7",
        download=lambda url, max_bytes, timeout: CSV_TEXT.encode("utf-8"),  # ダウンロードの代わり
    )


def test_first_run_only_initializes(tmp_path):
    with Store(tmp_path / "t.sqlite3") as store:
        client = FakeClient([mention("n1", "owner", files=[CSV_FILE])])
        result = run_replies(client, store, make_ctx(), "owner", NOW, dry_run=False)
        assert result.initialized and client.posted == []  # 過去のメンションは処理しない


def test_owner_csv_is_imported_and_replied(tmp_path):
    with Store(tmp_path / "t.sqlite3") as store:
        store.set_state("reply_initialized_at_ms", "0")  # 初期化済みにしておく
        client = FakeClient([
            mention("n1", "owner", files=[CSV_FILE]),
            mention("n2", "stranger", files=[CSV_FILE]),  # 持ち主以外 → 反応しない
            mention("n3", "owner", host="other.example"),  # ほかのサーバー → 反応しない
        ])
        result = run_replies(client, store, make_ctx(), "owner", NOW, dry_run=False)

        assert result.imported == 1
        assert len(client.posted) == 1
        text, kwargs = client.posted[0]
        assert "CSVを取り込みました（1曲）" in text
        assert kwargs["reply_id"] == "n1" and kwargs["visibility"] == "specified" and kwargs["local_only"]
        assert store.load_clears()  # 取り込まれている
        assert store.get_state("last_mention_id") == "n3"  # 読んだ位置が進んでいる

        # もう一度動かしても、同じメンションは処理しない
        run_replies(client, store, make_ctx(), "owner", NOW, dry_run=False)
        assert len(client.posted) == 1


def test_lamp_changes_are_reported(tmp_path):
    with Store(tmp_path / "t.sqlite3") as store:
        store.set_state("reply_initialized_at_ms", "0")
        # 1回目：ANOTHER が FAILED の CSV
        run_replies(FakeClient([mention("n1", "owner", files=[CSV_FILE])]), store, make_ctx(), "owner", NOW,
                    dry_run=False)
        # 2回目：ANOTHER が EASY CLEAR になった CSV
        ctx = make_ctx()
        improved = CSV_TEXT.replace("40,FAILED", "12,EASY CLEAR").encode("utf-8")
        ctx = ImportContext(**{**ctx.__dict__, "download": lambda url, max_bytes, timeout: improved})
        client = FakeClient([mention("n2", "owner", files=[CSV_FILE])])
        run_replies(client, store, ctx, "owner", NOW, dry_run=False)
        text = client.posted[0][0]
        assert "ランプが上がった譜面：1" in text
        assert "RUGGED ASH [A] FAILED → EASY" in text


def test_mention_without_csv_gets_help(tmp_path):
    with Store(tmp_path / "t.sqlite3") as store:
        store.set_state("reply_initialized_at_ms", "0")
        client = FakeClient([mention("n1", "owner")])
        run_replies(client, store, make_ctx(), "owner", NOW, dry_run=False)
        assert "CSV を添付してメンション" in client.posted[0][0]


def test_old_mention_is_ignored(tmp_path):
    with Store(tmp_path / "t.sqlite3") as store:
        store.set_state("reply_initialized_at_ms", "0")
        client = FakeClient([mention("n1", "owner", files=[CSV_FILE], minutes_ago=120)])
        run_replies(client, store, make_ctx(), "owner", NOW, dry_run=False)
        assert client.posted == []


def test_sync_from_site(tmp_path):
    """連携サイトの CSV を取り込む（にせのサイトを使う）。同じ CSV は2回取り込まない。"""
    import hashlib
    import httpx
    from modules.site_sync import sync_from_site

    raw = CSV_TEXT.encode("utf-8")
    sha = hashlib.sha256(raw).hexdigest()
    seen = []

    def fake_site(request):
        seen.append(request)
        if request.headers.get("X-Bot-Secret") != "s" * 40:
            return httpx.Response(401, json={"error": "認証できません"})
        if request.url.params.get("download") == "1":
            return httpx.Response(200, content=raw)
        return httpx.Response(200, json={"available": True, "sha256": sha})

    with Store(tmp_path / "t.sqlite3") as store:
        result = sync_from_site(store, "https://example.com/dp/", "s" * 40, Path("no-such.json"),
                                transport=httpx.MockTransport(fake_site))
        assert result.imported and result.songs == 1 and result.first
        assert "取り込みました（1曲" in result.message
        assert seen[0].url == "https://example.com/dp/api/bot.cgi"
        assert store.load_clears()
        again = sync_from_site(store, "https://example.com/dp/", "s" * 40, Path("no-such.json"),
                               transport=httpx.MockTransport(fake_site))
        assert not again.imported and again.message == "新しい CSV はありません"


def test_recommend_request_parsing():
    """「おすすめ」の依頼と、難易度帯の読み取り。"""
    from modules.reply_bot import recommend_request
    assert recommend_request("@dpbot おすすめ") == ""
    assert recommend_request("@dpbot おすすめ 10.2") == "10.2"
    assert recommend_request("@dpbot オススメ 9.6〜10.2 お願い") == "9.6〜10.2"
    assert recommend_request("@dpbot おすすめ １０") == "10"  # 全角の数字も読める
    assert recommend_request("@dp2bot おすすめ") == ""  # 名前の中の数字は難易度ではない
    assert recommend_request("@dpbot こんにちは") is None


def test_mention_recommend_replies(tmp_path):
    """「おすすめ 10.2」とメンションすると、難易度帯を渡しておすすめを返信する。"""
    asked = []

    def fake_recommend(store, range_text):
        asked.append(range_text)
        return f"おすすめ（{range_text or 'いつもの範囲'}）"

    ctx = ImportContext(**{**make_ctx().__dict__, "recommend": fake_recommend})
    with Store(tmp_path / "t.sqlite3") as store:
        store.set_state("reply_initialized_at_ms", "0")
        note = mention("n1", "owner")
        note["text"] = "@dpbot おすすめ 10.2"
        client = FakeClient([note])
        run_replies(client, store, ctx, "owner", NOW, dry_run=False)
        assert asked == ["10.2"]
        assert client.posted[0][0] == "おすすめ（10.2）"
