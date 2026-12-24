import os, json, datetime
import pytz
import google.generativeai as genai
from flask import Flask
from telegram import Bot, Update
from telegram.ext import Updater, CommandHandler, MessageHandler, Filters
from apscheduler.schedulers.background import BackgroundScheduler

TOKEN = os.environ["TELEGRAM_TOKEN"]
GEMINI_KEY = os.environ["GEMINI_API_KEY"]
IST = pytz.timezone("Asia/Kolkata")
FILE = "customers.json"

genai.configure(api_key=GEMINI_KEY)
model = genai.GenerativeModel("gemini-1.5-flash")
bot = Bot(TOKEN)
app = Flask(__name__)

def load():
    with open(FILE) as f:
        return json.load(f)

def save(data):
    with open(FILE, "w") as f:
        json.dump(data, f, indent=2)

def ask_gemini(prompt):
    try:
        return model.generate_content(prompt).text.strip()
    except Exception:
        return ""

def send_reminder(customer):
    msg = ask_gemini(
        "Write a short, warm, human message (two sentences, no emojis overload) "
        f"reminding {customer['name']} of their goal: {customer['goal']}. "
        "Sound like a caring coach, not a robot. Ask how they are doing."
    ) or f"Hi {customer['name']}, remember your goal: {customer['goal']}. How are you doing?"
    bot.send_message(chat_id=customer["chat_id"], text=msg)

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

def start(update: Update, context):
    code = context.args[0] if context.args else ""
    data = load()
    for c in data:
        if c["code"] == code:
            c["chat_id"] = update.message.chat_id
            save(data)
            update.message.reply_text(f"Hi {c['name']}, I'm your coach. I'll check in at your times.")
            return
    update.message.reply_text("Please use the link your coach gave you.")

def reply(update: Update, context):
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
    update.message.reply_text(answer)

@app.route("/")
def home():
    return "alive"

if __name__ == "__main__":
    sched = BackgroundScheduler(timezone=IST)
    sched.add_job(tick, "cron", minute="*")
    sched.add_job(reset_day, "cron", hour=0, minute=0)
    sched.start()
    updater = Updater(TOKEN, use_context=True)
    updater.dispatcher.add_handler(CommandHandler("start", start, pass_args=True))
    updater.dispatcher.add_handler(MessageHandler(Filters.text & ~Filters.command, reply))
    updater.start_polling()
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))
