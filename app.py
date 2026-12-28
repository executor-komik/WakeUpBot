import os, datetime, threading, asyncio, logging, traceback, secrets, re
import pytz
from google import genai
from supabase import create_client
from flask import Flask, flash, get_flashed_messages, redirect, render_template, request, url_for
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, ContextTypes, filters
from apscheduler.schedulers.background import BackgroundScheduler

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("coach")

TOKEN = os.environ["TELEGRAM_TOKEN"]
GEMINI_KEY = os.environ["GEMINI_API_KEY"]
db = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_KEY"])
IST = pytz.timezone("Asia/Kolkata")
MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")

client = genai.Client(api_key=GEMINI_KEY)
web = Flask(__name__)
web.secret_key = os.environ.get("FLASK_SECRET_KEY") or secrets.token_hex(32)
bot_loop = None
tg_app = None
bot_username = os.environ.get("TELEGRAM_BOT_USERNAME", "").strip().lstrip("@") or None

def all_customers():
    return db.table("customers").select("*").execute().data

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
        customers = all_customers()
        linked_counts = {}
        for customer in customers:
            if customer.get("chat_id") is not None:
                key = str(customer["chat_id"])
                linked_counts[key] = linked_counts.get(key, 0) + 1
        for c in customers:
            if c.get("chat_id") is not None and linked_counts[str(c["chat_id"])] > 1:
                log.warning("skipping reminder for ambiguous shared Telegram account")
                continue
            if c["chat_id"] and not c["skip_today"] and now in c["times"]:
                send_reminder(c)
    except Exception:
        log.error("tick failed: %s", traceback.format_exc())

def reset_day():
    try:
        db.table("customers").update({"skip_today": False}).neq("code", "").execute()
        log.info("daily reset done")
    except Exception:
        log.error("reset failed: %s", traceback.format_exc())

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    log.info("got /start")
    code = context.args[0] if context.args else ""
    rows = db.table("customers").select("*").eq("code", code).execute().data
    if rows:
        c = rows[0]
        chat_id = update.message.chat_id
        if c.get("chat_id") is not None and int(c["chat_id"]) != chat_id:
            await update.message.reply_text("This invite link has already been connected. Please ask for a new link.")
            return
        linked_rows = db.table("customers").select("code").eq("chat_id", chat_id).execute().data
        if any(linked.get("code") != code for linked in linked_rows):
            await update.message.reply_text(
                "This Telegram account is already connected to another reminder plan. "
                "Each person needs to connect from their own Telegram account so replies "
                "and reminders stay with the right person."
            )
            return
        if c.get("chat_id") is None:
            db.table("customers").update({"chat_id": chat_id}).eq("code", code).execute()
        await update.message.reply_text(f"Hi {c['name']}, I'm your coach. I'll check in at your times.")
        return
    await update.message.reply_text("Please use the link your coach gave you.")

async def reply(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.message.chat_id
    text = update.message.text
    log.info("got message from chat %s", chat_id)
    rows = db.table("customers").select("*").eq("chat_id", chat_id).execute().data
    if not rows:
        await update.message.reply_text("Please use the link your coach gave you.")
        return
    if len(rows) > 1:
        await update.message.reply_text(
            "I found more than one reminder plan connected to this Telegram account, "
            "so I can't safely tell whose plan this reply is about. Please contact "
            "your WakeUpBot administrator to fix the account links."
        )
        return
    me = rows[0]
    verdict = await asyncio.to_thread(
        ask_gemini,
        "A person is being reminded about their discipline goal. They replied: "
        f"'{text}'. Do they want NO more reminders for the rest of today "
        "(for example they are fine, done, or asked to skip)? "
        "Answer with exactly one word: SKIP or CONTINUE. If unsure, say CONTINUE."
    )
    skip = "SKIP" in verdict.upper()
    if skip:
        db.table("customers").update({"skip_today": True}).eq("code", me["code"]).execute()
    answer = await asyncio.to_thread(
        ask_gemini,
        f"You are a caring discipline coach. Goal: {me['goal']}. "
        f"They said: '{text}'. Reply in one or two warm, human sentences. "
        + ("Tell them you will not disturb them again today." if skip else "Encourage them.")
    ) or "I'm here with you."
    await update.message.reply_text(answer)

async def on_error(update, context: ContextTypes.DEFAULT_TYPE):
    log.error("telegram handler error: %s", context.error)

@web.route("/")
def home():
    messages = get_flashed_messages()
    state = messages[-1] if messages and isinstance(messages[-1], dict) else {}
    return render_template(
        "signup.html",
        success=state.get("success"),
        errors=state.get("errors", []),
        form_data=state.get("form_data"),
    )

@web.route("/signup", methods=["GET"])
def signup_page():
    return redirect(url_for("home"), code=302)

@web.route("/signup", methods=["POST"])
def signup():
    name = request.form.get("name", "").strip()
    goal = request.form.get("goal", "").strip()
    times = list(dict.fromkeys(request.form.getlist("times")))
    consent = request.form.get("consent") == "yes"

    errors = []
    if not name or len(name) > 80:
        errors.append("Please enter a name (up to 80 characters).")
    if not goal or len(goal) > 300:
        errors.append("Please enter a goal (up to 300 characters).")
    if not 1 <= len(times) <= 5 or any(not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", t) for t in times):
        errors.append("Choose between 1 and 5 valid reminder times.")
    if not consent:
        errors.append("Please confirm that you agree to receive Telegram reminders.")
    if not bot_username:
        errors.append("The Telegram bot is starting up. Please try again in a moment.")
    if request.form.get("website", "").strip():
        errors.append("We couldn't process this signup. Please try again.")

    form_data = {"name": name, "goal": goal, "times": times}
    if errors:
        flash({"errors": errors, "form_data": form_data})
        return redirect(url_for("home"), code=303)

    code = secrets.token_urlsafe(18)
    try:
        db.table("customers").insert({
            "name": name,
            "code": code,
            "goal": goal,
            "times": times,
            "chat_id": None,
            "skip_today": False,
        }).execute()
    except Exception:
        log.exception("signup insert failed")
        flash({
            "errors": ["We couldn't save your signup right now. Please try again shortly."],
            "form_data": form_data,
        })
        return redirect(url_for("home"), code=303)

    flash({
        "success": {
            "name": name,
            "link": f"https://t.me/{bot_username}?start={code}",
            "times": times,
        }
    })
    return redirect(url_for("home"), code=303)

@web.route("/health")
def health():
    return "alive"

def run_bot():
    global bot_loop, tg_app, bot_username
    bot_loop = asyncio.new_event_loop()
    asyncio.set_event_loop(bot_loop)
    tg_app = ApplicationBuilder().token(TOKEN).build()
    tg_app.add_handler(CommandHandler("start", start))
    tg_app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, reply))
    tg_app.add_error_handler(on_error)

    async def runner():
        await tg_app.initialize()
        me = await tg_app.bot.get_me()
        bot_username = me.username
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
