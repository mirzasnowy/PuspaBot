# PuspaBot: Indonesia's own personal AI agent

<p align="center">
  <img src="docs/assets/puspa-logo.png" alt="Puspa logo" width="180">
</p>

<p align="center"><strong>One personal AI agent, on its own computer, with memory of you. Bring your own model.</strong></p>

Puspa (from Sanskrit *puspa*, "flower") is an Indonesian personal AI agent you run
yourself: a PWA (progressive web app) for chat, tasks, approvals, memory, modules
and more, backed by one FastAPI process and a SQLite database. It builds on the
OpenClaw-compatible skill format (`SKILL.md`, agentskills.io) and adds the
Indonesia layer on top: local services, rupiah-first flows, and security by
design. Telegram and WhatsApp are access channels, not the home.

> **Honest status, up front.** Puspa is a working demo of a product in active
> development — **there are no production users yet** and no paid tier is
> operating. Prices and bills shown in the demo are **labelled simulation /
> fixture data**, not live market data: the live price-comparison engine exists
> in code but is **not yet proven live** against marketplace anti-bot measures,
> and live bill checking still needs real customer numbers. What is real today:
> the PWA, the public simulation showcase, the BYOK vault in your private
> instance, chat against your own model key there,
> approvals, memory, audit ledger, and one-command deploy.

## The model: your own private instance

PuspaBot is a **private, self-hosted PWA**: each user deploys their own
instance, with their own account, data, and encrypted vault, and reaches it
remotely through a VPN, an IP whitelist, or unique auth. Your real BYOK key
and personal chats belong only in your own instance. A paid hosted tier, if
it comes, is a separate deployment with full tenant isolation.

The public deployment is only a **simulation showcase**: visitors enter in
showcase mode (`PUSPA_DEMO_MODE=1`) and see labelled example data. The
showcase backend refuses to store API keys — do not paste a real API key or
personal data into a shared showcase at all. The showcase disk is ephemeral,
so anything saved there disappears on restart.

## Try the showcase / run your own

```bash
docker build -t puspabot-demo .
docker run --rm -p 8000:8000 puspabot-demo
curl -s http://127.0.0.1:8000/health   # {"status":"ok", ...}
```

Deploying to Render's free tier (Blueprint in [`render.yaml`](render.yaml)) and
the honest limits of that tier — idle sleep, ephemeral disk, and a showcase
that refuses BYOK keys outright — are documented in
[`docs/deploy-demo.md`](docs/deploy-demo.md).

## What is in the box

- **PWA with 19 screens in code** (React 19 + Vite): chat, tasks, modules,
  connectors, memory, settings, personas, office, live, replay, artifacts,
  insights, onboarding, mockup, rooms, morning, diagnostics, hub, wiki — plus
  login. The public demo navigation deliberately exposes **5 tabs**; screens
  that have not passed demo acceptance stay hidden rather than half-shown.
  Without a built `apps/pwa/dist`, screens fall back to Jinja templates.
- **Bring your own model (BYOK).** One generic provider factory: OpenRouter,
  OpenAI, Anthropic, Gemini, Azure OpenAI, Groq, DeepSeek, Together,
  Ollama/local, Bedrock, or any OpenAI-compatible base URL. Your key lives in
  your encrypted vault in your own private instance; the agent never sees it
  and the UI never shows it again. BYOK is private-instance only: the public
  showcase refuses API keys and has no server-side key, so model features
  stay honestly off there.
- **SQLite by default.** One file (`~/.puspa/puspa.db`, override with
  `PUSPA_SQLITE_PATH`), WAL mode, migrations applied at start. No Postgres to
  install for the demo or self-hosting; a Postgres backend remains for the
  hosted path. See [`docs/sqlite-backend.md`](docs/sqlite-backend.md).
- **Memory.** Profile, episodic and procedural memory with import/export. The
  slim demo install skips the torch/transformers stack, so embeddings degrade
  to a hash fallback — search still works, `/health` reports the state
  honestly. The full install gets real embeddings.
- **Approvals and audit.** Every outbound action (send a message, prepare a
  payment) stops at an approval card bound to the exact content; change the
  content and the approval is void. The spending limit defaults to **Rp0**.
  Everything is written once to an append-only ledger with a per-task hash
  chain; chat, office, audit, evidence and cost are projections of that log.
- **Custom workflows and modules.** Workflows are assembled from certified
  blocks (check bill, compare prices, watch prices, …), dry-run first, then
  activated with your approval. Modules are declarative manifests checked by a
  manifest gate in code. Built-ins: Compare Prices and Bills — in the demo
  these run on labelled simulation data (see honest status above).
- **Indonesia inside.** QRIS/BI-FAST/virtual-account/e-wallet aware flows in
  safe-pay mode (you approve in your own bank app; the agent never holds money
  or payment credentials), PPOB bills (PLN, PDAM, pulsa, data), prayer times,
  national holidays, local e-commerce and package tracking.

## Security, briefly

Structural, not a prompt filter, because prompt filters can be bypassed:

- **Signed skills + per-skill permission manifests.** Unsigned skills and
  out-of-manifest tools are rejected in code.
- **Permission tokens that only narrow downward** (Ed25519): a subagent never
  holds more than its parent, an agent never more than you granted. Checked in
  code, not by the model.
- **One gate for all outbound actions**, checking token, spending limit
  (default Rp0) and approval rules. Approvals are bound to exact content.
- **Quarantined readers.** Untrusted content (web pages, emails, files,
  listings) is read by tool-less readers whose output is strict JSON marked as
  data. Instructions inside content are data, not orders.
- **Append-only audit ledger** with hash chain, and a **fail-closed sandbox**:
  if the sandbox fails, the agent stops instead of running on the host.
- Attack-path tests live in `tests/test_attacks.py` and `tests/test_access.py`
  (unsigned skill, injection ordering a send/payment, cross-user reads, …).

## Run it locally (slim)

The demo runtime is intentionally small — no torch, no Postgres:

```bash
python3.12 -m venv .venv-demo
.venv-demo/bin/pip install -r requirements-demo.txt
(cd apps/pwa && npm ci && npm run build)   # optional; Jinja fallback without it
PUSPA_DEMO_MODE=1 PUSPA_SERVE_MODE=local \
  .venv-demo/bin/uvicorn puspa.pwa.app:create_app --factory \
  --host 0.0.0.0 --port 8000
```

Open <http://127.0.0.1:8000>. `GET /health` reports status plus embedding and
observability state. For the full dependency stack (real embeddings, price
reader, Postgres) install `requirements.txt` instead and expect a much larger
environment. Environment variables and deploy recipes:
[`docs/deploy-demo.md`](docs/deploy-demo.md).

## Screenshots

![Puspa CLI, dry run: ASCII flower banner, status panel, help, ledger tasks, session cost](docs/assets/cli-dry-run.png)

*CLI dry run: banner, status panel, `/help`, `/tugas` (tasks from the ledger,
hash chain intact), `/biaya` (session cost). No model call, no cost.*

![Puspa CLI, live run: approval panel for sending a PLN bill summary, approved, session cost $0.000542](docs/assets/cli-approval.png)

*CLI live run (Qwen via OpenRouter): approval before sending a bill summary.
Approved by a human, sent to the outbox. Session cost: $0.000542.*

![Puspa landing page, desktop](docs/assets/landing-desktop.png)

![Puspa landing page, mobile](docs/assets/landing-mobile.png)

*Landing page snapshot (Indonesian default, ID/EN switcher). The landing is
being reworked; treat these as a design snapshot, not the current demo UI.*

## Tests

The test suite lives in `tests/` (Python) and `apps/pwa` (vitest). Current
numbers come from CI, not from this README:

Measured 17–18 Dec 2026 on the public showcase commit `bd3e526`: frontend
333/333 tests, backend 122 tests passing with 1 pre-existing failure,
private-instance auth 8/8 tests, live showcase QA 27/27 checks.

## Repository layout

```
puspa/            # one package, one subpackage per domain
  ledger/         # append-only event log, per-task hash chain
  policy/         # permission tokens (Ed25519), signed skills, the single gate
  accounts/       # login, per-device sessions, per-user encrypted vault
  quarantine/     # quarantined reader + prompt-injection scan
  sandbox/        # fail-closed sandbox
  memory/         # profile, episodic, procedural memory + consolidation
  router/         # tiered model router + BYOK provider factory
  connectors/     # Google connectors (Gmail, Drive, Calendar) via OAuth + PKCE
  billing/        # bills, credits, spending limits (demo data is fixture)
  pricing/        # price-comparison engine (not yet proven live)
  workflow/       # custom workflows from certified blocks
  modules/        # custom modules: declarative manifests + manifest gate
  pwa/            # FastAPI app serving the PWA + API (264 routes)
  auth/ backup/ consent/ evidence/ moat/ onboarding/ push/ scheduler/ …
apps/pwa/         # React 19 + Vite PWA, 19 screens (demo shows 5 tabs)
demo/             # BYOK provider factory + mock provider harness
tests/            # Python test suite
docs/             # glossary, contracts, serve modes, SQLite, deploy recipes
Dockerfile        # demo image: Node PWA build + slim Python runtime
render.yaml       # Render Blueprint for the free-tier demo
requirements-demo.txt  # slim pinned demo dependencies
```

Serve modes: one PWA codebase, `local` (operator, full panels) vs `hosted`
(product screens only) — see [`docs/serve-modes.md`](docs/serve-modes.md). The
hosted cloud backend is private and not built yet; today's deployable shape is
the single-container demo above.

## Roadmap

Prove the live price engine end to end (or keep it labelled simulation), live
bill checking once real customer numbers exist, user testing, the always-on
hosted tier, fraud-report network and sold-price ledger (both need real volume
first), and country packs after Indonesia works.

## Docs

- [`docs/deploy-demo.md`](docs/deploy-demo.md) — Docker / Render / slim-venv recipes, env table, honest demo limits
- [`docs/sqlite-backend.md`](docs/sqlite-backend.md) — SQLite backend, DSN resolution, translator
- [`docs/serve-modes.md`](docs/serve-modes.md) — local vs hosted serve modes
- [`docs/GLOSSARY.md`](docs/GLOSSARY.md) — product terms mapped to code names
- [`docs/contracts.md`](docs/contracts.md) — inter-package contracts
- [`docs/reuse.md`](docs/reuse.md) — what was reused, as dependency or pattern, and its license
- [`CONTRIBUTING.md`](CONTRIBUTING.md) — how to contribute, including signing the CLA

## License

Apache-2.0 — see [`LICENSE`](LICENSE). Third-party licenses and attribution
live in [`NOTICE.md`](NOTICE.md).

---

Built by Muhammad Mirza Kurniawan ([@mirzasnowy](https://github.com/mirzasnowy)).
Puspa is the main project: an Indonesian distribution for open-source personal agents.
