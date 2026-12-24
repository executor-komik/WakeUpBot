import os, json, datetime, threading, asyncio
import pytz
from google import genai
from flask import Flask
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, ContextTypes, filters
from apscheduler.schedulers.background import BackgroundScheduler

TOKEN = os.environ["TELEGRAM_TOKEN"]
GEMINI_KEY = os.environ["GEMINI_API_KEY"]
IST = pytz.timezone("Asia/Kolkata")
FILE = "customers.json"
MODEL = "gemini-2.5-flash"

client = genai.Client(api_key=GEMINI_KEY)
web = Flask(__name__)
loop = None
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
        print("gemini error", e)
        return ""

def send_reminder(c):
    msg = ask_gemini(
        "Write a short, warm, human message (two sentences) reminding "
        f"{c['name']} of their goal: {c['goal']}. "
        "Sound like a caring coach, not a robot. Ask how they are doing."
    ) or f"Hi {c['name']}, remember your goal: {c['goal']}. How are you doing?"
    asyncio.run_coroutine_threadsafe(
        tg_app.bot.send_message(chat_id=c["chat_id"], text=msg), loop)

def tick():
    now = datetime.datetime.now(IST).strftime("%H:%M")
    for c in load():
        if c["chat_id"] and not c["skip_today"] and now in c["times"]:
            send_reminder(c)

def reset_day():
    data = load()
    for c in data:
        c["skip_today"] = False
    save(data)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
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
    data = load()
    me = next((c for c in data if c["chat_id"] == chat_id), None)
    if not me:
        return
    verdict = ask_gemini(
        "A person is being reminded about their discipline goal. They replied: "
        f"'{text}'. Do they want NO more reminders for the rest of today "
        "(for example they are fine, done, or asked to skip)? "
        "Answer with exactly one word: SKIP or CONTINUE. If unsure, say CONTINUE."
    )
    if "SKIP" in verdict.upper():
        me["skip_today"] = True
        save(data)
    answer = ask_gemini(
        f"You are a caring discipline coach. Goal: {me['goal']}. "
        f"They said: '{text}'. Reply in one or two warm, human sentences. "
        + ("Tell them you will not disturb them again today." if me["skip_today"] else "Encourage them.")
    ) or "I'm here with you."
    await update.message.reply_text(answer)

@web.route("/")
def home():
    return "alive"

def run_web():
    web.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))

async def main():
    global loop, tg_app
    loop = asyncio.get_running_loop()
    tg_app = ApplicationBuilder().token(TOKEN).build()
    tg_app.add_handler(CommandHandler("start", start))
    tg_app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, reply))
    sched = BackgroundScheduler(timezone=IST)
    sched.add_job(tick, "cron", minute="*")
    sched.add_job(reset_day, "cron", hour=0, minute=0)
    sched.start()
    threading.Thread(target=run_web, daemon=True).start()
    await tg_app.initialize()
    await tg_app.start()
    await tg_app.updater.start_polling()
    await asyncio.Event().wait()

if __name__ == "__main__":
    asyncio.run(main())
