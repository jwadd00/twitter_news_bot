"""Regression coverage for Google wrapper links and publisher restrictions."""

from dataclasses import replace
from unittest.mock import Mock

import httpx
import pytest
import requests

import bot
from bot import BotError, NewsArticle

GOOGLE_URL = "https://news.google.com/rss/articles/CBMiTest?oc=5"
PUBLISHER_URL = "https://example.com/science?id=123&edition=us"


def http_response(status=200, text="", url=PUBLISHER_URL):
    response = requests.Response()
    response.status_code = status
    response.url = url
    response.encoding = "utf-8"
    response._content = text.encode("utf-8")
    return response


def test_resolve_wrapper_then_extract_publisher_article(monkeypatch):
    decoder = Mock(return_value={"success": True, "decoded_url": PUBLISHER_URL})
    monkeypatch.setattr(bot, "gnewsdecoder", decoder)
    # Use the real HTML extractor, so this checks the full path through source reading.
    html = """<html><head><title>Robots help at a community garden</title></head><body>
    <nav>Home | Contact | About us</nav><article>
    <h1>Robots help at a community garden</h1>
    <p>The community garden tested three small robots on Tuesday. Volunteers used the
    machines to carry watering cans between vegetable beds. The trial lasted two hours
    and included a demonstration for local residents.</p>
    <p>Garden coordinator Sam Lee said the team would compare water use over the next
    four weeks before deciding whether to continue the project. The robots follow
    marked paths and stop whenever a person steps in front of them.</p>
    <p>The next public demonstration is planned for Saturday morning. Volunteers
    will explain how the trial works and collect feedback from visitors. No decision
    has been made about expanding the program to other gardens.</p>
    </article><footer>Copyright Community News</footer></body></html>"""
    get = Mock(return_value=http_response(text=html))
    monkeypatch.setattr(bot.requests, "get", get)
    result = bot.read_article(NewsArticle("Garden robots", GOOGLE_URL, headline_only=True))
    assert not result.headline_only
    assert result.unavailable_reason == ""
    assert result.url == PUBLISHER_URL
    assert "three small robots" in result.text
    assert len(result.text) > 500
    decoder.assert_called_once_with(GOOGLE_URL, timeout=10)
    get.assert_called_once_with(PUBLISHER_URL, headers=bot.HEADERS, timeout=15)


def test_publisher_url_does_not_need_decoder(monkeypatch):
    decoder = Mock()
    monkeypatch.setattr(bot, "gnewsdecoder", decoder)
    assert bot.resolve_article_url(PUBLISHER_URL) == PUBLISHER_URL
    decoder.assert_not_called()


def test_successful_resolution_is_cached(monkeypatch):
    decoder = Mock(return_value={"success": True, "decoded_url": PUBLISHER_URL})
    monkeypatch.setattr(bot, "gnewsdecoder", decoder)
    assert bot.resolve_article_url(GOOGLE_URL) == PUBLISHER_URL
    assert bot.resolve_article_url(GOOGLE_URL) == PUBLISHER_URL
    decoder.assert_called_once()


def test_failed_resolution_can_be_retried(monkeypatch):
    decoder = Mock(
        side_effect=[
            {"success": False, "message": "Unavailable"},
            {"success": True, "decoded_url": PUBLISHER_URL},
        ]
    )
    monkeypatch.setattr(bot, "gnewsdecoder", decoder)
    with pytest.raises(BotError, match="publisher link"):
        bot.resolve_article_url(GOOGLE_URL)
    assert bot.resolve_article_url(GOOGLE_URL) == PUBLISHER_URL
    assert decoder.call_count == 2


@pytest.mark.parametrize(
    "decoded", ["", "javascript:alert(1)", "https://user:secret@example.com", GOOGLE_URL]
)
def test_unusable_decoded_link_is_not_downloaded(monkeypatch, decoded):
    monkeypatch.setattr(
        bot, "gnewsdecoder", Mock(return_value={"success": True, "decoded_url": decoded})
    )
    get = Mock()
    monkeypatch.setattr(bot.requests, "get", get)
    result = bot.read_article(NewsArticle("Headline", GOOGLE_URL))
    assert result.headline_only
    assert "publisher link" in result.unavailable_reason
    get.assert_not_called()


def test_decoder_timeout_is_reported(monkeypatch):
    monkeypatch.setattr(bot, "gnewsdecoder", Mock(side_effect=httpx.ReadTimeout("Timeout")))
    result = bot.read_article(NewsArticle("Headline", GOOGLE_URL))
    assert result.headline_only
    assert "could not be resolved" in result.unavailable_reason


@pytest.mark.parametrize("status", [401, 402, 403, 404, 429, 500])
def test_publisher_error_preserves_resolved_url_and_reason(monkeypatch, status):
    monkeypatch.setattr(
        bot, "gnewsdecoder", Mock(return_value={"success": True, "decoded_url": PUBLISHER_URL})
    )
    monkeypatch.setattr(bot.requests, "get", Mock(return_value=http_response(status)))
    result = bot.read_article(NewsArticle("Headline", GOOGLE_URL))
    assert result.headline_only
    assert result.url == PUBLISHER_URL
    assert str(status) in result.unavailable_reason
    assert result.text == ""


def test_empty_extraction_reports_different_reason(monkeypatch):
    monkeypatch.setattr(bot.requests, "get", Mock(return_value=http_response(text="<html></html>")))
    result = bot.read_article(NewsArticle("Headline", PUBLISHER_URL))
    assert result.headline_only
    assert "No readable article text" in result.unavailable_reason


def test_try_different_publisher_after_restricted_article(monkeypatch):
    candidates = [
        NewsArticle("Restricted", "https://example.com/1", source="Publisher A"),
        NewsArticle("Same publisher", "https://example.com/2", source="Publisher A"),
        NewsArticle("Readable", "https://example.org/1", source="Publisher B"),
    ]
    monkeypatch.setattr(bot, "search_news", Mock(return_value=candidates))
    monkeypatch.setattr(bot.random, "shuffle", lambda items: None)
    reader = Mock(
        side_effect=[
            replace(candidates[0], headline_only=True, unavailable_reason="HTTP 402"),
            replace(candidates[2], text="Readable article text", headline_only=False),
        ]
    )
    monkeypatch.setattr(bot, "read_article", reader)
    result = bot.find_article("news")
    assert not result.headline_only
    assert reader.call_args_list[1].args[0] == candidates[2]


def test_exhausted_candidates_preserve_first_failure_and_bound_attempts(monkeypatch):
    candidates = [NewsArticle(f"Headline {i}", f"https://example.com/{i}") for i in range(8)]
    monkeypatch.setattr(bot, "search_news", Mock(return_value=candidates))
    monkeypatch.setattr(bot.random, "shuffle", lambda items: None)
    reader = Mock(
        side_effect=lambda item: replace(
            item, url=item.url + "?resolved=1", headline_only=True, unavailable_reason="HTTP 403"
        )
    )
    monkeypatch.setattr(bot, "read_article", reader)
    result = bot.find_article("news")
    assert result.title == "Headline 0"
    assert result.url.endswith("?resolved=1")
    assert result.unavailable_reason == "HTTP 403"
    assert reader.call_count == bot.MAX_ARTICLE_ATTEMPTS
