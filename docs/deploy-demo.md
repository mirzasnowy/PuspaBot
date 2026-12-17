# Deploying the PuspaBot demo

One container, one FastAPI process, SQLite, HTTPS in front. No
Postgres, no Redis, no separate services. The demo is **BYOK-only**:
there is no model API key on the server, so a public demo never
spends the operator's money. Visitors paste their own key in
Settings; it is stored in the encrypted vault and never shown again.
Without a key, model features stay off with an honest message and
the UI shows labelled example data.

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
platform's TLS). HTTPS is not optional for a public demo: PWA
install, the service worker, and pasting an API key all need it.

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
- **The disk is ephemeral.** SQLite data, showcase visitor accounts, chat
  history, and **BYOK keys visitors saved in the vault are lost on
  every redeploy or restart**. Demo data is resettable by design —
  that is acceptable for a demo, but nobody should treat the demo
  vault as storage for a key they cannot re-paste.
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
| `PUSPA_DEMO_MODE` | `1` | Public Showcase entry without Google OAuth; example data is labelled as simulation. |
| `PUSPA_SERVE_MODE` | `local` | Serve mode (`local` operator surface vs `hosted`). See `docs/serve-modes.md`. |
| `PUSPA_SQLITE_PATH` | `/home/puspa/.puspa/puspa.db` (image default) | SQLite file. Default outside Docker: `~/.puspa/puspa.db`. See `docs/sqlite-backend.md`. |
| `PUSPA_HOME` | `/home/puspa/.puspa` (image default) | Puspa data home (vault, share inbox, …). Mount a volume here to persist. |
| `PUSPA_GOOGLE_CLIENT_ID` / `PUSPA_GOOGLE_CLIENT_SECRET` | unset in demo | Optional Google login. Unset is fine: demo mode is the front door, Google is an extra. |

There is deliberately **no** server-side model key variable. Do not
add one to a public demo.

## Honest demo boundaries

- **Prices and bills in the demo are simulation / fixture data**,
  labelled as such in the UI. The live price engine exists in code
  (`puspa/pricing/`) but is **not proven live** against marketplace
  anti-bot measures yet, and live bill checking needs real customer
  numbers that do not exist yet. Nothing in the demo is live market
  or billing data.
- **No production users.** This is a working demo of a product in
  development, not a launched service.
- **BYOK is pure.** Chat answers come from the visitor's own
  provider key (OpenRouter / OpenAI-compatible base URL + model), or
  not at all. Costs land on the visitor's provider account.
- **Approval gate still applies.** Outbound actions (send, prepare
  payment) stop at an approval card bound to the exact content; the
  spending limit defaults to Rp0, so no money moves in the demo.

## Verify a deployment

```bash
curl -s https://<your-demo-host>/health          # status ok
curl -s https://<your-demo-host>/manifest.json   # PWA manifest
```

Then open the URL in a private/incognito window: you should reach
the demo without a Google account, see the simulation labels, and be
able to paste a BYOK key in Settings and chat with your own model.
