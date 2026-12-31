# Deploying on free plans: Vercel + LiveKit Cloud + Neon

The web app (frontend and backend) runs on **Vercel**, the agent on **LiveKit Cloud's agent hosting**, and the database
on **Neon** (added through Vercel's Marketplace). None of these free plans ends after a trial; each has monthly limits
that reset (see [Limits](#limits)). `docker compose up` and the Railway setup in `infra/` keep working as before.

```
 browser ──▶ Vercel project, one domain (vercel.json)
               ├─ /api/*  and  /internal/*  ──▶ backend service   (FastAPI as a Python function)
               └─ everything else           ──▶ frontend service  (the Vite build)
 backend ──▶ Neon Postgres (DATABASE_URL, pooled)         backend ──▶ LiveKit Cloud API (rooms, dispatch, phone)
 agent on LiveKit Cloud ──▶ https://<domain>/internal/*  (INTERNAL_API_TOKEN)
 Vercel Schedule, hourly      ──▶ POST /internal/cron/tick  (CRON_SECRET)
```

What is different on Vercel (all automatic, because Vercel sets `VERCEL=1`):

- **No background loops.** A Vercel instance runs only while it serves requests. The bulk-call queue moves on when a call
  ends, when a run starts or resumes, and while the Bulk Call pop-up checks progress. The missing-summary safety net and
  a catch-all queue step run from the hourly schedule. A database lock keeps two of these from placing a call at once.
- **Profile pictures are stored in the database** (migration 0010), since Vercel servers have no disk of their own.
- **Rate limits use `X-Forwarded-For`**, which Vercel sets to the caller's address and which callers can't fake.
- **Neon URLs work as they are.** `postgresql://...?sslmode=require&channel_binding=require` is converted for asyncpg.
  Through the pooled endpoint (`-pooler` in the host), asyncpg's prepared-statement caches are switched off.

## 0. Tools (once)

```bash
npm i -g vercel && vercel login          # Vercel CLI
brew install livekit-cli && lk cloud auth  # LiveKit CLI, signed in to the LiveKit project the app already uses
brew install libpq                       # pg_dump, pg_restore and psql (add $(brew --prefix libpq)/bin to PATH)
```

## 1. Save the Railway data first (before the trial ends)

In Railway: Postgres service → **Connect** → copy the **public** connection URL. Then:

```bash
pg_dump --no-owner --no-acl --format=custom --file=alex-railway.dump "<Railway public Postgres URL>"
```

The dump holds patients' names, phone numbers and call transcripts: keep it off GitHub and delete it once the move is
done. Profile pictures on Railway's volume are not carried over; people upload theirs again.

## 2. Create the Vercel project and the Neon database

```bash
cd <repo root>      # the folder with vercel.json; do NOT set the Root Directory to frontend/
vercel link         # create a new project
```

In the Vercel dashboard: the project → **Storage** → **Create Database** → **Neon** → pick the region nearest your users
→ connect it to the project (Production). This adds `DATABASE_URL` (pooled) and `DATABASE_URL_UNPOOLED` (direct) to the
project's environment variables. `vercel.json` runs the backend in `sin1` (Singapore), Neon's region nearest India:
if you pick another database region, change `regions` in `vercel.json` to match. From the command line:
`vercel integration add neon --billing-plan free_v3 --meta region=sin1 --meta auth=false -e production`.

## 3. Fill the database

Use the **unpooled** URL for these one-off jobs (dashboard → Storage → Neon → `.env.local` tab, or
`vercel env pull .env.vercel`, a file git ignores).

```bash
pg_restore --no-owner --no-acl --dbname "<DATABASE_URL_UNPOOLED>" alex-railway.dump   # skip when starting fresh
cd backend && DATABASE_URL="<DATABASE_URL_UNPOOLED>" uv run alembic upgrade head      # brings it to 0010
psql "<DATABASE_URL_UNPOOLED>" -c "UPDATE users SET avatar_path = NULL, avatar_updated_at = NULL
                                   WHERE uid NOT IN (SELECT uid FROM user_avatars)"  # pictures left on Railway
```

Run `alembic upgrade head` the same way whenever a change adds a migration: Vercel doesn't run migrations.
`alembic` loads the app's settings, so it also needs the other required variables of step 4 (`INTERNAL_API_TOKEN`,
`AUTH_JWT_SECRET`, `WORKSPACE_COOKIE_SECRET`, `LIVEKIT_*`): run it with your `.env` filled in, or with those exported.

If `alembic` fails with `nodename nor servname provided`, your network's DNS doesn't know the new Neon host yet (some
Indian ISPs' resolvers refuse it for a while). Check with `dig +short @1.1.1.1 <host>`; switching the Mac's DNS to
1.1.1.1 (System Settings → Network → Details → DNS), or waiting, fixes it. Vercel and LiveKit aren't affected.

## 4. Environment variables on Vercel (Production)

Add each with `vercel env add <NAME> production` (it asks for the value, so it stays out of your shell history), or in
**Settings → Environment Variables**. Make secrets with `openssl rand -hex 32`, a different one each.

| Variable | Value |
|---|---|
| `ENV` | `prod` (secure cookies) |
| `APP_ORIGIN` | `https://<project>.vercel.app`, or your own domain |
| `INTERNAL_API_TOKEN`, `WORKSPACE_COOKIE_SECRET`, `AUTH_JWT_SECRET` | secrets (the agent gets the same `INTERNAL_API_TOKEN`) |
| `CRON_SECRET` | a secret; Vercel sends it with the hourly schedule |
| `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | the LiveKit project |
| `AGENT_NAME` | `voice-agent-cloud` (see step 6: not the Railway agent's name) |
| `GEMINI_API_KEY` (and `GEMINI_TEXT_MODEL`, `GEMINI_FALLBACK_MODELS` if you changed them) | Google AI Studio |
| `SIP_OUTBOUND_TRUNK_ID`, `SIP_RINGING_TIMEOUT_SECONDS` | only for real phone calls (the trunk lives in LiveKit, so the same ID) |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | only for Google sign-in; add `https://<domain>/api/v1/auth/google/callback` as a redirect URI |

`DATABASE_URL` comes from the Neon integration. Leave `BACKGROUND_LOOPS` and `TRUST_FORWARDED_FOR` unset.
Don't add Preview variables: preview deployments then stay off the live database.

## 5. Deploy the web app

```bash
vercel deploy --prod
curl -s https://<domain>/api/v1/healthz                                          # {"status":"ok"}
curl -s -o /dev/null -w '%{http_code}\n' -X POST https://<domain>/internal/cron/tick  # 401: the secret is required
```

To deploy on every push instead: **Settings → Git** → connect the GitHub repository, production branch `main`.

## 6. Deploy the agent on LiveKit Cloud

Use a **new agent name** (`voice-agent-cloud`). LiveKit hands each call to any worker registered under the name the
backend asks for, so while the Railway agent (or a local `worker dev`) runs under the old name, a shared name would send
some calls to it, and it would report them to the old backend.

Create `agent/.env.production` (git ignores it, and `lk` doesn't upload it); `LIVEKIT_*` are added by LiveKit itself:

```
AGENT_NAME=voice-agent-cloud
BACKEND_INTERNAL_URL=https://<domain>
INTERNAL_API_TOKEN=<same as on Vercel>
GEMINI_API_KEY=<key>
DEEPGRAM_API_KEY=<key>
```

(plus any other agent settings you changed in `.env`, such as `AGENT_LLM_MODEL` or `TTS_MODEL`). Then:

```bash
cd agent
lk agent create --region ap-south --secrets-file .env.production   # ap-south = Mumbai (us-east, eu-central also exist);
                                                                   # writes livekit.toml, builds agent/Dockerfile, deploys it
lk agent status                                   # wait for it to be running
lk agent logs
```

Commit `agent/livekit.toml` (project subdomain and agent ID, no secrets). Later: `lk agent deploy` after agent changes,
`lk agent update-secrets --secrets-file .env.production` after changing a secret.

## 7. Test the live site

1. Register, log out, log in. In the browser's dev tools the `access_token` cookie is `Secure` and `HttpOnly`.
2. Create the agent and make a browser call: the agent joins (the first call after a quiet spell can take 10–20 s on
   LiveKit's free plan), the transcript shows, and the summary appears on the Call page and the Dashboard.
3. Upload a profile picture and reload: it stays.
4. Bulk Calling with phone calls set up: a CSV with two of your own numbers; Proceed; close the pop-up after the first
   call starts. The second call still starts when the first ends. Try Pause and Resume.
5. In Vercel: project → **Schedules**, `backend-tick` shows successful runs.

## 8. Switch off Railway

When everything above works: delete the Railway services (or let the trial lapse), then delete `alex-railway.dump`.

## Limits

- **Vercel Hobby:** for non-commercial use only. Functions run at most 300 s; request bodies 4.5 MB (the app's CSVs are
  ≤ 1 MB and pictures ≤ 2 MB). Schedules run at most every 15 minutes, up to 15 minutes late. This one runs
  hourly: each run wakes the Neon database, which then stays on for 5 minutes, so every 15 minutes would use about
  60 of Neon's 100 free compute-hours a month, and hourly about 15. Requests already move the bulk-call queue; the
  run is a safety net.
- **LiveKit Cloud Build:** 1,000 agent-session minutes a month (shared by your free projects; then calls are refused
  until the 1st), 5 calls at once, and the agent may sleep when idle, so a call after a quiet spell waits 20–30 s for it (the
  call page says so after 5 s).
  The LiveKit Inference voices (the Hindi ones) have a monthly allowance too. LiveKit Cloud ignores the agent's own
  memory-based load check (`worker_load`; the log says "custom load_fnc is not supported") and balances calls itself.
- **Neon Free:** 0.5–1 GB of storage per project; the database sleeps after 5 idle minutes, so the first request after
  that takes about a second longer.
- These free plans don't include healthcare-data agreements. Check what your patients' data requires before going live.
