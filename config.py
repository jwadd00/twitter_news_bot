"""Configuration shared by both Streamlit entry points."""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field

DEFAULT_MODEL = "gpt-5.4-mini"
TWITTER_KEYS = (
    "TWITTER_API_KEY",
    "TWITTER_API_KEY_SECRET",
    "TWITTER_APP_ACCESS_TOKEN",
    "TWITTER_APP_ACCESS_TOKEN_SECRET",
)


@dataclass(frozen=True)
class Settings:
    app_password: str = field(default="", repr=False)
    openai_key: str = field(default="", repr=False)
    openai_model: str = DEFAULT_MODEL
    api_key: str = field(default="", repr=False)
    api_secret: str = field(default="", repr=False)
    access_token: str = field(default="", repr=False)
    access_secret: str = field(default="", repr=False)

    @property
    def missing_twitter_keys(self) -> list[str]:
        values = (self.api_key, self.api_secret, self.access_token, self.access_secret)
        return [key for key, value in zip(TWITTER_KEYS, values) if not value]

    @classmethod
    def load(
        cls,
        secrets: Mapping[str, object] | None = None,
        environ: Mapping[str, str] | None = None,
    ) -> "Settings":
        secrets = {} if secrets is None else secrets
        environ = os.environ if environ is None else environ

        def get(*names: str, default: str = "") -> str:
            # Environment variables override the secrets file, including aliases.
            for source in (environ, secrets):
                for name in names:
                    value = source.get(name)
                    if isinstance(value, str) and value.strip():
                        return value
            return default

        return cls(
            app_password=get("TWITTER_NEWS_APP_PASSWORD"),
            openai_key=get("OPENAI_API_KEY").strip(),
            openai_model=get("OPENAI_MODEL", default=DEFAULT_MODEL).strip(),
            api_key=get(TWITTER_KEYS[0]).strip(),
            api_secret=get(TWITTER_KEYS[1]).strip(),
            access_token=get(TWITTER_KEYS[2]).strip(),
            access_secret=get(TWITTER_KEYS[3]).strip(),
        )
