import os, datetime, threading, asyncio, logging, traceback, secrets, re, hashlib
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
MAX_REMINDERS = 3
MAX_TIMES_PER_REMINDER = 5

def all_customers():
    return db.table("customers").select("*").execute().data

def reminder_items(customer):
    items = customer.get("reminders")
    if isinstance(items, list) and items:
        return items
    if customer.get("goal"):
        return [{"goal": customer["goal"], "times": customer.get("times") or []}]
    return []

def parse_reminder_form(form):
    reminders = []
    errors = []
    for key in form.keys():
        match = re.fullmatch(r"(?:goal|times)_(\d+)", key)
        if match and int(match.group(1)) >= MAX_REMINDERS:
            errors.append(f"You can add up to {MAX_REMINDERS} reminders.")
            break
    for index in range(MAX_REMINDERS):
        goal = form.get(f"goal_{index}", "").strip()
        raw_times = form.getlist(f"times_{index}")
        times = list(dict.fromkeys(time.strip() for time in raw_times if time.strip()))
        if not goal and not times:
            continue
        if not goal:
            errors.append(f"Add a description for reminder {index + 1}.")
        elif len(goal) > 300:
            errors.append(f"Reminder {index + 1} must be 300 characters or fewer.")
        if not 1 <= len(times) <= MAX_TIMES_PER_REMINDER:
            errors.append(f"Choose between 1 and {MAX_TIMES_PER_REMINDER} times for reminder {index + 1}.")
        elif any(not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", time) for time in times):
            errors.append(f"Reminder {index + 1} has an invalid time.")
        if goal or times:
            reminders.append({"id": secrets.token_hex(8), "goal": goal, "times": times})

    if not reminders:
        errors.append("Add at least one reminder to your plan.")
    return reminders, errors

def manage_token_hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()

def ask_gemini(prompt):
    try:
        r = client.models.generate_content(model=MODEL, contents=prompt)
        return (r.text or "").strip()
    except Exception as e:
        log.error("gemini error: %s", e)
        return ""

def send_reminder(c, goal):
    msg = ask_gemini(
        "Write a short, warm, human message (two sentences) reminding "
        f"{c['name']} of their goal: {goal}. "
        "Sound like a caring coach, not a robot. Ask how they are doing."
    ) or f"Hi {c['name']}, remember your goal: {goal}. How are you doing?"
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
            if c.get("chat_id") and not c.get("skip_today", False):
                for reminder in reminder_items(c):
                    if now in reminder.get("times", []):
                        send_reminder(c, reminder["goal"])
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
        public_base_url = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
        if not public_base_url:
            await update.message.reply_text(
                f"Hi {c['name']}, your reminders are connected. The plan editor is not configured yet; "
                "please contact the WakeUpBot administrator if you need to change your schedule."
            )
            return
        token = secrets.token_urlsafe(32)
        db.table("customers").update({
            "manage_token_hash": manage_token_hash(token)
        }).eq("code", code).execute()
        manage_url = f"{public_base_url}/manage/{token}"
        message = (
            f"Hi {c['name']}, I'm your coach. I'll check in at the times you chose. "
            f"Save this private link to edit your reminder plan anytime: {manage_url}"
        )
        await update.message.reply_text(message)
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
    goals = "; ".join(item["goal"] for item in reminder_items(me)) or "their personal goals"
    verdict = await asyncio.to_thread(
        ask_gemini,
        "A person is being reminded about these personal goals: "
        f"{goals}. They replied: "
        f"'{text}'. Do they want NO more reminders for the rest of today "
        "(for example they are fine, done, or asked to skip)? "
        "Answer with exactly one word: SKIP or CONTINUE. If unsure, say CONTINUE."
    )
    skip = "SKIP" in verdict.upper()
    if skip:
        db.table("customers").update({"skip_today": True}).eq("code", me["code"]).execute()
    answer = await asyncio.to_thread(
        ask_gemini,
        f"You are a caring discipline coach. Their goals are: {goals}. "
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
    form_data = state.get("form_data") or {
        "name": "",
        "reminders": [{"goal": "", "times": ["08:00"]}],
    }
    return render_template(
        "signup.html",
        success=state.get("success"),
        errors=state.get("errors", []),
        form_data=form_data,
        reminders=form_data.get("reminders") or [{"goal": "", "times": ["08:00"]}],
        is_manage=False,
        form_action=url_for("signup"),
    )

@web.route("/signup", methods=["GET"])
def signup_page():
    return redirect(url_for("home"), code=302)

@web.route("/signup", methods=["POST"])
def signup():
    name = request.form.get("name", "").strip()
    reminders, errors = parse_reminder_form(request.form)
    consent = request.form.get("consent") == "yes"

    if not name or len(name) > 80:
        errors.append("Please enter a name (up to 80 characters).")
    if not consent:
        errors.append("Please confirm that you agree to receive Telegram reminders.")
    if not bot_username:
        errors.append("The Telegram bot is starting up. Please try again in a moment.")
    if not os.environ.get("PUBLIC_BASE_URL", "").strip():
        errors.append("Reminder plan editing is not configured yet. Please try again later.")
    if request.form.get("website", "").strip():
        errors.append("We couldn't process this signup. Please try again.")

    form_data = {"name": name, "reminders": reminders}
    if errors:
        flash({"errors": errors, "form_data": form_data})
        return redirect(url_for("home"), code=303)

    code = secrets.token_urlsafe(18)
    try:
        db.table("customers").insert({
            "name": name,
            "code": code,
            "goal": reminders[0]["goal"],
            "times": reminders[0]["times"],
            "reminders": reminders,
            "chat_id": None,
            "skip_today": False,
        }).execute()
    except Exception:
        log.exception("signup insert failed")
        flash({
            "errors": ["We couldn't save your plan right now. Please check the database migration is applied, then try again."],
            "form_data": form_data,
        })
        return redirect(url_for("home"), code=303)

    flash({
        "success": {
            "name": name,
            "link": f"https://t.me/{bot_username}?start={code}",
            "reminders": reminders,
        }
    })
    return redirect(url_for("home"), code=303)

@web.route("/manage/<token>", methods=["GET", "POST"])
def manage(token):
    token_hash = manage_token_hash(token)
    rows = db.table("customers").select("*").eq("manage_token_hash", token_hash).execute().data
    if not rows:
        return render_template("manage_not_found.html"), 404
    customer = rows[0]

    if request.method == "POST":
        reminders, errors = parse_reminder_form(request.form)
        if request.form.get("website", "").strip():
            errors.append("We couldn't process this update. Please try again.")
        if errors:
            flash({"errors": errors, "reminders": reminders})
            return redirect(url_for("manage", token=token), code=303)
        try:
            first = reminders[0]
            db.table("customers").update({
                "reminders": reminders,
                "goal": first["goal"],
                "times": first["times"],
            }).eq("code", customer["code"]).execute()
        except Exception:
            log.exception("reminder plan update failed")
            flash({
                "errors": ["We couldn't save your changes. Please try again shortly."],
                "reminders": reminders,
            })
            return redirect(url_for("manage", token=token), code=303)
        flash({"saved": True})
        return redirect(url_for("manage", token=token), code=303)

    messages = get_flashed_messages()
    state = messages[-1] if messages and isinstance(messages[-1], dict) else {}
    reminders = state.get("reminders") or reminder_items(customer)
    if not reminders:
        reminders = [{"goal": "", "times": ["08:00"]}]
    return render_template(
        "signup.html",
        success=None,
        errors=state.get("errors", []),
        saved=state.get("saved", False),
        form_data={"name": customer["name"], "reminders": reminders},
        reminders=reminders,
        is_manage=True,
        form_action=url_for("manage", token=token),
    )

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
