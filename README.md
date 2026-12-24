# WakeUpBot

A Telegram bot starter for wake-up reminders. The initial setup provides a
working bot shell; alarm and scheduling behavior will be added once specified.

## Requirements

- Python 3.10 or newer
- A Telegram bot token from [@BotFather](https://t.me/BotFather)

## Local setup

1. Create and activate a virtual environment.
2. Install the project: `python3 -m pip install -e .`
3. Copy `.env.example` to `.env` and set `TELEGRAM_BOT_TOKEN`.
4. Start the bot: `python3 -m wakeupbot`

The starter responds to `/start` and `/help` using long polling. Keep `.env`
private; it is excluded from Git.

## Project structure

- `src/wakeupbot/` — bot application
- `.env.example` — required environment variable template
- `pyproject.toml` — package metadata and dependencies
