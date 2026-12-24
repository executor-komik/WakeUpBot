import os, json, datetime, threading, asyncio, logging, traceback
import pytz
from google import genai
from flask import Flask
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, ContextTypes, filters
from apscheduler.schedulers.background import BackgroundScheduler

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("coach")

TOKEN = os.environ["TELEGRAM_TOKEN"]
GEMINI_KEY = os.environ["GEMINI_API_KEY"]
IST = pytz.timezone("Asia/Kolkata")
FILE = "customers.json"
MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")

client = genai.Client(api_key=GEMINI_KEY)
web = Flask(__name__)
bot_loop = None
tg_app = None

def load():
    with open(FILE) as f:
        return json.load(f)

def save(data):
    with open(FILE, "w") as f:
        json.dump(data, f, indent=2)

def ask_gemini(prompt):
    try:
        r = client.models.generate_content(model=MODEL, contents=prompt)
        return (r.text or "").strip()
    except Exception as e:
        log.error("gemini error: %s", e)
        return ""

def send_reminder(c):
    msg = ask_gemini(
        "Write a short, warm, human message (two sentences) reminding "
        f"{c['name']} of their goal: {c['goal']}. "
        "Sound like a caring coach, not a robot. Ask how they are doing."
    ) or f"Hi {c['name']}, remember your goal: {c['goal']}. How are you doing?"
    if bot_loop is None or tg_app is None:
        log.error("bot not ready, cannot send reminder")
        return
    asyncio.run_coroutine_threadsafe(
        tg_app.bot.send_message(chat_id=c["chat_id"], text=msg), bot_loop)
    log.info("reminder sent to %s", c["name"])

def tick():
    try:
        now = datetime.datetime.now(IST).strftime("%H:%M")
        for c in load():
            if c["chat_id"] and not c["skip_today"] and now in c["times"]:
                send_reminder(c)
    except Exception:
        log.error("tick failed: %s", traceback.format_exc())

def reset_day():
    data = load()
    for c in data:
        c["skip_today"] = False
    save(data)
    log.info("daily reset done")

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    log.info("got /start")
    code = context.args[0] if context.args else ""
    data = load()
    for c in data:
        if c["code"] == code:
            c["chat_id"] = update.message.chat_id
            save(data)
            await update.message.reply_text(f"Hi {c['name']}, I'm your coach. I'll check in at your times.")
            return
    await update.message.reply_text("Please use the link your coach gave you.")

async def reply(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.message.chat_id
    text = update.message.text
    log.info("got message from chat %s: %s", chat_id, text)
    data = load()
    me = next((c for c in data if c["chat_id"] == chat_id), None)
    if not me:
        await update.message.reply_text("Please use the link your coach gave you.")
        return
    verdict = await asyncio.to_thread(
        ask_gemini,
        "A person is being reminded about their discipline goal. They replied: "
        f"'{text}'. Do they want NO more reminders for the rest of today "
        "(for example they are fine, done, or asked to skip)? "
        "Answer with exactly one word: SKIP or CONTINUE. If unsure, say CONTINUE."
    )
    if "SKIP" in verdict.upper():
        me["skip_today"] = True
        save(data)
    answer = await asyncio.to_thread(
        ask_gemini,
        f"You are a caring discipline coach. Goal: {me['goal']}. "
        f"They said: '{text}'. Reply in one or two warm, human sentences. "
        + ("Tell them you will not disturb them again today." if me["skip_today"] else "Encourage them.")
    ) or "I'm here with you."
    await update.message.reply_text(answer)

async def on_error(update, context: ContextTypes.DEFAULT_TYPE):
    log.error("telegram handler error: %s", context.error)

@web.route("/")
def home():
    return "alive"

def run_bot():
    global bot_loop, tg_app
    bot_loop = asyncio.new_event_loop()
    asyncio.set_event_loop(bot_loop)
    tg_app = ApplicationBuilder().token(TOKEN).build()
    tg_app.add_handler(CommandHandler("start", start))
    tg_app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, reply))
    tg_app.add_error_handler(on_error)

    async def runner():
        await tg_app.initialize()
        me = await tg_app.bot.get_me()
        log.info("BOT CONNECTED as @%s", me.username)
        await tg_app.start()
        await tg_app.updater.start_polling(drop_pending_updates=False)
        log.info("BOT POLLING for messages")
        await asyncio.Event().wait()

    try:
        bot_loop.run_until_complete(runner())
    except Exception:
        log.error("BOT CRASHED: %s", traceback.format_exc())

if __name__ == "__main__":
    threading.Thread(target=run_bot, daemon=True).start()
    sched = BackgroundScheduler(timezone=IST)
    sched.add_job(tick, "cron", minute="*")
    sched.add_job(reset_day, "cron", hour=0, minute=0)
    sched.start()
    web.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))