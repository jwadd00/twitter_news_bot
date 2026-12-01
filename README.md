# News Bot

A password-protected Streamlit app that finds recent news, writes a witty OpenAI
preview in a chosen persona, and publishes the reviewed post to X when you click
**Publish to X**. Preview generation does not require X credentials.

## Setup

Use Python 3.12 (recommended). From the project directory on Windows:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
New-Item -ItemType Directory -Force .streamlit
Copy-Item secrets.example.toml .streamlit/secrets.toml
```

If `.venv` already exists, use it and skip the first command. Edit
`.streamlit/secrets.toml` and set `TWITTER_NEWS_APP_PASSWORD` and `OPENAI_API_KEY`.
The example contains empty credentials; no default password is enabled. Keep
your real secrets in the ignored `.streamlit` directory. Do not overwrite an
existing secrets file when upgrading.

On macOS/Linux, create the environment with `python3 -m venv .venv`, use
`.venv/bin/python` for commands, and copy the example with `mkdir -p .streamlit`
and `cp secrets.example.toml .streamlit/secrets.toml`.

Launch:

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py --server.address 127.0.0.1
```

Open the local URL printed by Streamlit and enter your app password. For a
deployment, configure these same secrets in your hosting provider. The app shows
setup instructions if the password is missing, rather than allowing public access.

## Configuration

All settings can be supplied as environment variables or root-level Streamlit
secrets. The settings loader uses nonempty environment variables first. Streamlit
also promotes root-level secrets into the environment, so configure each setting
in one place to avoid ambiguity. `.env` files are not loaded automatically.

| Setting | Purpose |
| --- | --- |
| `TWITTER_NEWS_APP_PASSWORD` | Required to unlock the app |
| `OPENAI_API_KEY` | Required for generation |
| `OPENAI_MODEL` | Responses API model ID; defaults to `gpt-5.4-mini` |
| `TWITTER_API_KEY` | X consumer API key, required only for publishing |
| `TWITTER_API_KEY_SECRET` | X consumer API secret |
| `TWITTER_APP_ACCESS_TOKEN` | X user access token |
| `TWITTER_APP_ACCESS_TOKEN_SECRET` | X user access-token secret |

Use an X developer app with write permissions and user-context access tokens.
After changing app permissions, regenerate the tokens if required. Your account
must have API access and sufficient quota. The OpenAI API key needs access to the
selected model and available API credits; see the [OpenAI quickstart](https://developers.openai.com/api/docs/quickstart).
Generation uses the Responses API with response storage disabled (`store=False`).

For an existing installation, add `OPENAI_API_KEY` and optionally `OPENAI_MODEL`,
then reinstall `requirements.txt`. Gemini settings are no longer used. Keep your
existing app password and X credentials.

If OpenAI reports `credit_balance_exhausted` or `insufficient_quota`, add API
credits to the key's project or use a funded key. Retrying without changing that
account state will not fix generation. Authentication and model-access errors
also appear as specific messages in the app, without displaying your credentials.

## Use

1. Enter a topic, persona/style, and bot title.
2. Optionally paste article text to skip news search. Otherwise, the app searches
   Google News RSS for the last seven days and tries up to five articles, preferring
   different publishers. Encoded Google News links are resolved to the original
   publisher URLs before article extraction.
3. Click **Generate Preview**. If none of those articles can be read, the app
   labels the result as based only on the headline and explains why its source
   could not be read (for example, publisher access restrictions or a timeout).
   Paste the article for a draft based on its full text. At most 16,000 characters
   of article text are sent to OpenAI.

   Link resolution uses [googlenewsdecoder](https://github.com/SSujitX/google-news-url-decoder).
   Successfully resolved links are cached in memory. Google's decoding endpoint
   is unofficial and may change or rate-limit requests; publisher paywalls and
   access restrictions are not bypassed.
4. Review the source and edit the post. Its signature is included in X's
   280-weighted-character limit, including URL and emoji rules. Oversized generated
   drafts are rewritten up to twice; edited drafts must pass validation to publish.
5. Click **Publish to X**. A successful response displays a link to the post and
   disables publishing the same text again within that session. If the outcome is
   uncertain, check your X account before unlocking a retry. No automatic posting
   or background scheduler runs.

Select **Include comprehensive commentary** for a longer source-based summary
alongside the short post. `app2.py` remains supported and enables this option by
default. Both entry points use the same OpenAI integration; no Gemini key or
LangChain installation is needed.

Drafts and duplicate protection are stored in Streamlit session state, not a
database. They reset when the session ends or you log out. Review your account
before retrying a post after a lost connection or a fresh session.

## Development and verification

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m pip check
```

The test suite exercises authentication, configuration, feed parsing, article
fallback, OpenAI errors, weighted lengths, and the preview/edit/publish lifecycle
in both entry points using Streamlit AppTest. It uses fake credentials and mocked
external services and never publishes a real post. Live generation and publishing
must be checked with your own configured accounts.

`config.py` loads settings, `bot.py` handles external services and validation,
and `ui.py` owns authentication and session state. Network calls happen only after
an explicit action. Secrets are never printed by the test suite.

The app uses the [OpenAI Responses API](https://developers.openai.com/api/reference/resources/responses/methods/create)
and the Python twitter-text parser for [X's character rules](https://docs.x.com/fundamentals/counting-characters).
The parser currently needs `pkg_resources`, so `setuptools` is constrained below
81 until that upstream dependency is modernized.
