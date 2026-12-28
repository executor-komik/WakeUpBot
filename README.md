# WakeUpBot

WakeUpBot sends supportive Telegram reminders for goals and times people choose.

## Signup flow

- Open the service URL to sign up with a name, goal, and up to five reminder times.
- Times are interpreted as India Standard Time (IST).
- The app saves the reminder plan in Supabase and creates a private Telegram start link.
- The person must open that link and tap **Start** in Telegram before the bot can message them. Telegram bots cannot call phone numbers or start a chat on their own.
- `/health` returns `alive` and can be used by an external uptime monitor. The signup form is served at `/`.

The public form requires the person to confirm that they want Telegram reminders. It does not collect phone numbers. Avoid putting sensitive or highly personal information in goal descriptions.

## Configuration

Set these environment variables in Render:

- `TELEGRAM_TOKEN` — token for the Telegram bot.
- `TELEGRAM_BOT_USERNAME` — public bot username without the `@` (for example, `WakeUpCoachBot`); used to generate signup links immediately.
- `GEMINI_API_KEY` — Gemini API key.
- `GEMINI_MODEL` — optional; defaults to `gemini-3.5-flash-lite`.
- `SUPABASE_URL` — Supabase project URL.
- `SUPABASE_KEY` — server-side key that can access the `customers` table. Keep it secret; never put it in browser code.
- `FLASK_SECRET_KEY` — optional persistent random secret for signed signup-session messages; if omitted, a new one is generated each time the app starts.

The existing `customers` table needs columns compatible with the app: `name` (text), `code` (unique text), `goal` (text), `times` (text array), `chat_id` (nullable bigint), and `skip_today` (boolean). The app uses the Supabase server key, so do not expose that key to customers or commit it to the repository.
