# WakeUpBot

WakeUpBot sends supportive Telegram reminders for goals and times people choose. Each Telegram account is linked to one customer record, and each customer can configure up to three reminder goals with up to five times per goal.

## Signup flow

- Open the service URL to sign up with a name and one to three reminder goals, each with one to five reminder times (up to 15 scheduled times total).
- Times are interpreted as India Standard Time (IST).
- The app saves the person's reminder plan in one Supabase customer row and creates a private Telegram start link. After the person taps **Start**, the bot sends them a private plan-edit link in the chat.
- The private edit link lets the person update all of their goals and times. Saving replaces that person's `reminders` JSONB array on their existing customer row; it does not create additional rows.
- The person must open that link and tap **Start** in Telegram before the bot can message them. Telegram bots cannot call phone numbers or start a chat on their own.
- `/health` returns `alive` and can be used by an external uptime monitor. The signup form is served at `/`.

The public form requires the person to confirm that they want Telegram reminders. It does not collect phone numbers. Avoid putting sensitive or highly personal information in goal descriptions.

## Configuration

Set these environment variables in Render:

- `TELEGRAM_TOKEN` — token for the Telegram bot.
- `TELEGRAM_BOT_USERNAME` — public bot username without the `@` (for example, `WakeUpCoachBot`); used to generate signup links immediately.
- `PUBLIC_BASE_URL` — public app URL, such as `https://your-service.onrender.com`; required to build private reminder-plan edit links sent by the bot.
- `GEMINI_API_KEY` — Gemini API key.
- `GEMINI_MODEL` — optional; defaults to `gemini-3.5-flash-lite`.
- `SUPABASE_URL` — Supabase project URL.
- `SUPABASE_KEY` — server-side key that can access the `customers` table. Keep it secret; never put it in browser code.
- `FLASK_SECRET_KEY` — optional persistent random secret for signed signup-session messages; if omitted, a new one is generated each time the app starts.

Before deploying the multi-reminder version, run [supabase_migration_multi_reminders.sql](supabase_migration_multi_reminders.sql) once in the Supabase SQL Editor. It adds `reminders` (JSONB) and `manage_token_hash` columns, migrates existing single-goal rows, and adds a unique index for private edit-token hashes. Existing columns are kept: `name` (text), `code` (unique text), `goal` (text), `times` (text array), `chat_id` (nullable bigint), and `skip_today` (boolean). `goal` and `times` mirror the first reminder for backwards compatibility; the scheduler reads the `reminders` array.

Run the Supabase migration before deploying the app, or new signups/edits will fail because the new columns do not exist. The app uses the Supabase server key, so do not expose that key to customers or commit it to the repository. Treat private edit URLs like passwords: anyone who has one can change that customer's reminder plan.
