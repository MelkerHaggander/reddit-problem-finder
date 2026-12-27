"""Import: every supported layout, privacy at the door, and streaming."""

from __future__ import annotations

import gzip
import json

import pytest
import zstandard

from rpf.sources import places
from rpf.sources.datasets import create_dataset, import_files, open_dataset
from rpf.sources.files import UnreadableFile, normalise, read_records
from rpf.text.clean import content_hash, is_bot, looks_like_ad, scrub, tidy
from rpf.text.lang import guess_language

POST = {"id": "abc1", "subreddit": "demo", "author": "Real_Name", "created_utc": 1767225600, "title": "Charting twice",
        "selftext": "We write everything twice. Mail me at a.b@example.com or u/Other_User", "score": 5, "num_comments": 2,
        "permalink": "/r/demo/comments/abc1/charting_twice/"}  # fmt: skip
COMMENT = {"id": "def2", "subreddit": "demo", "author": "Someone", "created_utc": "1767229200", "body": "Same here, every shift.",
           "link_id": "t3_abc1", "parent_id": "t3_abc1", "score": 3}  # fmt: skip


def lines(*records):
    return ("\n".join(json.dumps(r) for r in records) + "\n").encode()


def load(app_db, path, name=None, **extra):
    dataset = create_dataset(app_db, "test", "import")
    stats = import_files(app_db, dataset, [(path, name or path.name)], **extra)
    with open_dataset(dataset) as db:
        return stats, {r["id"]: dict(r) for r in db.query("SELECT * FROM docs")}


@pytest.mark.parametrize("pack", ["plain", "gzip", "zstd"])
def test_line_files_in_any_compression_even_with_the_wrong_name(app_db, tmp_path, pack):
    data = lines(POST, COMMENT)
    data = {"plain": data, "gzip": gzip.compress(data), "zstd": zstandard.compress(data)}[pack]
    path = tmp_path / "demo_mixed.zst"
    path.write_bytes(data)
    stats, docs = load(app_db, path)
    assert (stats.posts, stats.comments) == (1, 1)
    assert docs["t1_def2"]["post_id"] == "t3_abc1"
    assert docs["t1_def2"]["created"] == 1767229200


def test_names_and_contact_details_never_reach_the_disk(app_db, tmp_path):
    path = tmp_path / "a.jsonl"
    path.write_bytes(lines(POST, COMMENT))
    _, docs = load(app_db, path)
    stored = json.dumps(docs)
    for secret in ("Real_Name", "Someone", "example.com", "Other_User"):
        assert secret not in stored
    assert docs["t3_abc1"]["author"] != docs["t1_def2"]["author"]
    assert len(docs["t3_abc1"]["author"]) == 16


def test_same_author_gets_the_same_code(app_db, tmp_path):
    path = tmp_path / "a.jsonl"
    path.write_bytes(lines(POST, {**COMMENT, "author": "Real_Name"}))
    _, docs = load(app_db, path)
    assert docs["t3_abc1"]["author"] == docs["t1_def2"]["author"]


def test_removed_bots_and_duplicates_are_left_out(app_db, tmp_path):
    path = tmp_path / "a.jsonl"
    path.write_bytes(
        lines(
            POST,
            POST,
            {**COMMENT, "body": "[deleted]"},
            {**COMMENT, "id": "x3", "author": "AutoModerator", "body": "Rules"},
            {**COMMENT, "id": "x4", "body": "Beep boop. I am a bot"},
            {**COMMENT, "id": "x5", "_meta": {"was_deleted_later": True}},
        )
        + b"{broken\n"
    )
    stats, docs = load(app_db, path)
    assert set(docs) == {"t3_abc1"}
    assert (stats.removed, stats.bots, stats.duplicates, stats.unreadable) == (2, 2, 1, 1)


def test_reddit_listing_with_nested_replies(app_db, tmp_path):
    reply = {"kind": "t1", "data": {**COMMENT, "id": "aa1", "parent_id": "t1_def2", "replies": ""}}
    listing = [
        {"kind": "Listing", "data": {"children": [{"kind": "t3", "data": POST}]}},
        {"kind": "Listing", "data": {"children": [
            {"kind": "t1", "data": {**COMMENT, "replies": {"kind": "Listing", "data": {"children": [reply]}}}},
            {"kind": "more", "data": {"children": ["zz"]}},
        ]}},
    ]  # fmt: skip
    path = tmp_path / "thread.json"
    path.write_text(json.dumps(listing, indent=1))
    _, docs = load(app_db, path)
    assert set(docs) == {"t3_abc1", "t1_def2", "t1_aa1"}
    assert docs["t1_aa1"]["parent_id"] == "t1_def2"


def test_reddit_data_export_csv(app_db, tmp_path):
    path = tmp_path / "comments.csv"
    path.write_text(
        "id,permalink,date,ip,subreddit,gildings,link,parent,body,media\n"
        'k9x,https://www.reddit.com/r/demo/comments/abc1/title/k9x/,2025-12-24 10:00:00 UTC,,demo,0,'
        'https://www.reddit.com/r/demo/comments/abc1/title/,,"Line one\nline two",\n'
    )  # fmt: skip
    _, docs = load(app_db, path)
    row = docs["t1_k9x"]
    assert row["post_id"] == "t3_abc1"
    assert row["created"] == 1766570400
    assert "line two" in row["body"]


def test_simple_csv_without_ids_is_marked_as_not_linkable(app_db, tmp_path):
    path = tmp_path / "own.csv"
    path.write_text("Subreddit;Title;Text;Date\ndemo;Slow app;It takes ages;2025-01-02\n")
    _, docs = load(app_db, path)
    (doc_id,) = docs
    assert doc_id.startswith("x_")


def test_texts_from_another_forum_keep_their_own_addresses(app_db, tmp_path):
    """They would otherwise get links to Reddit, which would be the wrong source."""
    path = tmp_path / "export.csv"
    path.write_text(
        "forum,link,thread,title,body,author,date\n"
        "familjeliv.example.se,https://familjeliv.example.se/t/7,,Sover aldrig,Vi vaknar sex gånger varje natt,Anna,2026-05-01\n"
        "familjeliv.example.se,https://familjeliv.example.se/t/7#2,https://familjeliv.example.se/t/7,,Samma här i två år,Bo,2026-05-02\n"
        "forum.example.org,,,Late again,My client never pays on time,Anna,2026-05-03\n",
        encoding="utf-8",
    )
    stats, docs = load(app_db, path)
    assert (stats.posts, stats.comments, stats.skipped) == (2, 1, 0)
    first, reply = docs["familjeliv.example.se/t/7"], docs["familjeliv.example.se/t/7#2"]
    assert reply["post_id"] == first["post_id"] == first["id"] and reply["body"] == "Samma här i två år"
    assert places.link(first["sub"], first["post_id"], first["id"]) == "https://familjeliv.example.se/t/7"
    assert places.label(first["sub"]) == "familjeliv.example.se"
    other = next(d for d in docs.values() if d["sub"] == "forum.example.org")
    assert places.link(other["sub"], other["post_id"], other["id"]) == ""
    # The same name on two forums can be two people.
    assert other["author"] != first["author"]


def test_texts_from_another_forum_with_ids_but_no_addresses(app_db, tmp_path):
    path = tmp_path / "export.jsonl"
    common = {"forum": "https://forum.example.org/", "created_at": "2026-05-01T10:00:00Z"}
    path.write_bytes(lines(
        {**common, "id": 12, "title": "Late again", "text": "My client never pays on time", "author": "a"},
        {**common, "id": 13, "thread": 12, "text": "Mine pays after two reminders", "author": "b"},
        {**common, "id": 14, "thread": 12, "parent_id": 13, "text": "So does mine, every month", "author": "c"},
    ))  # fmt: skip
    _, docs = load(app_db, path)
    first = next(d for d in docs.values() if d["title"])
    assert len(docs) == 3 and {d["post_id"] for d in docs.values()} == {first["id"]}
    assert all(not places.link(d["sub"], d["post_id"], d["id"]) for d in docs.values())
    assert next(d for d in docs.values() if "So does" in d["body"])["parent_id"] in docs


@pytest.mark.parametrize("record", [
    {"forum": "nursing", "id": "abc1", "title": "Charting twice", "body": "We write everything twice"},
    {"forum": "javascript:alert(1)", "title": "Charting twice", "body": "We write everything twice"},
])  # fmt: skip
def test_a_forum_without_an_address_is_not_guessed(app_db, tmp_path, record):
    path = tmp_path / "export.jsonl"
    path.write_bytes(lines(record))
    stats, docs = load(app_db, path)
    assert stats.skipped == 1 and not docs


def test_filters_for_subreddit_and_time(app_db, tmp_path):
    path = tmp_path / "RS_2026-01.jsonl"
    path.write_bytes(lines(POST, {**POST, "id": "b", "subreddit": "other"}, {**POST, "id": "c22", "created_utc": 1}))
    stats, docs = load(app_db, path, subs=["DEMO"], after=1000)
    assert set(docs) == {"t3_abc1"}
    assert stats.skipped == 2


def test_subreddit_from_the_file_name():
    record = {"id": "q1", "author": "a", "body": "text", "link_id": "t3_p1", "created_utc": 1}
    assert normalise(record, "r_nursing_comments.jsonl")["sub"] == "nursing"
    assert normalise(record, "some_long_name_comments.zst")["sub"] == "some_long_name"


@pytest.mark.parametrize(
    ("content", "reason"),
    [(b"", "file_empty"), (b"\x89PNG\r\n\x00\x00", "unknown_format"), (b"a,b\n1,2\n", "csv_columns"), (b"[1, 2", "not_json"),
     (zstandard.compress(lines(POST) * 5000)[:200], "file_damaged")],
)  # fmt: skip
def test_unknown_files_give_a_reason(tmp_path, content, reason):
    path = tmp_path / "f"
    path.write_bytes(content)
    with pytest.raises(UnreadableFile, match=reason):
        list(read_records(path))


def test_bot_names():
    assert is_bot("AutoModerator")
    assert is_bot("Helper_Bot")
    assert is_bot("WikiBot2")
    assert not is_bot("talbot")
    assert not is_bot("Lancelot")


def test_text_helpers():
    assert tidy("**Bold** and [text](https://a.b/c)\n> somebody else\nhttps://x.y") == "Bold and text\n[link]"
    assert scrub("Ring 070-123 45 67 på 2024-01-02") == "Ring [number] på 2024-01-02"
    assert content_hash("Hello,  World!") == content_hash("hello world")
    assert looks_like_ad("Use code SAVE and sign up today [link]")
    assert not looks_like_ad("I signed up and the portal still crashes [link]")
    assert guess_language("Vi måste skriva samma sak två gånger varje dag") == "sv"
    assert guess_language("We have to write the same thing twice") == "en"
    assert guess_language("Ich habe das nicht gesehen und es ist so") == "other"
    assert guess_language("ok") == ""
