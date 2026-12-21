from __future__ import annotations

import json
from io import BytesIO
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest

from common.config import ConfigError
from data.providers.blipbird_provider import BlipbirdProvider
from data.repositories.base import InMemoryRecordWriter
from data.repositories.social_repo import SocialRepository
from data.tasks.ingest_blipbird_posts import main
from data.tasks.ingest_x_posts import run


def page(*ids, cursor=""):
    return {
        "status": "success",
        "tweets": [
            {
                "id": value, "text": "Example", "createdAt": "Tue Nov 14 22:13:20 +0000 2023",
                "author": {"userName": "example"}, "likeCount": 3,
            }
            for value in ids
        ],
        "has_next_page": bool(cursor),
        "next_cursor": cursor,
    }


@pytest.fixture
def search(monkeypatch):
    key = uuid4().hex
    monkeypatch.setenv("X_API_KEY", uuid4().hex)
    monkeypatch.setenv("BLIPBIRD_API_KEY", key)
    replies, calls = [], []

    def respond(self, request, timeout):
        url = urlsplit(request.full_url)
        assert url.scheme == "https" and url.netloc == "api.blipbird.com"
        assert url.path == "/twitter/tweet/advanced_search"
        assert key not in url.query and request.get_header("X-api-key") == key
        calls.append(parse_qs(url.query, keep_blank_values=True))
        result = replies.pop(0)
        if isinstance(result, int):
            raise HTTPError(request.full_url, result, "error", {}, None)
        return BytesIO(json.dumps(result).encode())

    monkeypatch.setattr("urllib.request.OpenerDirector.open", respond)
    return replies, calls


def test_ingest_reuses_x_contract_and_stops_at_unique_limit(search):
    replies, calls = search
    replies.extend([page("9007199254740993", cursor="next"), page("9007199254740993", "2", "3", cursor="more")])
    repo = SocialRepository(InMemoryRecordWriter())
    result = run(
        BlipbirdProvider(max_pages=3), repo, query="AI", start_time="1700000000", end_time="1700003600",
        query_type="Top", limit=2,
    )
    assert result.saved_count == result.fetched_count == 2
    assert calls[0] == {"query": ["AI since_time:1700000000 until_time:1700003600"], "queryType": ["Top"]}
    assert calls[1]["cursor"] == ["next"]
    rows = repo.load_posts()
    assert {row["post_id"] for row in rows} == {"9007199254740993", "2"}
    assert all(row["created_at"] == "2023-11-14T22:13:20+00:00" for row in rows)
    assert all(row["source"] == "x" and row["author_username"] == "example" for row in rows)


def test_command_defaults_to_one_page_and_rejects_legacy_cursor(search):
    replies, calls = search
    args = ["--query", "AI", "--start-time", "1700000000", "--end-time", "1700003600"]
    with pytest.raises(SystemExit):
        main(args + ["--cursor", "old"])
    replies.append(page("1", cursor="more"))
    assert main(args) == 0
    assert len(calls) == 1 and calls[0]["queryType"] == ["Latest"]


@pytest.mark.parametrize("bad_page", [302, 410, 429, {"status": "error"}, page("2", cursor="next")])
def test_failed_second_page_saves_nothing(search, bad_page):
    replies, calls = search
    replies.extend([page("1", cursor="next"), bad_page])
    repo = SocialRepository(InMemoryRecordWriter())
    with pytest.raises(RuntimeError):
        run(BlipbirdProvider(max_pages=3), repo, query="AI", start_time="1700000000", end_time="1700003600")
    assert len(calls) == 2
    assert repo.load_posts() == []


def test_exclusive_end_and_invalid_windows(search):
    replies, calls = search
    replies.append(page("1"))
    provider = BlipbirdProvider()
    with pytest.raises(ValueError):
        provider.fetch_posts("AI", "1700000000", "1700000000")
    with pytest.raises(RuntimeError, match="outside"):
        provider.fetch_posts("AI", "1699999900", "1700000000")
    assert len(calls) == 1


def test_no_fallback_to_x_api_key(monkeypatch):
    monkeypatch.setenv("X_API_KEY", uuid4().hex)
    monkeypatch.delenv("BLIPBIRD_API_KEY", raising=False)
    monkeypatch.setattr("common.config._dotenv_values", lambda: {})
    with pytest.raises(ConfigError, match="BLIPBIRD_API_KEY"):
        BlipbirdProvider()
