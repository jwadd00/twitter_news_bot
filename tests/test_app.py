"""Exercise real Streamlit reruns without calling OpenAI or publishing to X."""

from pathlib import Path
from unittest.mock import Mock

import pytest
from streamlit.testing.v1 import AppTest

import ui
from bot import BotError, Draft, NewsArticle, PublishUncertainError
from config import TWITTER_KEYS

ROOT = Path(__file__).resolve().parents[1]
DRAFT = Draft("The robot read the news. It needs coffee.\n\n[-_-] Bot", NewsArticle("News"))


def button(app, label):
    return next(item for item in app.button if item.label == label)


def login(monkeypatch, filename="app.py", twitter=False):
    monkeypatch.setenv("TWITTER_NEWS_APP_PASSWORD", "test-password")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    if twitter:
        for name in TWITTER_KEYS:
            monkeypatch.setenv(name, "test-value")
    app = AppTest.from_file(str(ROOT / filename), default_timeout=10).run()
    app.text_input(key="password").input("test-password").run()
    assert not app.exception
    return app


def generate(app):
    app.text_input[0].input("Space")
    app.text_input[1].input("Robot")
    app.text_input[2].input("Bot")
    button(app, "Generate Preview").click().run()
    assert not app.exception


@pytest.mark.parametrize("filename", ["app.py", "app2.py"])
def test_missing_configuration_is_setup_screen(filename):
    app = AppTest.from_file(str(ROOT / filename)).run()
    assert not app.exception
    assert "TWITTER_NEWS_APP_PASSWORD" in app.info[0].value
    assert not app.text_input


def test_wrong_password_does_not_unlock(monkeypatch):
    monkeypatch.setenv("TWITTER_NEWS_APP_PASSWORD", "correct")
    app = AppTest.from_file(str(ROOT / "app.py")).run()
    app.text_input(key="password").input("wrong").run()
    assert not app.exception
    assert app.error[0].value == "Password incorrect."
    assert not app.button


def test_unicode_password_and_logout(monkeypatch):
    monkeypatch.setenv("TWITTER_NEWS_APP_PASSWORD", "sécure🔐")
    app = AppTest.from_file(str(ROOT / "app.py")).run()
    app.text_input(key="password").input("sécure🔐").run()
    assert not app.exception
    button(app, "Log out").click().run()
    assert app.text_input(key="password").value == ""
    assert "authenticated_password" not in app.session_state


def test_changed_password_relocks_session(monkeypatch):
    app = login(monkeypatch)
    monkeypatch.setenv("TWITTER_NEWS_APP_PASSWORD", "new-password")
    app.run()
    assert app.text_input(key="password")
    assert not app.button


@pytest.mark.parametrize("filename,comprehensive", [("app.py", False), ("app2.py", True)])
def test_preview_survives_reruns_without_x_credentials(monkeypatch, filename, comprehensive):
    generator = Mock(return_value=DRAFT)
    publisher = Mock()
    monkeypatch.setattr(ui, "generate_draft", generator)
    monkeypatch.setattr(ui, "publish_tweet", publisher)
    app = login(monkeypatch, filename)
    assert app.checkbox[0].value is comprehensive
    generate(app)
    assert app.text_area(key="tweet_text").value == DRAFT.tweet
    assert button(app, "Publish to X").disabled
    app.run()
    assert app.text_area(key="tweet_text").value == DRAFT.tweet
    generator.assert_called_once()
    publisher.assert_not_called()


@pytest.mark.parametrize("filename", ["app.py", "app2.py"])
def test_edit_and_publish_on_separate_rerun_only_once(monkeypatch, filename):
    monkeypatch.setattr(ui, "generate_draft", Mock(return_value=DRAFT))
    publisher = Mock(return_value="12345")
    monkeypatch.setattr(ui, "publish_tweet", publisher)
    app = login(monkeypatch, filename, twitter=True)
    generate(app)
    publisher.assert_not_called()
    app.text_area(key="tweet_text").input("Edited preview").run()
    button(app, "Publish to X").click().run()
    assert not app.exception
    assert publisher.call_args.args[1] == "Edited preview"
    assert app.success
    assert button(app, "Publish to X").disabled
    app.run()
    publisher.assert_called_once()


def test_invalid_edit_disables_publishing(monkeypatch):
    monkeypatch.setattr(ui, "generate_draft", Mock(return_value=DRAFT))
    publisher = Mock()
    monkeypatch.setattr(ui, "publish_tweet", publisher)
    app = login(monkeypatch, twitter=True)
    generate(app)
    app.text_area(key="tweet_text").input("界" * 141).run()
    assert button(app, "Publish to X").disabled
    assert "282" in app.error[0].value
    publisher.assert_not_called()


def test_failed_generation_clears_previous_draft(monkeypatch):
    generator = Mock(side_effect=[DRAFT, BotError("No recent articles found.")])
    monkeypatch.setattr(ui, "generate_draft", generator)
    app = login(monkeypatch)
    generate(app)
    generate(app)
    assert "No recent articles" in app.error[0].value
    assert "draft" not in app.session_state
    assert not any(item.label == "Publish to X" for item in app.button)


def test_unconfirmed_publish_requires_check_before_retry(monkeypatch):
    monkeypatch.setattr(ui, "generate_draft", Mock(return_value=DRAFT))
    publisher = Mock(side_effect=PublishUncertainError("Check X first."))
    monkeypatch.setattr(ui, "publish_tweet", publisher)
    app = login(monkeypatch, twitter=True)
    generate(app)
    button(app, "Publish to X").click().run()
    app.run()
    assert not app.exception
    assert button(app, "Publish to X").disabled
    publisher.assert_called_once()
    button(app, "I checked X; the post was not published").click().run()
    assert not button(app, "Publish to X").disabled


def test_missing_openai_key_disables_generation(monkeypatch):
    app = login(monkeypatch)
    monkeypatch.delenv("OPENAI_API_KEY")
    app.run()
    assert not app.exception
    assert button(app, "Generate Preview").disabled


@pytest.mark.parametrize("headline_only", [True, False])
def test_source_reading_status_is_visible(monkeypatch, headline_only):
    article = NewsArticle(
        "Headline",
        "https://example.com/story",
        text="" if headline_only else "Extracted source text",
        headline_only=headline_only,
        unavailable_reason="The publisher restricted access (HTTP 402)." if headline_only else "",
    )
    monkeypatch.setattr(ui, "generate_draft", Mock(return_value=Draft("Short post", article)))
    app = login(monkeypatch)
    generate(app)
    if headline_only:
        assert any("HTTP 402" in item.value for item in app.warning)
    else:
        assert not app.warning
        assert any("uses the article text" in item.value for item in app.caption)
