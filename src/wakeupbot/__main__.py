"""Run WakeUpBot with ``python -m wakeupbot``."""

import logging
import os

from dotenv import load_dotenv
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Welcome a user and explain the starter bot's current scope."""
    if update.message:
        await update.message.reply_text(
            "Hi! I'm WakeUpBot. Wake-up reminders are coming soon. "
            "Use /help to see what I can do right now."
        )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """List commands available in the starter bot."""
    if update.message:
        await update.message.reply_text(
            "Available commands:\n/start — start the bot\n/help — show this help"
        )


def main() -> None:
    """Load configuration and start polling for Telegram updates."""
    load_dotenv()
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit(
            "TELEGRAM_BOT_TOKEN is missing. Copy .env.example to .env and set it."
        )

    logging.basicConfig(
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        level=logging.INFO,
    )

    application = Application.builder().token(token).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()