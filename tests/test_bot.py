import json
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import httpx
import openai
import pytest
import requests
import tweepy

import bot
from bot import BotError, NewsArticle, PublishUncertainError
from config import DEFAULT_MODEL, TWITTER_KEYS, Settings

SETTINGS = Settings(openai_key="private-openai-key")
PUBLISH_SETTINGS = Settings(
    api_key="key", api_secret="secret", access_token="token", access_secret="token-secret"
)


def test_configuration_and_environment_precedence():
    settings = Settings.load(
        {"OPENAI_API_KEY": "file-key", "TWITTER_NEWS_APP_PASSWORD": "password"},
        {"OPENAI_API_KEY": "environment-key"},
    )
    assert settings.openai_key == "environment-key"
    assert settings.app_password == "password"
    assert settings.openai_model == DEFAULT_MODEL
    assert settings.missing_twitter_keys == list(TWITTER_KEYS)
    assert "environment-key" not in repr(settings)
    assert "password" not in repr(settings)


def test_openai_key_from_secrets():
    assert Settings.load({"OPENAI_API_KEY": "key"}, {}).openai_key == "key"


@pytest.mark.parametrize(
    "url,expected",
    [
        (None, ""),
        ("javascript:alert(1)", ""),
        ("https://user:secret@example.com", ""),
        ("https://[broken", ""),
        ("https://example.com/story?a=1&b=2", "https://example.com/story?a=1&b=2"),
        ("https://example.com/story?a=1&amp;b=2", "https://example.com/story?a=1&b=2"),
        (
            "https://www.google.com/url?q=https%3A%2F%2Fexample.com%2F%3Fa%3D1%26b%3D2&sa=U",
            "https://example.com/?a=1&b=2",
        ),
    ],
)
def test_url_cleaning(url, expected):
    assert bot.clean_article_url(url) == expected


@pytest.mark.parametrize(
    "text,length",
    [
        ("hello", 5),
        ("界" * 140, 280),
        ("👨‍👩‍👧‍👦", 2),
        ("https://example.com/a/very/long/path", 23),
        ("cafe\u0301", 4),
    ],
)
def test_weighted_length(text, length):
    assert bot.tweet_length(text) == length


@pytest.mark.parametrize("text", ["", "  ", "a" * 281, "界" * 141, "invalid\ufffe"])
def test_invalid_tweet(text):
    with pytest.raises(BotError):
        bot.validate_tweet(text)


def response(content=b"", url="https://example.com/story"):
    return Mock(content=content, url=url, text="<html>Article</html>")


def test_search_filters_bad_results_and_preserves_queries(monkeypatch):
    rss = b"""<rss version="2.0"><channel><title>News</title>
    <item><title>Story</title><link>https://example.com/?a=1&amp;b=2</link><source>Publisher</source></item>
    <item><title>Duplicate</title><link>https://example.com/?a=1&amp;b=2</link></item>
    <item><title>No URL</title></item>
    <item><title>Bad URL</title><link>javascript:alert(1)</link></item>
    </channel></rss>"""
    get = Mock(return_value=response(rss))
    monkeypatch.setattr(bot.requests, "get", get)
    results = bot.search_news("space")
    assert len(results) == 1
    assert results[0].url == "https://example.com/?a=1&b=2"
    assert results[0].headline_only
    assert get.call_args.kwargs["params"]["q"] == "space when:7d"
    assert get.call_args.kwargs["timeout"] == 20


@pytest.mark.parametrize(
    "content,message",
    [
        (b"<html>Blocked</html>", "unreadable"),
        (b'<rss version="2.0"><channel><title>News</title></channel></rss>', "No recent"),
    ],
)
def test_bad_or_empty_feed(monkeypatch, content, message):
    monkeypatch.setattr(bot.requests, "get", Mock(return_value=response(content)))
    with pytest.raises(BotError, match=message):
        bot.search_news("space")


def test_news_network_error_is_actionable(monkeypatch):
    monkeypatch.setattr(bot.requests, "get", Mock(side_effect=requests.Timeout))
    with pytest.raises(BotError, match="paste article text"):
        bot.search_news("space")


def test_extract_full_article(monkeypatch):
    monkeypatch.setattr(bot.requests, "get", Mock(return_value=response()))
    monkeypatch.setattr(bot.trafilatura, "extract", Mock(return_value="Article facts. " * 50))
    article = bot.read_article(NewsArticle("News", "https://example.com", headline_only=True))
    assert not article.headline_only
    assert article.text.startswith("Article facts.")


def test_google_landing_page_is_not_article(monkeypatch):
    monkeypatch.setattr(
        bot,
        "gnewsdecoder",
        Mock(return_value={"success": True, "decoded_url": "https://example.com/story"}),
    )
    monkeypatch.setattr(
        bot.requests, "get", Mock(return_value=response(url="https://news.google.com/articles/id"))
    )
    extract = Mock()
    monkeypatch.setattr(bot.trafilatura, "extract", extract)
    source = NewsArticle("Headline", "https://news.google.com/articles/id", headline_only=True)
    result = bot.read_article(source)
    assert result.headline_only
    assert "Google landing page" in result.unavailable_reason
    extract.assert_not_called()


def test_unreadable_article_falls_back_to_headline(monkeypatch):
    monkeypatch.setattr(bot.requests, "get", Mock(side_effect=requests.Timeout))
    source = NewsArticle("Headline", "https://example.com", headline_only=True)
    result = bot.read_article(source)
    assert result.headline_only
    assert result.url == source.url
    assert "too long" in result.unavailable_reason


def test_try_another_article_before_falling_back(monkeypatch):
    first = NewsArticle("First", "https://example.com/1", headline_only=True)
    second = NewsArticle("Second", "https://example.com/2", headline_only=True)
    readable = NewsArticle("Second", second.url, "Full text")
    monkeypatch.setattr(bot, "search_news", Mock(return_value=[first, second]))
    monkeypatch.setattr(bot.random, "shuffle", lambda items: None)
    reader = Mock(side_effect=[first, readable])
    monkeypatch.setattr(bot, "read_article", reader)
    assert bot.find_article("space") == readable
    assert reader.call_count == 2


def test_pasted_text_skips_search_and_rewrites_oversized_post(monkeypatch):
    search = Mock(side_effect=AssertionError("Should not search"))
    monkeypatch.setattr(bot, "find_article", search)
    generator = Mock(side_effect=["界" * 150, "A short joke."])
    monkeypatch.setattr(bot, "generate_text", generator)
    draft = bot.generate_draft(
        SETTINGS, "Space", "Robot", "Bot", article_text="Real article facts."
    )
    assert draft.tweet == "A short joke.\n\n[-_-] Bot"
    assert bot.tweet_length(draft.tweet) <= 280
    assert "Real article facts." in generator.call_args.args[1]
    assert generator.call_count == 2
    search.assert_not_called()


def test_generated_signature_is_included_in_length(monkeypatch):
    generator = Mock(side_effect=["x" * 280, "Short body"])
    monkeypatch.setattr(bot, "generate_text", generator)
    draft = bot.generate_draft(SETTINGS, "Topic", "Persona", "Bot", article_text="Facts")
    assert draft.tweet == "Short body\n\n[-_-] Bot"
    assert generator.call_count == 2


def test_generation_retries_are_bounded(monkeypatch):
    generator = Mock(return_value="x" * 400)
    monkeypatch.setattr(bot, "generate_text", generator)
    with pytest.raises(BotError, match="oversized"):
        bot.generate_draft(SETTINGS, "Topic", "Persona", "Bot", article_text="Facts")
    assert generator.call_count == 3


@pytest.mark.parametrize(
    "settings,topic,title",
    [(Settings(), "Topic", "Bot"), (SETTINGS, " ", "Bot"), (SETTINGS, "Topic", "界" * 110)],
)
def test_configuration_and_input_validation_before_network(settings, topic, title):
    with pytest.raises(BotError):
        bot.generate_draft(settings, topic, "Persona", title)


def test_comprehensive_commentary_is_separate_from_tweet(monkeypatch):
    monkeypatch.setattr(
        bot, "generate_text", Mock(side_effect=["Short post", "Long commentary " * 100])
    )
    draft = bot.generate_draft(
        SETTINGS, "Topic", "Persona", "Bot", article_text="Facts", comprehensive=True
    )
    assert len(draft.comprehensive) > 280
    assert draft.tweet == "Short post\n\n[-_-] Bot"


def test_openai_client_uses_configured_model_and_closes(monkeypatch):
    factory = MagicMock()
    client = factory.return_value.__enter__.return_value
    client.responses.create.return_value = SimpleNamespace(
        output_text=" Generated text ", status="completed"
    )
    monkeypatch.setattr(bot.openai, "OpenAI", factory)
    settings = Settings(openai_key="private-key", openai_model="custom-model")
    assert bot.generate_text(settings, "prompt") == "Generated text"
    assert client.responses.create.call_args.kwargs["model"] == "custom-model"
    assert client.responses.create.call_args.kwargs["store"] is False
    factory.return_value.__exit__.assert_called_once()


@pytest.mark.parametrize("result", [None, " "])
def test_empty_model_output(monkeypatch, result):
    factory = MagicMock()
    factory.return_value.__enter__.return_value.responses.create.return_value = SimpleNamespace(
        output_text=result, status="completed"
    )
    monkeypatch.setattr(bot.openai, "OpenAI", factory)
    with pytest.raises(BotError, match="no text"):
        bot.generate_text(SETTINGS, "prompt")


def test_model_errors_do_not_expose_secret(monkeypatch):
    monkeypatch.setattr(
        bot.openai, "OpenAI", Mock(side_effect=openai.OpenAIError("private-openai-key"))
    )
    with pytest.raises(BotError) as error:
        bot.generate_text(SETTINGS, "prompt")
    assert "private-openai-key" not in str(error.value)


def test_exhausted_credits_gives_billing_action(monkeypatch):
    error = openai.RateLimitError(
        "private-openai-key",
        response=httpx.Response(
            429, request=httpx.Request("POST", "https://api.openai.com/v1/responses")
        ),
        body={"code": "credit_balance_exhausted", "type": "insufficient_quota"},
    )
    monkeypatch.setattr(bot.openai, "OpenAI", Mock(side_effect=error))
    with pytest.raises(BotError, match="Add credits") as caught:
        bot.generate_text(SETTINGS, "prompt")
    assert "private-openai-key" not in str(caught.value)


@pytest.mark.parametrize(
    "status,message",
    [
        (401, "API key"),
        (403, "permissions"),
        (404, "model is unavailable"),
        (429, "quota or rate limit"),
        (500, "could not generate"),
    ],
)
def test_real_openai_sdk_error_responses(monkeypatch, status, message):
    original_client = openai.OpenAI

    def transport(request):
        return httpx.Response(
            status, json={"error": {"message": "private-openai-key", "type": "test_error"}}
        )

    def factory(**kwargs):
        return original_client(
            **kwargs, http_client=httpx.Client(transport=httpx.MockTransport(transport))
        )

    monkeypatch.setattr(bot.openai, "OpenAI", factory)
    with pytest.raises(BotError, match=message) as error:
        bot.generate_text(SETTINGS, "prompt")
    assert "private-openai-key" not in str(error.value)


@pytest.mark.parametrize("status", ["completed", "incomplete"])
def test_real_openai_sdk_response_parsing(monkeypatch, status):
    original_client = openai.OpenAI
    requests_seen = []

    def transport(request):
        requests_seen.append(json.loads(request.content))
        assert request.url.path == "/v1/responses"
        return httpx.Response(
            200,
            json={
                "id": "resp_test",
                "object": "response",
                "created_at": 0,
                "model": DEFAULT_MODEL,
                "status": status,
                "output": [
                    {
                        "id": "msg_test",
                        "type": "message",
                        "role": "assistant",
                        "status": "completed",
                        "content": [
                            {"type": "output_text", "text": "A short joke.", "annotations": []}
                        ],
                    }
                ],
            },
        )

    def factory(**kwargs):
        return original_client(
            **kwargs, http_client=httpx.Client(transport=httpx.MockTransport(transport))
        )

    monkeypatch.setattr(bot.openai, "OpenAI", factory)
    if status == "completed":
        assert bot.generate_text(SETTINGS, "prompt") == "A short joke."
        assert requests_seen[0]["model"] == DEFAULT_MODEL
        assert requests_seen[0]["store"] is False
    else:
        with pytest.raises(BotError, match="did not finish"):
            bot.generate_text(SETTINGS, "prompt")


def test_publish_uses_exact_reviewed_text_once(monkeypatch):
    client = Mock()
    client.create_tweet.return_value = SimpleNamespace(data={"id": "123"})
    monkeypatch.setattr(bot.tweepy, "Client", Mock(return_value=client))
    assert bot.publish_tweet(PUBLISH_SETTINGS, "Reviewed post") == "123"
    client.create_tweet.assert_called_once_with(text="Reviewed post", user_auth=True)
    client.session.close.assert_called_once()


@pytest.mark.parametrize("settings,text", [(Settings(), "Draft"), (PUBLISH_SETTINGS, "x" * 281)])
def test_no_publish_with_missing_keys_or_invalid_text(monkeypatch, settings, text):
    factory = Mock()
    monkeypatch.setattr(bot.tweepy, "Client", factory)
    with pytest.raises(BotError):
        bot.publish_tweet(settings, text)
    factory.assert_not_called()


@pytest.mark.parametrize(
    "exception,message",
    [
        (tweepy.Unauthorized, "credentials"),
        (tweepy.Forbidden, "write permissions"),
        (tweepy.TooManyRequests, "rate limit"),
    ],
)
def test_publish_provider_errors(monkeypatch, exception, message):
    http_response = Mock(status_code=403, reason="Denied")
    http_response.json.return_value = {"errors": [{"message": "private-key"}]}
    client = Mock()
    client.create_tweet.side_effect = exception(http_response)
    monkeypatch.setattr(bot.tweepy, "Client", Mock(return_value=client))
    with pytest.raises(BotError, match=message) as error:
        bot.publish_tweet(PUBLISH_SETTINGS, "Reviewed post")
    assert "private-key" not in str(error.value)
    client.create_tweet.assert_called_once()


def test_publish_timeout_is_not_retried(monkeypatch):
    client = Mock()
    client.create_tweet.side_effect = requests.Timeout
    monkeypatch.setattr(bot.tweepy, "Client", Mock(return_value=client))
    with pytest.raises(PublishUncertainError):
        bot.publish_tweet(PUBLISH_SETTINGS, "Reviewed post")
    client.create_tweet.assert_called_once()


def test_missing_post_id_is_not_reported_as_success(monkeypatch):
    client = Mock()
    client.create_tweet.return_value = SimpleNamespace(data=None)
    monkeypatch.setattr(bot.tweepy, "Client", Mock(return_value=client))
    with pytest.raises(PublishUncertainError):
        bot.publish_tweet(PUBLISH_SETTINGS, "Reviewed post")
