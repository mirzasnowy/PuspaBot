# Deploying the PuspaBot demo

One container, one FastAPI process, SQLite, HTTPS in front. No
Postgres, no Redis, no separate services. The public deployment is
a shared **simulation showcase only**: there is no model API key on
the server, so it never spends the operator's money, and the
showcase backend **refuses to store or test BYOK keys** — never
paste a real API key or personal data into it. Chat answers with
labelled simulation flows, not a real model. Real BYOK keys and
private chat belong only in each user's own private instance (see
"Private instance" below); a paid hosted tier is a separate
deployment with full tenant isolation.

## Option A — Docker, one command (local or any VPS)

```bash
docker build -t puspabot-demo .
docker run --rm -p 8000:8000 puspabot-demo
```

Then open <http://127.0.0.1:8000> and verify:

```bash
curl -s http://127.0.0.1:8000/health
# {"status":"ok", ...}  (embedding state is reported honestly;
#  the slim image has no torch, so embeddings use the hash fallback)
```

The image is multi-stage: Node builds the React PWA
(`apps/pwa` → `dist`), then `python:3.12-slim` installs only
[`requirements-demo.txt`](../requirements-demo.txt) and copies
`puspa/`, `demo/`, and the built `apps/pwa/dist`. It runs as a
non-root user with a `HEALTHCHECK` on `/health`.

To keep data across restarts, mount a volume on the data directory:

```bash
docker run -d -p 8000:8000 -v puspa-data:/home/puspa/.puspa puspabot-demo
```

For a public deployment put HTTPS in front (Caddy, Traefik, or your
platform's TLS). HTTPS is not optional for a public showcase: PWA
install and the service worker need it. (Pasting an API key is not
a showcase flow at all — that happens only in a private instance,
which also needs HTTPS.)

## Option B — Render (free tier)

[`render.yaml`](../render.yaml) is a Render Blueprint: one Docker web
service, free plan, Singapore region, `healthCheckPath: /health`,
`PUSPA_DEMO_MODE=1`, `PUSPA_SERVE_MODE=local`. In the Render
dashboard: **New → Blueprint**, point it at this repo, apply. Render
assigns `$PORT`; the image's start command honours it
(`uvicorn ... --port ${PORT:-8000}`).

### Honest free-tier limits

- **It sleeps when idle.** The first request after a sleep pays a
  cold start (tens of seconds). This is a demo, not production.
- **The disk is ephemeral.** Chat history, showcase visitor
  accounts, and sessions survive restart/redeploy only when
  `DATABASE_URL` points at an external Postgres (declared
  `sync: false` in `render.yaml`; set the value in the Render
  dashboard, never commit it). `puspa.db.resolve_dsn` resolves
  `DATABASE_URL` before the image SQLite default, so the external
  database wins. Without it, everything falls back to SQLite on
  the ephemeral disk and is lost on every redeploy or restart.
  No BYOK keys are stored here in the first place: saving and
  test-connection are refused in showcase mode.
- **Slim image, degraded embeddings.** No torch/transformers in the
  demo image; memory search falls back to hash embeddings and
  `/health` reports the embedding state instead of hiding it.

If the demo outgrows this, the upgrade path is a paid instance with
a persistent disk mounted at `/home/puspa/.puspa`, or any small VPS
running the same Docker image behind HTTPS.

## Option C — No Docker, slim venv (local dev)

```bash
python3.12 -m venv .venv-demo
.venv-demo/bin/pip install -r requirements-demo.txt
(cd apps/pwa && npm ci && npm run build)   # optional; without dist, Jinja fallback
PUSPA_DEMO_MODE=1 PUSPA_SERVE_MODE=local \
  .venv-demo/bin/uvicorn puspa.pwa.app:create_app --factory \
  --host 0.0.0.0 --port 8000
curl -s http://127.0.0.1:8000/health
```

## Environment variables

| Variable | Demo value | Meaning |
| --- | --- | --- |
| `PORT` | assigned by host, else `8000` | Port uvicorn binds. Render sets this; the start command must honour it. |
| `PUSPA_DEMO_MODE` | `1` | Public showcase entry without Google OAuth. A guest BYOK key is session-only in server memory (2 hours, cleared on logout) unless the operator opts into persistent storage below. |
| `PUSPA_VAULT_MASTER_KEY` | unset in showcase | Not set by `render.yaml`. A private/hosted instance must set a strong random base64url 32-byte value so its vault can store BYOK keys persistently (encrypted, per user, read-back verified on save). |
| `PUSPA_PERSISTENT_BYOK` | unset | Operator opt-in for the showcase only: store each guest's BYOK key encrypted in the vault so it survives restart. Only honest with `PUSPA_VAULT_MASTER_KEY` set AND a persistent database (`DATABASE_URL`/`PUSPA_DSN` or a persistent volume); startup logs a warning otherwise. Default off = session-only keys. |
| `PUSPA_SERVE_MODE` | `local` | Serve mode (`local` operator surface vs `hosted`). See `docs/serve-modes.md`. |
| `DATABASE_URL` | unset (set in dashboard) | External Postgres DSN. When set, chat history, accounts, and sessions live there and survive restart/redeploy; it wins over the SQLite default. Unset/empty falls back to ephemeral SQLite. |
| `PUSPA_DB_SCHEMA` | unset | Optional Postgres schema name, to share one external database between deployments without mixing tables. |
| `PUSPA_SQLITE_PATH` | `/home/puspa/.puspa/puspa.db` (image default) | SQLite file (fallback when no `DATABASE_URL`). Default outside Docker: `~/.puspa/puspa.db`. See `docs/sqlite-backend.md`. |
| `PUSPA_HOME` | `/home/puspa/.puspa` (image default) | Puspa data home (vault, share inbox, …). Mount a volume here to persist. |
| `PUSPA_GOOGLE_CLIENT_ID` / `PUSPA_GOOGLE_CLIENT_SECRET` | unset in demo | Optional Google login. Unset is fine: demo mode is the front door, Google is an extra. |
| `PUSPA_ALLOW_REGISTRATION` | unset | Private instance only: `1` re-opens password registration after the first owner exists. Default is bootstrap-owner-only. |
| `PUSPA_AUTH_RATE_LIMIT` | `10` | Private password login/register attempts per IP per minute. |
| `PUSPA_TRUST_PROXY` | unset (trust) | Set `0` when a private instance is exposed directly with no proxy stripping `X-Forwarded-For`, so rate limits use the connection IP. |

There is deliberately **no** server-side model key variable and no
vault master key in the showcase blueprint. Do not add either to a
public showcase.

## Honest demo boundaries

- **Prices and bills in the demo are simulation / fixture data**,
  labelled as such in the UI. The live price engine exists in code
  (`puspa/pricing/`) but is **not proven live** against marketplace
  anti-bot measures yet, and live bill checking needs real customer
  numbers that do not exist yet. Nothing in the demo is live market
  or billing data.
- **No production users.** This is a working demo of a product in
  development, not a launched service.
- **BYOK: session-only in the showcase, persistent vault in
  private.** A guest key lives only in server memory for that
  session (never in the database, never shown again, cleared on
  logout) unless the operator sets `PUSPA_PERSISTENT_BYOK=1` with a
  vault master key and a persistent database. In a private
  instance the key is stored encrypted in that instance's per-user
  vault and survives restart; costs land on the owner's provider
  account. The save response says which happened
  (`session_only`/`persistent`), and the UI copy matches it.
- **Approval cards execute after Approve, never after Reject.**
  Approve claims the card atomically and runs the safe action
  (memory recall, reading your own generated file, preparing an
  email draft); the final status is honest — `completed`,
  `approved` (draft ready, not sent), or `failed` with the reason.
  Payment has no execution path from chat and the spending limit
  defaults to Rp0, so no money moves.

## Verify a deployment

```bash
curl -s https://<your-demo-host>/health          # status ok
curl -s https://<your-demo-host>/manifest.json   # PWA manifest
```

Then open the URL in a private/incognito window: you should reach
the showcase without a Google account and see the simulation
labels. Confirm the BYOK refusal without pasting any real key:

```bash
curl -s https://<your-demo-host>/api/demo/status
# "deployment_mode":"showcase", "byok_storage_enabled":false,
# "password_auth_enabled":false
```

## Private instance (your own, not the showcase)

Run the same image with demo mode explicitly off — the image
defaults to `PUSPA_DEMO_MODE=1`, so pass `-e PUSPA_DEMO_MODE=0`
(keep `PUSPA_SERVE_MODE=local`, mount a persistent volume, put
HTTPS in front, and set a strong `PUSPA_VAULT_MASTER_KEY`).
That is the private instance: register the first owner with
`POST /api/auth/register` `{email, password}` (Argon2id-hashed,
httpOnly session cookie), then log in with `POST /api/auth/login`.
Registration closes once an owner exists unless
`PUSPA_ALLOW_REGISTRATION=1`. Password auth is refused in showcase
and hosted modes, and BYOK keys are only stored/used outside the
showcase — never paste a real key into a shared showcase.
