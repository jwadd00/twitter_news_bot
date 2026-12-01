"""Streamlit presentation and per-session draft lifecycle."""

import hashlib
import hmac

import streamlit as st
from streamlit.errors import StreamlitSecretNotFoundError

from bot import (
    BotError,
    PublishUncertainError,
    generate_draft,
    normalize_tweet,
    publish_tweet,
    tweet_length,
    validate_tweet,
)
from config import Settings


def check_password(password: str) -> bool:
    # A changed configured password invalidates an already authenticated session.
    password_hash = hashlib.sha256(password.encode("utf-8")).hexdigest()
    if st.session_state.get("authenticated_password") == password_hash:
        return True

    def authenticate():
        entered = st.session_state.pop("password", "")
        correct = hmac.compare_digest(entered.encode("utf-8"), password.encode("utf-8"))
        st.session_state["password_incorrect"] = not correct
        if correct:
            st.session_state["authenticated_password"] = password_hash

    st.text_input("Password", type="password", key="password", on_change=authenticate)
    if st.session_state.get("password_incorrect"):
        st.error("Password incorrect.")
    return False


def main(default_comprehensive: bool = False):
    st.set_page_config(page_title="News Bot", page_icon="📰")
    st.title("News Bot")
    st.caption("Turn recent news into a witty post. Review and edit it before publishing.")
    try:
        secrets = st.secrets.to_dict()
    except StreamlitSecretNotFoundError:
        secrets = {}
    settings = Settings.load(secrets)
    if not settings.app_password:
        st.info(
            "Set TWITTER_NEWS_APP_PASSWORD in your environment or .streamlit/secrets.toml "
            "to unlock the app. See secrets.example.toml and README.md for setup."
        )
        st.stop()
    if not check_password(settings.app_password):
        st.stop()
    if st.sidebar.button("Log out"):
        st.session_state.clear()
        st.rerun()
    if not settings.openai_key:
        st.warning("Set OPENAI_API_KEY to enable preview generation.")
    if settings.missing_twitter_keys:
        st.info(
            "Preview mode: add X credentials to enable publishing. Missing: "
            + ", ".join(settings.missing_twitter_keys)
        )

    with st.form("generate_form"):
        topic = st.text_input("News topic", max_chars=200)
        persona = st.text_input("Persona", placeholder="A dramatic weather reporter", max_chars=500)
        bot_title = st.text_input("Bot title", placeholder="The Daily Robot", max_chars=100)
        article_text = st.text_area(
            "Article text (optional)",
            help="Paste an article to use it instead of searching the last seven days of news.",
            max_chars=16000,
        )
        comprehensive = st.checkbox("Include comprehensive commentary", value=default_comprehensive)
        generate = st.form_submit_button("Generate Preview", disabled=not settings.openai_key)
    if generate:
        # A failed attempt with new inputs must not leave stale news publishable.
        for key in ("draft", "tweet_text"):
            st.session_state.pop(key, None)
        try:
            with st.spinner("Reading news and writing your preview..."):
                draft = generate_draft(
                    settings,
                    topic,
                    persona,
                    bot_title,
                    article_text=article_text,
                    comprehensive=comprehensive,
                )
            st.session_state["draft"] = draft
            st.session_state["tweet_text"] = draft.tweet
        except BotError as exc:
            st.error(str(exc))

    draft = st.session_state.get("draft")
    if draft is None:
        return
    st.subheader("Source")
    st.write(draft.article.title)
    if draft.article.url:
        st.link_button("Read source article", draft.article.url)
    if draft.article.headline_only:
        st.warning(
            f"{draft.article.unavailable_reason or 'The full article was unavailable.'} "
            "This draft is based only on the headline. Paste article text for more context."
        )
    elif draft.article.text:
        st.caption("This draft uses the article text.")
    if draft.comprehensive:
        with st.expander("Comprehensive commentary", expanded=True):
            st.write(draft.comprehensive)

    st.subheader("Post preview")
    text = st.text_area("Edit post", key="tweet_text", height=160)
    st.caption(f"{tweet_length(text)} / 280 weighted characters, including the signature")
    valid = True
    try:
        text = validate_tweet(text)
    except BotError as exc:
        valid = False
        st.error(str(exc))

    fingerprint = hashlib.sha256(normalize_tweet(text).encode("utf-8")).hexdigest()
    posted = st.session_state.setdefault("posted_tweets", {})
    if fingerprint in posted:
        st.success("This post was published successfully.")
        st.link_button("View post on X", f"https://x.com/i/web/status/{posted[fingerprint]}")
    if st.session_state.get("publish_uncertain"):
        st.warning(
            "The last publishing attempt was not confirmed. Check your X account before trying again."
        )
        if st.button("I checked X; the post was not published"):
            st.session_state.pop("publish_uncertain", None)
            st.rerun()
    disabled = (
        not valid
        or bool(settings.missing_twitter_keys)
        or fingerprint in posted
        or bool(st.session_state.get("publish_uncertain"))
    )
    if st.button("Publish to X", type="primary", disabled=disabled):
        try:
            with st.spinner("Publishing..."):
                post_id = publish_tweet(settings, text)
            posted[fingerprint] = post_id
            st.rerun()
        except PublishUncertainError as exc:
            st.session_state["publish_uncertain"] = True
            st.error(str(exc))
        except BotError as exc:
            st.error(str(exc))
