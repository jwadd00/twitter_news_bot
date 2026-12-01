"""Tests must never use local credentials or perform a real network request."""

import httpx
import pytest
import requests

import bot
from config import TWITTER_KEYS


@pytest.fixture(autouse=True)
def isolate_environment(monkeypatch):
    bot.resolve_article_url.cache_clear()
    for name in (
        *TWITTER_KEYS,
        "TWITTER_NEWS_APP_PASSWORD",
        "OPENAI_API_KEY",
        "OPENAI_MODEL",
        "OPENAI_BASE_URL",
        "OPENAI_ORG_ID",
        "OPENAI_PROJECT_ID",
    ):
        monkeypatch.delenv(name, raising=False)

    def no_network(*args, **kwargs):
        raise AssertionError("Unexpected network request in an offline test")

    monkeypatch.setattr(requests.sessions.Session, "request", no_network)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", no_network)
    # AppTest normally reads the user's secrets file. Keep tests independent of it.
    import streamlit as st

    monkeypatch.setattr(type(st.secrets), "to_dict", lambda self: {})
