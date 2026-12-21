"""Opt-in, page-bounded X post search using the TwitterAPI.io-compatible response."""

from __future__ import annotations

import json
import logging
import time
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from common.config import get_env
from data.providers.base import SocialDataProvider
from data.providers.x_provider import _to_unix_seconds


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class BlipbirdProvider(SocialDataProvider):
    source_name = "x"

    def __init__(self, *, max_pages: int = 1) -> None:
        if max_pages < 1:
            raise ValueError("max_pages must be positive")
        self.max_pages = max_pages
        self.api_key = (get_env("BLIPBIRD_API_KEY", required=True) or "").strip()
        if not self.api_key:
            raise ValueError("BLIPBIRD_API_KEY is empty")
        self.opener = build_opener(_NoRedirect())

    def fetch_posts(
        self,
        query: str,
        start_time: str,
        end_time: str,
        *,
        query_type: str = "Latest",
        cursor: str | None = None,
        limit: int | None = None,
        sleep: float = 0,
    ) -> list[dict[str, Any]]:
        if cursor:
            raise ValueError("Start a new search without a previous provider's cursor")
        if not query.strip() or query_type not in ("Latest", "Top") or sleep < 0:
            raise ValueError("Invalid search parameters")
        if limit is not None and limit <= 0:
            return []

        start, end = _to_unix_seconds(start_time), _to_unix_seconds(end_time)
        if start >= end:
            raise ValueError("start_time must precede end_time")
        params = {"query": f"{query} since_time:{start} until_time:{end}", "queryType": query_type}
        posts: dict[str, dict[str, Any]] = {}
        seen: set[str] = set()
        for page in range(self.max_pages):
            if page and sleep:
                time.sleep(sleep)
            data = self._search(params)
            tweets = data.get("tweets")
            if not isinstance(tweets, list) or not isinstance(data.get("has_next_page"), bool):
                raise RuntimeError("Invalid Blipbird search page")
            for tweet in tweets:
                post_id = tweet.get("id") if isinstance(tweet, dict) else None
                if not isinstance(post_id, str) or not post_id.strip():
                    raise RuntimeError("Missing post ID in Blipbird response")
                if not isinstance(tweet.get("text"), str) or not tweet["text"].strip():
                    raise RuntimeError("Missing post text in Blipbird response")
                try:
                    created = parsedate_to_datetime(tweet["createdAt"])
                except (KeyError, TypeError, ValueError, AttributeError) as exc:
                    raise RuntimeError("Invalid post date in Blipbird response") from exc
                if created.tzinfo is None or not start <= created.timestamp() < end:
                    raise RuntimeError("Post outside the requested time window")
                posts.setdefault(
                    post_id, dict(tweet, _ai3_query=query, _ai3_query_type=query_type, _ai3_provider="blipbird")
                )
                if limit is not None and len(posts) >= limit:
                    return list(posts.values())
            if not data["has_next_page"]:
                break
            token = data.get("next_cursor")
            if not tweets or not isinstance(token, str) or not token.strip() or token.strip() in seen:
                raise RuntimeError("Invalid or repeated Blipbird cursor")
            seen.add(token.strip())
            params["cursor"] = token.strip()
        else:
            logging.getLogger(__name__).warning("Blipbird page limit reached. More results are available.")
        return list(posts.values())

    def _search(self, params: dict[str, str]) -> dict[str, Any]:
        request = Request("https://api.blipbird.com/twitter/tweet/advanced_search?" + urlencode(params))
        request.add_unredirected_header("X-API-Key", self.api_key)
        try:
            with self.opener.open(request, timeout=30) as response:
                data = json.load(response)
        except HTTPError as exc:
            raise RuntimeError(f"Blipbird search failed with HTTP {exc.code}") from exc
        except (URLError, TimeoutError, ValueError) as exc:
            raise RuntimeError("Blipbird search failed") from exc
        if not isinstance(data, dict) or data.get("status") != "success":
            raise RuntimeError("Blipbird search did not succeed")
        return data
