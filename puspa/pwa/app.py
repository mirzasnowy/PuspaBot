"""PWA Puspa — 19 layar: 7 dari revisi 7, ditambah Insights dan
Onboarding (G28), Persona, Artefak, Ruang, Hub skill (COW-03),
dan Wiki (COW-06: wiki pengetahuan yang dikurasi otomatis).

Stack (keputusan 1, diperbarui G1): FastAPI + TypeScript SPA
(React 19 + Vite, `apps/pwa/`, dibangun ke `apps/pwa/dist`) + service
worker. Kalau `dist` belum dibangun, layar jatuh kembali ke template
Jinja lama. Kontrak API: `docs/openapi-pwa.yaml`. Update live lewat
SSE dari proyeksi Buku Kerja, tanpa WebSocket di MVP. Layar: Chat,
Tugas, Modul, Konektor, Memori, Pengaturan, Kantor, Insights,
Onboarding, Ruang, Hub, Wiki. (Revisi 7 membatasi PWA pada 7 layar,
tetapi perintah kematangan Nero mewajibkan Insights dan Onboarding;
batas itu sudah tidak berlaku lagi.)

Login: Google (keputusan 16, fondasi Fase 1 `puspa.auth`); sesi
cookie httpOnly via `puspa.accounts.ports`. Di tes, `create_app`
menerima `test_user_id` (seam tes saja; di produksi None dan cookie wajib).
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import time
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Annotated
from urllib.parse import urlparse

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader

from puspa.db import Error as _db_Error
from puspa.db import resolve_dsn as _resolve_dsn
from puspa.i18n.server_lines import render as render_server_line
from puspa.pwa.app_shell import SCREENS, context_screen
from puspa.pwa.app_shell import register_routes as _register_shell_routes
from puspa.pwa.app_shell import valid_email as _valid_email

# PWA asset locations (queue item 1.1, Nov 2026): the Jinja templates
# and static files ship INSIDE the `puspa` package
# (`puspa/pwa/templates/`, `puspa/pwa/static/`), resolved relative to
# this file, so they survive in an installed wheel. They used to be
# resolved from the repo root (`apps/pwa/templates|static`), which the
# wheel never carried, so an installed `puspa web` could not render
# any screen. The editable source of truth stays `apps/pwa/`; the
# shipped copies are kept byte-identical by
# tests/test_packaging_pwa.py, which fails on any drift.
# The React build (`apps/pwa/dist/`) is NOT shipped: it is a
# gitignored `npm run build` artifact, rebuilt at deploy time, and
# every screen falls back to its Jinja template when it is absent.
_PACKAGE_DIR = Path(__file__).resolve().parent
TEMPLATE_DIR = _PACKAGE_DIR / "templates"
STATIC_DIR = _PACKAGE_DIR / "static"
BASE_DIR = Path(__file__).resolve().parent.parent.parent
DIST_DIR = BASE_DIR / "apps" / "pwa" / "dist"
BOOTSTRAP_MARKER = "<!--PUSPA_BOOTSTRAP-->"


#: Hard request-body ceiling for every route (32 MiB).
MAX_REQUEST_BODY_BYTES = 32 * 1024 * 1024


class _BodyCapMiddleware:
    """Pure-ASGI body cap that counts streamed bytes, not headers.

    The old check trusted ``Content-Length`` only, so a chunked
    33 MiB body (no length header) was read in full. This reads the
    body chunk by chunk before routing, aborting with 413 the
    moment the running total passes the cap, then replays the
    buffered body downstream. Memory is therefore bounded by the
    cap regardless of transfer encoding.
    """

    def __init__(self, app, max_bytes=MAX_REQUEST_BODY_BYTES):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or scope.get("method") not in (
            "POST",
            "PUT",
            "PATCH",
            "DELETE",
        ):
            await self.app(scope, receive, send)
            return
        chunks: list[bytes] = []
        total = 0
        while True:
            message = await receive()
            if message.get("type") == "http.disconnect":
                return
            if message.get("type") != "http.request":
                continue
            chunk = message.get("body") or b""
            total += len(chunk)
            if total > self.max_bytes:
                body = json.dumps({"error": "Ukuran permintaan melebihi batas 32 MB."}).encode()
                await send(
                    {
                        "type": "http.response.start",
                        "status": 413,
                        "headers": [
                            (b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode()),
                        ],
                    }
                )
                await send({"type": "http.response.body", "body": body})
                return
            chunks.append(chunk)
            if not message.get("more_body"):
                break
        buffered = b"".join(chunks)
        sent = False

        async def replay():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": buffered, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)


def _jinja(template_dir=None):
    return Environment(loader=FileSystemLoader(str(template_dir or TEMPLATE_DIR)), autoescape=True)


def create_app(
    *,
    dsn=None,
    test_user_id=None,
    template_dir=None,
    draft_sender=None,
    embedder=None,
    embedding_environment=None,
    transcriber=None,
    ocr_engine=None,
    share_inbox_dir=None,
    # P-07: morning summary test seams (same pattern as the
    # transcriber above): a ``user_id -> GoogleConnector`` factory
    # and an httpx client for the public prayer/holiday sources.
    morning_connector_factory=None,
    morning_http_client=None,
    # V2-30: voice seams (same pattern as the transcriber above):
    # an httpx client for BYOK ASR/TTS endpoints and a connect
    # callable for the Edge TTS WebSocket, so tests can inject
    # fakes and no real network is needed.
    voice_http_client=None,
    voice_edge_connect=None,
    # COW-19: multimodal seams (same pattern as the voice seams
    # above): httpx clients for the routed vision and image
    # endpoints, so tests can inject fakes and no real network
    # is needed. None means each call builds its own client.
    vision_http_client=None,
    image_http_client=None,
    # Switchable personas: the Puspa home holding the persona
    # files (same test seam pattern as the transcriber above).
    # None means the switcher resolves the user's real home.
    persona_home=None,
    # COW-10: Google login seam (same pattern as the voice seams
    # above): an httpx client for the token + JWKS endpoints, so
    # tests can inject a fake and no real Google is needed. None
    # means each call builds its own client.
    google_http_client=None,
) -> FastAPI:
    """Bangun aplikasi FastAPI PWA."""
    # Docs/OpenAPI bawaan FastAPI dimatikan di semua mode (temuan live
    # 18 Dec 2026: /docs /redoc /openapi.json terbuka tanpa auth di
    # showcase). Kontrak API ada di docs/openapi-pwa.yaml di repo.
    app = FastAPI(title="Puspa", docs_url=None, redoc_url=None, openapi_url=None)
    jinja = _jinja(template_dir)
    app.state.dsn = _resolve_dsn(dsn)
    app.state.test_user_id = test_user_id
    app.state.persona_home = persona_home
    app.state.google_http_client = google_http_client
    # COW-10: one-time desktop login codes: code -> (user_id,
    # expires_at). Minted by the Google callback for a desktop
    # login, consumed once by POST /api/desktop/session.
    # Anotasi tipe tidak bisa ditulis pada atribut non-self
    # (app.state.*), jadi tipenya dicatat di variabel lokal dulu.
    desktop_codes: dict[str, tuple[str, float]] = {}
    app.state.desktop_codes = desktop_codes
    chat_state: dict[str, list[dict]] = defaultdict(list)
    app.state.chat = chat_state
    app.state.event = []
    app.state.approval = {}
    # API key demo hanya di memori server selama sesi, tidak ke DB.
    app.state.session_byok_keys = {}
    # -- Demo production-ready (17 Des 2026): guest entry satu klik,
    # chat persisten + BYOK, replay berlabel, audit per user. Semua
    # perilaku demo hanya aktif dengan PUSPA_DEMO_MODE=1; tanpa env
    # itu jalur lama tidak berubah (kecuali riwayat chat yang kini
    # persisten dan balasan model yang kini benar-benar dipanggil).
    from puspa.pwa import demo_backend

    app.state.demo_mode = demo_backend.demo_mode_enabled()
    demo_user_ids: set[str] = set()
    app.state.demo_user_ids = demo_user_ids
    non_demo_user_ids: set[str] = set()
    app.state.non_demo_user_ids = non_demo_user_ids
    app.state.chat_store = demo_backend.ChatStore(app.state.dsn)
    app.state.approval_store = demo_backend.ApprovalStore(app.state.dsn)
    app.state.generated_file_store = demo_backend.GeneratedFileStore(app.state.dsn)
    app.state.demo_rate_limiter = demo_backend.RateLimiter(
        int(os.environ.get("PUSPA_DEMO_RATE_LIMIT", "10"))
    )
    app.state.chat_rate_limiter = demo_backend.RateLimiter(
        int(os.environ.get("PUSPA_CHAT_RATE_LIMIT", "60"))
    )
    # Login/register password instance privat: batas per IP supaya
    # tebakan password online tidak bebas (Argon2 saja tidak cukup).
    app.state.auth_rate_limiter = demo_backend.RateLimiter(
        int(os.environ.get("PUSPA_AUTH_RATE_LIMIT", "10"))
    )
    app.state.auth_schema_ready = False
    import threading as _threading

    app.state.auth_register_lock = _threading.Lock()
    app.state.demo_schema_error = None
    if app.state.demo_mode:
        # Server demo fresh (HOME kosong) harus bisa melayani stranger
        # tanpa langkah manual: migrasi penuh + tabel demo, idempoten.
        try:
            from puspa.migrations import apply_migrations

            apply_migrations(app.state.dsn)
            demo_backend.ensure_demo_schema(app.state.dsn)
        except Exception as exc:  # permukaan lewat /api/demo/status
            app.state.demo_schema_error = f"{type(exc).__name__}: {exc}"
    # E-10: approval-fatigue signal (plan 6.3). The tracker records
    # when a card is first shown (tasks screen) and when the user
    # decides (api_approval below); the unread rate is served at
    # GET /api/approvals/fatigue. It only measures, never blocks.
    from puspa.policy.approval_cards import ApprovalFatigueTracker

    app.state.fatigue_tracker = ApprovalFatigueTracker()
    app.state.time_onboarding = []
    # B13: delivery channel for approved draft sends. Unset by
    # default: until a channel (Telegram / WhatsApp / email) is
    # wired in, approved sends are refused with 501 and nothing
    # is claimed as sent (see puspa/pwa/drafts_api.py).
    app.state.draft_sender = draft_sender
    # P-03: voice messages. The transcriber seam (puspa.voice) is
    # injected here so tests can pass a test double; the default is
    # the stub transcriber — no real speech engine is chosen until
    # the 50-recording WER measurement exists (plan 12.4). V2-30:
    # when no transcriber is injected, each upload resolves the
    # user's own ASR choice from Settings instead
    # (puspa.pwa.voice_api); ``transcriber_explicit`` records
    # which case this app is in.
    from puspa.voice.transcriber import resolve_transcriber

    app.state.transcriber_explicit = transcriber is not None
    app.state.transcriber = transcriber or resolve_transcriber("stub")
    app.state.voice_http_client = voice_http_client
    app.state.voice_edge_connect = voice_edge_connect
    # Pending voice transcripts awaiting user confirmation (keyed by
    # pending id; unconfirmed transcripts are not messages).
    app.state.voice_pending = {}
    # Receipt photos (plan section 12.5). The OCR seam
    # (puspa.receipts) is injected here so tests can pass a test
    # double; the default is the stub engine — no real OCR engine
    # is chosen until the 20-photo accuracy measurement exists.
    from puspa.receipts.ocr import resolve_ocr_engine

    app.state.ocr_engine = ocr_engine or resolve_ocr_engine("stub")
    # P-07: morning summary test seams (see the create_app
    # signature): injected Google connector factory + HTTP client
    # for the public prayer/holiday sources; None means "build the
    # real ones per request".
    app.state.morning_connector_factory = morning_connector_factory
    app.state.morning_http_client = morning_http_client
    # Pending receipt drafts awaiting user confirmation (keyed by
    # pending id; unconfirmed drafts are not expenses).
    app.state.receipt_pending = {}
    # Confirmed expenses per user (in-memory; no expense table
    # yet — see puspa.pwa.receipt_api).
    app.state.receipt_expenses = {}

    # -- G31: serve modes (local operator vs hosted) ---------------------
    # One web codebase, two serve modes (decision locked by Nero, see
    # docs/modes-decision.md). The mode is resolved once at startup
    # from PUSPA_SERVE_MODE / PUSPA_SERVE_MODE_FILE; an explicitly
    # invalid value raises ServeModeError here, so the server refuses
    # to start rather than serve the wrong surface. Unset means
    # "local": the operator owns the machine, so the operator surface
    # is the safe default.
    from puspa.hosting.pairing import PairingStore
    from puspa.policy.gateway import DEFAULT_POLICY_DATA, Gateway
    from puspa.pwa.serve_modes import GatewayDecisionLog, resolve_serve_mode

    serve_mode = resolve_serve_mode()
    app.state.serve_mode = serve_mode.value
    # Startup fail-fast konfigurasi mode (DeploymentMode satu
    # sumber kebenaran): showcase + seam matikan-guard-SSRF =
    # menolak start. Private/hosted tanpa vault key = error jelas
    # di log operator saat startup (dan menolak start bila
    # PUSPA_REQUIRE_VAULT_KEY=1), bukan error bocor saat simpan.
    # Showcase tanpa vault key boleh jalan: key ditolak di sana.
    from puspa.pwa.deployment_mode import startup_config_problems
    from puspa.pwa.model_settings import vault_ready as _vault_ready_at_startup

    app.state.config_problems = startup_config_problems(
        demo_mode=app.state.demo_mode,
        serve_mode=app.state.serve_mode,
        vault_ready=_vault_ready_at_startup(),
    )
    if app.state.config_problems:
        import logging

        _startup_log = logging.getLogger("puspa.pwa.startup")
        for _problem in app.state.config_problems:
            _startup_log.error("Konfigurasi mode: %s", _problem)
        _fatal = any(p.startswith("FATAL:") for p in app.state.config_problems)
        _require_vault = os.environ.get("PUSPA_REQUIRE_VAULT_KEY", "").strip().lower() in (
            "1",
            "true",
            "yes",
            "on",
        )
        if _fatal or _require_vault:
            raise RuntimeError(
                "Konfigurasi mode tidak konsisten, server menolak start: "
                + " ".join(app.state.config_problems)
            )
    app.state.pairing_store = PairingStore()
    app.state.gateway_log = GatewayDecisionLog()

    # Gateway decisions are audited into the decision log (the
    # panel's "last decision") and mirrored into the app event log
    # (the panel's live log lines), so both panels read live state.
    def _gateway_audit(record):
        app.state.gateway_log.record(record)
        app.state.event.append(
            {
                "type": "gateway_decision",
                "task_id": "",
                "agent_id": "puspa",
                "content": app.state.gateway_log.last() or {},
                "created_at": time.time(),
            }
        )

    app.state.gateway = Gateway.start(DEFAULT_POLICY_DATA, audit=_gateway_audit)
    # -- end G31 ---------------------------------------------------------

    # -- E-14: embedding health at startup (plan 7.4) ------------------
    # The startup embedder is decided once, without loading a model:
    # the cheap probe says whether the real model cache is present,
    # and only then is the real embedder constructed (its model
    # still loads lazily on first use). In production with only the
    # hash stand-in, the strict policy refuses to start here
    # (EmbeddingStartupRefused propagates); the default degraded
    # policy starts degraded instead, and the state is recorded in
    # the ledger once so it is visible there too. A ledger failure
    # never blocks serving the app (same pattern as the Puspa-agent
    # ensure step in need_user below).
    from puspa.memory.embeddings import FastEmbedEmbedding, HashEmbedding
    from puspa.retrieval.embedding_health import (
        detect_available_embedder_kind,
        evaluate_startup,
        record_degraded_to_ledger,
    )

    embedding_env = embedding_environment or os.environ.get("PUSPA_ENV", "development")
    embedding_policy = os.environ.get("PUSPA_EMBEDDING_PRODUCTION_POLICY", "degraded")
    fell_back = False
    if embedder is None:
        if detect_available_embedder_kind() == "fastembed":
            embedder = FastEmbedEmbedding()
        else:
            embedder = HashEmbedding()
            fell_back = True
    embedding_health = evaluate_startup(
        embedder,
        environment=embedding_env,
        production_policy=embedding_policy,
        fell_back=fell_back,
    )
    app.state.embedding_health = embedding_health.to_dict()
    app.state.embedding_status = embedding_health.status
    if embedding_health.is_degraded:
        try:
            from puspa.ledger import Ledger

            record_degraded_to_ledger(Ledger(app.state.dsn), embedding_health)
        except Exception:
            pass
    # -- end E-14 --------------------------------------------------------

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    if (DIST_DIR / "assets").exists():
        app.mount("/assets", StaticFiles(directory=str(DIST_DIR / "assets")), name="assets")

    def user(request: Request):
        if app.state.test_user_id:
            return app.state.test_user_id
        token = request.cookies.get("puspa_sesi")
        if not token:
            return None
        try:
            from puspa.accounts.ports import validate_session

            user_id = validate_session(token, dsn=app.state.dsn)
        except Exception:
            return None
        if _session_expired(token, user_id):
            # Sesi kedaluwarsa dicabut server-side, bukan hanya
            # cookie yang habis: token lama tidak bisa dipakai lagi.
            with contextlib.suppress(Exception):
                from puspa.accounts.ports import revoke_session

                revoke_session(token, dsn=app.state.dsn)
            return None
        return user_id

    def _session_expired(token: str, user_id) -> bool:
        """Umur sesi maksimum dari ``sessions.created_at``.

        Default 30 hari (cookie login Google), 7 hari untuk user
        demo (cookie demo). Bisa diatur operator lewat
        PUSPA_SESSION_MAX_AGE_DAYS. Gagal membaca baris sesi =
        tidak kedaluwarsa di sini (validate_session sudah
        membuktikan token sah); jangan kunci user keluar karena
        error baca sesaat."""
        try:
            import hashlib
            from datetime import UTC, datetime

            from puspa.accounts.ports import _connect

            with _connect(app.state.dsn) as conn, conn.cursor() as cur:
                cur.execute(
                    "SELECT created_at FROM sessions WHERE token_hash = %s",
                    (hashlib.sha256(token.encode()).hexdigest(),),
                )
                row = cur.fetchone()
            if not row or row[0] is None:
                return False
            created = row[0]
            if isinstance(created, str):
                created = datetime.fromisoformat(created)
            if created.tzinfo is None:
                created = created.replace(tzinfo=UTC)
            try:
                max_days = float(os.environ.get("PUSPA_SESSION_MAX_AGE_DAYS", "30"))
            except ValueError:
                max_days = 30.0
            if demo_backend.is_demo_user(user_id, dsn=app.state.dsn):
                max_days = min(max_days, 7.0)
            return (datetime.now(UTC) - created).total_seconds() > max_days * 86400
        except Exception:
            # Fail-closed: expiry tidak bisa dipastikan = anggap
            # kedaluwarsa, jangan perpanjang sesi diam-diam.
            return True

    def _client_ip(request: Request) -> str:
        """IP klien untuk rate limit: entri pertama X-Forwarded-For
        (proxy Render menaruh IP asli di sana), jatuh ke alamat
        koneksi langsung bila header tidak ada."""
        # X-Forwarded-For hanya dipercaya bila operator tidak
        # mematikannya: di belakang proxy (Render) header ini IP
        # asli; terekspos langsung tanpa proxy, klien bisa
        # memalsukannya untuk menghindari rate limit, jadi operator
        # instance privat langsung wajib PUSPA_TRUST_PROXY=0.
        if os.environ.get("PUSPA_TRUST_PROXY", "").strip().lower() in (
            "0",
            "false",
            "no",
            "off",
        ):
            return request.client.host if request.client else "unknown"
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded.strip():
            return forwarded.split(",")[0].strip() or "unknown"
        return request.client.host if request.client else "unknown"

    def need_user(request: Request):
        user_id = user(request)
        if user_id is None:
            return None
        # Keputusan Fase 2 (a): agen Puspa WAJIB — pastikan terdaftar
        # saat pengguna masuk (idempotent; gagal DB tidak memblokir
        # tampilan demo lokal).
        try:
            from puspa.runtime.agents import ensure_puspa_agent

            ensure_puspa_agent(user_id, dsn=app.state.dsn)
        except Exception:
            pass
        return user_id

    def user_error(key: str, user_id) -> str:
        """A server-line in the user's stored language (COW-18).

        The language switch is per user, so an error a logged-in
        user reads answers in their language. Anything that stops
        the locale being read (DB down, no row) falls back to
        Indonesian — an error path must never fail because the
        language lookup did.
        """
        try:
            from puspa.pwa.language import get_language

            return render_server_line(key, locale=get_language(user_id, dsn=app.state.dsn))
        except Exception:
            return render_server_line(key)

    def _resolve_locale(user_id=None, explicit=None, request=None) -> str:
        """Locale for one response: explicit request choice wins, then
        the user's stored choice, then Indonesian.

        A guest picks a language on the login screen before any
        account exists, so the client sends that choice with the
        request; persisting it here (best effort) means later reads
        (approval list, history) answer in the same language even
        when they carry no explicit locale.
        """
        candidates = [explicit]
        if request is not None:
            candidates += [
                request.query_params.get("locale"),
                request.headers.get("x-puspa-locale"),
            ]
        for candidate in candidates:
            if isinstance(candidate, str) and candidate.strip().lower() in ("id", "en"):
                code = candidate.strip().lower()
                if user_id is not None:
                    try:
                        from puspa.pwa.language import get_language, save_language

                        if get_language(user_id, dsn=app.state.dsn) != code:
                            save_language(user_id, code, dsn=app.state.dsn)
                    except (*_db_Error, ImportError, OSError, RuntimeError, ValueError):
                        pass
                return code
        if user_id is not None:
            try:
                from puspa.pwa.language import get_language

                return get_language(user_id, dsn=app.state.dsn)
            except (*_db_Error, ImportError, OSError, RuntimeError, ValueError):
                pass
        return "id"

    # -- demo/chat helpers ------------------------------------------------
    def _is_demo(user_id) -> bool:
        if not user_id:
            return False
        if str(user_id) in app.state.demo_user_ids:
            return True
        if str(user_id) in app.state.non_demo_user_ids:
            return False
        try:
            demo = demo_backend.is_demo_user(user_id, dsn=app.state.dsn)
        except Exception:
            # Fail-closed (P0 18 Dec 2026): status demo tidak bisa
            # dipastikan -> perlakukan sebagai demo (terbatas).
            # Kegagalan TIDAK di-cache; cek berikutnya mencoba lagi.
            return True
        if demo:
            app.state.demo_user_ids.add(str(user_id))
            return True
        app.state.non_demo_user_ids.add(str(user_id))
        return False

    def _capabilities(user_id=None):
        """Capability DeploymentMode untuk user ini (satu sumber
        kebenaran: private/showcase/hosted). Semua guard di app
        membaca dari sini, bukan cek flag tersebar."""
        from puspa.pwa.deployment_mode import capabilities_for_user

        return capabilities_for_user(
            user_id,
            dsn=app.state.dsn,
            demo_mode=app.state.demo_mode,
            serve_mode=app.state.serve_mode,
            is_demo_user=_is_demo(user_id) if user_id else False,
        )

    def _vault_ready() -> bool:
        try:
            from puspa.pwa.model_settings import vault_ready

            return bool(vault_ready())
        except Exception:
            return False

    def _session_byok_key(user_id, provider=None):
        if not user_id:
            return ""
        rows = app.state.session_byok_keys.get(str(user_id)) or {}
        # Bentuk lama satu baris {provider,key,expires_at} tetap dibaca.
        if "key" in rows:
            rows = {str(rows.get("provider") or ""): rows}
        if provider:
            row = rows.get(str(provider).strip().lower()) or {}
            if row.get("expires_at", 0) <= time.time():
                return ""
            return str(row.get("key") or "")
        for row in rows.values():
            if row.get("expires_at", 0) > time.time() and row.get("key"):
                return str(row["key"])
        return ""

    def _zapi_key(user_id):
        """Key Zapi user dari vault Pengaturan (byok:zapi), lalu sesi.

        Env operator tetap fallback di prices.search_prices."""
        if not user_id:
            return None
        try:
            from puspa.accounts.vault import get as vault_get

            key = vault_get(user_id, "byok:zapi", dsn=app.state.dsn)
            if key:
                return str(key)
        except Exception:
            pass
        return _session_byok_key(user_id, "zapi") or None

    def _byok_input_enabled(user_id=None) -> bool:
        caps = _capabilities(user_id)
        return bool(caps.can_store_byok_key or caps.can_use_session_byok_key)

    def _vault_not_ready_response() -> JSONResponse:
        """Error vault jujur untuk user, tanpa nama env/detail internal."""
        return JSONResponse(
            {
                "ok": False,
                "error_kind": "vault_not_ready",
                "vault_ready": False,
                "error": (
                    "Penyimpanan key terenkripsi di server belum siap, jadi "
                    "key belum bisa disimpan. Ini masalah konfigurasi server, "
                    "bukan key kamu. Coba lagi nanti atau hubungi pengelola server."
                ),
            },
            status_code=503,
        )

    # -- Allowlist user demo (deny-by-default) ---------------------------
    # User demo hanya boleh: layar dasar 5 tab, chat, model-settings
    # BYOK miliknya, approval demo, audit miliknya, memori miliknya,
    # bahasa/profil dasar, dan logout. Semua endpoint lain (admin,
    # operator, computer, settings global, diagnostics, connectors
    # OAuth, rooms, missions, hub, voice, routing, ...) = 403,
    # termasuk endpoint yang belum ada hari ini. Berlaku kapan pun
    # user-nya user demo, mode serve apa pun (local/hosted).
    _DEMO_ALLOWED_EXACT = {
        ("GET", "/"),
        ("GET", "/app"),
        ("GET", "/masuk"),
        ("GET", "/health"),
        ("GET", "/manifest.json"),
        ("GET", "/sw.js"),
        ("GET", "/favicon.ico"),
        ("GET", "/chat"),
        ("GET", "/tasks"),
        ("GET", "/memory"),
        ("GET", "/modules"),
        ("GET", "/settings"),
        ("GET", "/demo"),
        ("POST", "/demo"),
        ("GET", "/demo/start"),
        ("POST", "/demo/start"),
        ("POST", "/api/logout"),
        ("POST", "/api/auth/logout"),
        ("POST", "/api/chat"),
        ("POST", "/api/chat/stream"),
        ("GET", "/api/chat/messages"),
        ("GET", "/api/chat/cards"),
        ("POST", "/api/chat/cards"),
        ("GET", "/api/chat/cards/insights"),
        ("GET", "/api/audit/verify"),
        ("GET", "/api/audit/entries"),
        ("GET", "/api/model-settings"),
        ("POST", "/api/model-settings"),
        ("POST", "/api/model-settings/byok-key"),
        ("DELETE", "/api/model-settings/byok-key"),
        ("POST", "/api/model-settings/test-connection"),
        ("POST", "/api/model-settings/test"),
        ("GET", "/api/model-settings/pool-quota"),
        ("GET", "/api/language"),
        ("POST", "/api/language"),
        ("GET", "/api/i18n/catalog"),
        ("GET", "/api/profile/display-name"),
        ("POST", "/api/profile/display-name"),
        ("GET", "/api/agent/avatar"),
        ("GET", "/api/memory"),
        ("GET", "/api/graph"),
    }
    _DEMO_ALLOWED_PREFIXES = (
        ("GET", "/static/"),
        ("GET", "/assets/"),
        ("GET", "/api/chat/attachments/"),
        ("GET", "/api/chat/generated-files/"),
        ("GET", "/api/demo/"),
        ("POST", "/api/demo/"),
        ("POST", "/api/persetujuan/"),
        ("GET", "/api/memory/"),
        ("POST", "/api/memory/"),
        ("PATCH", "/api/memory/"),
        ("DELETE", "/api/memory/"),
        ("GET", "/api/graph/"),
        ("POST", "/api/graph/"),
        ("PATCH", "/api/graph/"),
        ("DELETE", "/api/graph/"),
    )

    def _demo_path_allowed(method: str, path: str) -> bool:
        if method == "HEAD":
            method = "GET"
        if (method, path) in _DEMO_ALLOWED_EXACT:
            return True
        # Memori ruangan bersama bukan memori sendiri.
        if path.startswith("/api/memory/rooms/"):
            return False
        return any(
            method == allowed_method and path.startswith(prefix)
            for allowed_method, prefix in _DEMO_ALLOWED_PREFIXES
        )

    @app.exception_handler(404)
    async def _friendly_404(request: Request, exc):
        if request.url.path.startswith("/api/"):
            return JSONResponse(
                {"error": "Halaman atau endpoint tidak ditemukan."},
                status_code=404,
            )
        return HTMLResponse(
            "<!doctype html><html lang='id'><head><meta charset='utf-8'>"
            "<title>Tidak ditemukan — Puspa</title></head><body>"
            "<h1>Halaman tidak ditemukan</h1>"
            "<p>Alamat ini tidak ada di Puspa. "
            "<a href='/'>Kembali ke beranda</a></p></body></html>",
            status_code=404,
        )

    @app.middleware("http")
    async def _demo_guard_and_security_headers(request: Request, call_next):
        # CSRF (P0 18 Dec 2026): mutasi cookie-auth wajib same-origin.
        # SameSite=Lax menahan cross-site POST klasik, tapi same-site
        # cross-origin (subdomain) masih bisa; Origin/Sec-Fetch
        # menutupnya. Request tanpa kedua header (klien non-browser,
        # webhook token, desktop session) tidak diblokir di sini —
        # auth mereka bukan cookie sesi browser.
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and not (
            request.url.path.startswith("/api/missions/webhook/")
            or request.url.path == "/api/desktop/session"
        ):
            origin = request.headers.get("origin", "")
            fetch_site = request.headers.get("sec-fetch-site", "").lower()
            origin_host = urlparse(origin).netloc if origin else ""
            # Origin present but unparsable / "null" (sandboxed or
            # file origin) is cross-origin by definition: reject.
            if (
                (origin and not origin_host)
                or (origin_host and origin_host != request.headers.get("host", ""))
                or (fetch_site in ("cross-site", "same-site"))
            ):
                return JSONResponse(
                    {"error": "Permintaan lintas situs ditolak (CSRF)."},
                    status_code=403,
                )
        # Batas body global (P0 upload 18 Dec 2026): tolak sebelum
        # endpoint membaca upload utuh ke memori.
        content_length = request.headers.get("content-length", "")
        if content_length.isdigit() and int(content_length) > 32 * 1024 * 1024:
            return JSONResponse(
                {"error": "Ukuran permintaan melebihi batas 32 MB."},
                status_code=413,
            )
        user_id = user(request)
        if (
            user_id
            and (_is_demo(user_id) or _capabilities(None).mode.value == "showcase")
            and not _capabilities(user_id).can_operator_admin
            and not _demo_path_allowed(request.method, request.url.path)
        ):
            response = JSONResponse(
                {
                    "error": (
                        "Fitur ini tidak tersedia untuk user demo. "
                        "Mode demo hanya untuk chat, pengaturan model BYOK, "
                        "persetujuan demo, audit, dan memori milikmu sendiri."
                    )
                },
                status_code=403,
            )
        else:
            response = await call_next(request)
        # Header keamanan dasar di semua respons. CSP hanya
        # frame-ancestors (anti-clickjacking) supaya tidak merusak
        # PWA/SPA yang memuat aset dan script-nya sendiri.
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'self'")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        return response

    def _chat_history(user_id) -> list[dict]:
        try:
            persisted = app.state.chat_store.list(user_id)
        except Exception:
            # Riwayat DB tidak terbaca: tampilkan in-memory apa
            # adanya, tapi jangan diam — operator harus tahu chat
            # sedang tidak persisten (restart akan mengosongkannya).
            import logging

            logging.getLogger("puspa.pwa.chat").exception(
                "riwayat chat persisten gagal dibaca untuk user %s", user_id
            )
            persisted = []
        messages = demo_backend.merge_messages(persisted, list(app.state.chat[user_id]))
        # Kartu approval di meta pesan adalah potret saat dibuat
        # (pending). Status jujur sesudah Setuju/Tolak + eksekusi
        # ada di store persisten; segarkan di sini supaya reload /
        # restart tidak menghidupkan tombol Setuju kartu yang sudah
        # diputuskan/dijalankan.
        try:
            fresh = {c["id"]: c for c in app.state.approval_store.list(user_id, limit=200)}
        except Exception:
            fresh = {}
        if fresh:
            for message in messages:
                for key in ("approval",):
                    card = message.get(key)
                    if isinstance(card, dict) and card.get("id") in fresh:
                        message[key] = {**card, **fresh[card["id"]]}
                cards = message.get("approvals")
                if isinstance(cards, list):
                    message["approvals"] = [
                        {**c, **fresh[c["id"]]}
                        if isinstance(c, dict) and c.get("id") in fresh
                        else c
                        for c in cards
                    ]
        return messages

    def _persist_message(user_id, sender: str, text: str, meta: dict | None = None) -> dict:
        try:
            message = app.state.chat_store.append(user_id, sender, text, meta)
        except Exception:
            # Gagal simpan ke DB: pesan tetap tampil sesi ini, tapi
            # ditandai persisted=False dan dicatat — tidak pernah
            # mengaku bertahan restart/redeploy padahal hanya di RAM.
            import logging
            import uuid

            logging.getLogger("puspa.pwa.chat").exception(
                "pesan chat gagal disimpan persisten untuk user %s", user_id
            )
            message = {
                "id": uuid.uuid4().hex,
                "sender": sender,
                "text": text,
                "created_at": time.time(),
                **(meta or {}),
                "persisted": False,
            }
        app.state.chat[user_id].append(message)
        # In-memory hanya cermin sesi ini; batasi supaya proses
        # berumur panjang tidak menumpuk riwayat tanpa batas.
        del app.state.chat[user_id][:-200]
        return message

    def _memory_facts(user_id, query: str = "", locale: str | None = None) -> list[dict]:
        if _is_demo(user_id):
            return demo_backend.demo_memory_facts(locale or _resolve_locale(user_id))
        # Dua jalur recall asli digabung (merge chat-memory +
        # durable/hybrid): chat_turn = working memory durable +
        # hybrid_recall (BM25/embedding/nama/recency) + konsep +
        # graph dua lompatan via RRF; memory_wiring = hybrid
        # retrieval SQL/FTS/vector-pgvector/graph/rerank atas
        # fakta+episode+working durable, plus daftar fakta aktif
        # MemoryReadService dengan skor tumpang kata sebagai
        # cadangan. Hasil didedup per teks, maksimal 5, jalur
        # yang gagal tidak menjatuhkan jalur lain.
        merged: list[dict] = []
        seen: set[str] = set()

        def _add(rows) -> None:
            for row in rows or []:
                text = str(row.get("text") or row.get("content") or "")[:2000]
                key = " ".join(text.lower().split()).strip(" .!?,;:")
                if not text or key in seen or len(merged) >= 5:
                    continue
                seen.add(key)
                entry = {
                    "category": str(
                        row.get("category") or row.get("key") or "Fakta"
                    )[:120],
                    "text": text,
                }
                if row.get("source") is not None:
                    entry["source"] = row.get("source")
                if row.get("sources"):
                    entry["sources"] = row.get("sources")
                merged.append(entry)

        try:
            from puspa.memory import chat_turn as _chat_memory

            _add(
                _chat_memory.recall_chat_memory(
                    app.state.dsn, user_id, query, limit=5
                )
            )
        except Exception:
            pass
        if len(merged) < 5:
            try:
                hybrid_rows = []
                if query.strip():
                    from puspa.pwa.memory_wiring import hybrid_memory_facts

                    hybrid_rows = hybrid_memory_facts(
                        app.state.dsn, user_id, query, limit=5
                    )
                    _add(hybrid_rows)
                if len(merged) < 5 and not hybrid_rows:
                    from puspa.pwa.memory_api import MemoryReadService

                    service = getattr(
                        app.state, "memory_service", None
                    ) or MemoryReadService(dsn=app.state.dsn)
                    facts = service.list_facts(
                        user_id, status="active", limit=50
                    )["facts"]
                    rows = [
                        {
                            "category": str(
                                f.get("category") or f.get("key") or "Fakta"
                            )[:120],
                            "text": str(
                                f.get("text") or f.get("content") or ""
                            )[:2000],
                        }
                        for f in facts
                        if f.get("text") or f.get("content")
                    ]
                    words = {w for w in query.lower().split() if len(w) > 3}
                    if not words:
                        _add(rows[:5])
                    else:
                        scored = [
                            (
                                sum(
                                    1
                                    for w in words
                                    if w in row["text"].lower()
                                ),
                                row,
                            )
                            for row in rows
                        ]
                        _add(
                            [
                                row
                                for score, row in sorted(
                                    scored, key=lambda x: -x[0]
                                )
                                if score > 0
                            ][:5]
                        )
            except Exception:
                pass
        return merged

    def _model_state(user_id):
        """(selection, ready, kind): ready hanya bila model user sendiri
        benar-benar bisa dipanggil (BYOK+key, lokal, atau hosted di luar
        mode demo). Di mode demo hosted tidak pernah memakai key server."""
        try:
            from puspa.pwa.model_settings import get_selection

            selection = get_selection(user_id, dsn=app.state.dsn)
        except Exception:
            return None, False, "none"
        if selection.source == "byok" and (
            selection.has_byok_key or _session_byok_key(user_id, selection.provider)
        ):
            if not _capabilities(user_id).can_store_byok_key and not _session_byok_key(
                user_id, selection.provider
            ):
                # Key lama di DB showcase tidak dipakai; key sesi
                # yang baru dimasukkan user sendiri boleh dipakai.
                return selection, False, "none"
            if _session_byok_key(user_id, selection.provider):
                import dataclasses

                selection = dataclasses.replace(selection, has_byok_key=True)
            return selection, True, "byok"
        if selection.source == "local":
            # Model lokal = server menghubungi jaringan internal;
            # capability showcase/hosted melarangnya.
            if not _capabilities(user_id).local_model_allowed:
                return selection, False, "none"
            return selection, True, "local"
        if selection.source == "hosted":
            # Chat publik memakai Groq/OpenRouter free dari server
            # bila operator memasangnya. User tetap tidak bisa
            # menyimpan key sendiri di halaman publik.
            from puspa.pwa.model_settings import hosted_model_configured

            return selection, hosted_model_configured(), "hosted"
        return selection, False, "none"

    def _no_key_reply(demo_user: bool, locale: str | None = None) -> str:
        return demo_backend.no_key_reply(app.state.demo_mode or demo_user, locale)

    def _build_model_messages(user_id, history: list[dict]) -> list[dict]:
        query = next(
            (m.get("text", "") for m in reversed(history) if m.get("sender") == "users"),
            "",
        )
        facts = _memory_facts(user_id, query=query)
        system = (
            "Kamu Puspa, asisten pribadi berbahasa Indonesia. Jawab lugas, "
            "jujur, dan hanya berdasarkan informasi yang kamu punya; bila "
            "tidak tahu, katakan tidak tahu. Jangan pernah mengarang harga, "
            "tagihan, atau status pembayaran. Aksi yang menggerakkan uang "
            "atau mengirim pesan keluar selalu butuh persetujuan user lewat "
            "kartu persetujuan, tidak pernah kamu jalankan sendiri. "
            "Bila user harus memilih di antara beberapa pilihan, atau user "
            "minta option/pilihan, panggil tool ask_options dengan pertanyaan "
            "dan 2-8 pilihan singkat; UI menampilkan tombol pilihan plus "
            "Lainnya dengan input bebas. Jangan tulis pilihan sebagai daftar "
            "teks biasa bila ask_options bisa dipakai."
        )
        if facts:
            system += "\nFakta memori user:\n" + "\n".join(
                f"- [{fact['category']}] {fact['text']}" for fact in facts
            )
        # Hard context budget: system + newest history <= 24k chars.
        # Individual messages are capped too, so one huge paste cannot
        # evict the system/memory block or blow up provider cost.
        system = system[:6000]
        budget = 24000 - len(system)
        selected: list[dict] = []
        for message in reversed(history[-20:]):
            text = str(message.get("text") or "")[:8000]
            if not text:
                continue
            # Jawaban kartu pilihan (termasuk "Lainnya" bebas):
            # model menerima pertanyaan yang dijawab, bubble user
            # tetap teks jawabannya saja.
            option = message.get("option")
            if message.get("sender") == "users" and isinstance(option, dict):
                question = str(option.get("question") or "").strip()[:300]
                if question:
                    text = f"[Menjawab pilihan: {question}] {text}"[:8000]
            if len(text) > budget:
                if selected:
                    continue
                text = text[-budget:]
            role = "user" if message.get("sender") == "users" else "assistant"
            selected.append({"role": role, "content": text})
            budget -= len(text)
            if budget <= 0:
                break
        return [{"role": "system", "content": system}, *reversed(selected)]

    _MODEL_MESSAGES_CHAR_CAP = 24000
    _TOOL_RESULT_CHAR_CAP = 6000

    def _message_chars(message) -> int:
        content = message.get("content")
        if isinstance(content, str):
            total = len(content)
        elif isinstance(content, list):
            # Image data URLs count flat: the bytes are not text
            # context and must not evict the conversation.
            total = sum(
                len(str(part.get("text") or "")) if part.get("type") == "text" else 1000
                for part in content
                if isinstance(part, dict)
            )
        else:
            total = 0
        calls = message.get("tool_calls")
        if calls:
            total += len(json.dumps(calls, ensure_ascii=False, default=str))
        return total

    def _cap_model_messages(messages: list[dict]) -> list[dict]:
        """Enforce the 24k total cap AFTER tool results are appended.

        Tool results are truncated first (they are the unbounded
        input), then the oldest non-system messages are dropped.
        The system block and the newest message always survive.
        """
        messages = [dict(m) for m in messages]
        for message in messages:
            if (
                message.get("role") == "tool"
                and isinstance(message.get("content"), str)
                and len(message["content"]) > _TOOL_RESULT_CHAR_CAP
            ):
                message["content"] = (
                    message["content"][:_TOOL_RESULT_CHAR_CAP] + "\n[tool result truncated]"
                )
        while sum(_message_chars(m) for m in messages) > _MODEL_MESSAGES_CHAR_CAP:
            tool_msgs = [m for m in messages if m.get("role") == "tool" and m.get("content")]
            if tool_msgs:
                longest = max(tool_msgs, key=_message_chars)
                excess = sum(_message_chars(m) for m in messages) - _MODEL_MESSAGES_CHAR_CAP
                keep = max(0, len(longest["content"]) - excess - 24)
                longest["content"] = longest["content"][:keep] + "\n[tool result truncated]"
                continue
            droppable = [
                i
                for i, m in enumerate(messages)
                if m.get("role") != "system" and i != len(messages) - 1
            ]
            if not droppable:
                break
            messages.pop(droppable[0])
        return messages

    _MEMORY_RECALL_TOOL = {
        "type": "function",
        "function": {
            "name": "memory_recall",
            "description": "Recall the user's confirmed saved facts relevant to a query.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "minLength": 1, "maxLength": 500}},
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    }

    _ASK_OPTIONS_TOOL = {
        "type": "function",
        "function": {
            "name": "ask_options",
            "description": (
                "Show tappable choice buttons plus an 'Other' free-text "
                "input in chat. Use when the user must pick one of 2-8 "
                "options, or asks for options/choices."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {"type": "string", "minLength": 1, "maxLength": 300},
                    "options": {
                        "type": "array", "minItems": 2, "maxItems": 8,
                        "items": {"type": "string", "minLength": 1, "maxLength": 120},
                    },
                },
                "required": ["question", "options"],
                "additionalProperties": False,
            },
        },
    }

    def _execute_memory_recall(user_id, arguments) -> dict:
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments) if arguments.strip() else {}
            except ValueError:
                return {"ok": False, "error": "arguments must be valid JSON"}
        if not isinstance(arguments, dict) or set(arguments) != {"query"}:
            return {"ok": False, "error": "query is the only allowed argument"}
        query = arguments["query"]
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 500:
            return {"ok": False, "error": "query must be 1-500 characters"}
        facts = _memory_facts(user_id, query=query.strip())
        facts = [
            {
                "category": str(f.get("category") or "")[:120],
                "text": str(f.get("text") or "")[:2000],
            }
            for f in facts[:5]
        ]
        return {"ok": True, "facts": facts}

    def _register_approval_card(card: dict, user_id=None) -> None:
        now = time.time()
        app.state.approval[card["id"]] = {
            "request_id": card["id"],
            # Pemilik + kedaluwarsa untuk jalur legacy
            # /api/persetujuan/{id}: hanya pemilik yang boleh
            # memutuskan, dan hanya sebelum expires_at.
            "user_id": str(user_id) if user_id is not None else None,
            "status": card["status"],
            "kind": card["kind"],
            "target": card["target"],
            "amount_rp": card["amount_rp"],
            "content": card["content"],
            "content_hash": card["content_hash"],
            "demo": False,
            "simulated": False,
            "label": card.get("label") or demo_backend.demo_label(_resolve_locale(user_id)),
            "presented_at": now,
            "expires_at": now + 24 * 3600,
        }

    def _chat_turn_run(
        user_id,
        text,
        attachments=None,
        on_status=None,
        on_token=None,
        streaming=False,
        intent_id=None,
        locale=None,
        option=None,
    ):
        """Satu giliran chat penuh: simpan, balas (model/replay/jujur),
        catat audit. Sinkron; pemanggil async menjalankannya di thread.

        ``option`` = jawaban kartu pilihan (tombol preset atau
        "Lainnya" input bebas): teks jawaban itu sendiri yang
        di-routing (intent/sensitif/file/model sama seperti chat
        biasa). Intent chip/URL yang basi tidak boleh menimpanya,
        jadi intent_id dibuang bila option ada."""
        # Rahasia tidak pernah masuk riwayat/audit/model: redaksi
        # sebelum pesan user disimpan.
        from puspa.brain.secrets_guard import contains_secret, redact

        if text and contains_secret(text):
            text = redact(text)
        started = time.time()
        demo_user = _is_demo(user_id)
        locale = _resolve_locale(user_id, explicit=locale)
        if option:
            intent_id = None

        def status(step):
            if on_status:
                on_status(step)

        meta = {}
        if attachments:
            meta["attachments"] = attachments
        if option:
            # Konteks kartu ikut persisten: sesudah restart kartu
            # tahu sudah dijawab apa, model tahu pertanyaan apa yang
            # dijawab teks bebas "Lainnya" ini.
            meta["option"] = option
        meta = meta or None
        user_message = _persist_message(user_id, "users", text, meta)
        app.state.event.append(
            {
                "type": "user_message",
                "task_id": "",
                "agent_id": "puspa",
                "content": {"sender": user_id, "text": text},
                "created_at": time.time(),
            }
        )
        demo_backend.audit_append(
            app.state.dsn,
            user_id,
            "user_message",
            {"text": text[:500], "demo": demo_user, "simulated": False},
        )
        status("diterima")
        from puspa.pwa.brain_route import classify_input

        brain = classify_input(text, intent_id, bool(attachments))
        status("mikir_deep" if brain.depth == "deep" else "mikir_panjang" if brain.depth == "long" else "mikir_pendek")
        # Aksi sensitif dari chat selalu jadi card izin dulu.
        # Model tidak boleh menjalankannya diam-diam.
        lowered = text.strip().lower()
        sensitive = None
        if not lowered.startswith(("ringkas", "summarize", "jelaskan", "explain")):
            email_match = re.search(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", text)
            amount_match = re.search(
                r"(?:rp\.?\s*)?([0-9][0-9.]{2,})", lowered.replace(",", "")
            )
            if re.search(r"\b(kirim|send)\b", lowered) and (
                "email" in lowered or "surel" in lowered or email_match
            ):
                target = email_match.group(0) if email_match else "penerima belum disebut"
                sensitive = (
                    "send_email",
                    target,
                    None,
                    f"Kirim email ke {target}",
                )
            elif re.search(r"\b(baca|buka|lihat|read|open)\b", lowered) and re.search(
                r"(file|berkas|/[\w./-]+|\.txt\b|\.pdf\b|\.md\b|\.csv\b|\.json\b)",
                lowered,
            ):
                path_match = re.search(r"(/[\w./-]+|[\w.-]+\.(?:txt|pdf|md|csv|json))", text)
                target = path_match.group(1) if path_match else "file belum disebut"
                sensitive = ("read_file", target, None, f"Baca file {target}")
            elif re.search(r"\b(bayar|pay)\b", lowered) and re.search(
                r"(tagihan|pln|pdam|pulsa|invoice|bill)", lowered
            ):
                amount = None
                if amount_match:
                    try:
                        amount = int(amount_match.group(1).replace(".", ""))
                    except ValueError:
                        amount = None
                target = (
                    "PLN" if "pln" in lowered else "PDAM" if "pdam" in lowered else "tagihan"
                )
                sensitive = ("pay_bill", target, amount, f"Bayar {target}")
        if sensitive:
            kind_name, target, amount_rp, summary = sensitive
            en = locale == "en"
            card = app.state.approval_store.create(
                user_id,
                kind=kind_name,
                target=target,
                amount_rp=amount_rp,
                content={
                    "action": kind_name,
                    "summary": summary,
                    "request": text[:2000],
                    "simulated": False,
                },
                simulated=False,
                demo=False,
            )
            card["summary"] = summary
            _register_approval_card(card, user_id)
            demo_backend.audit_append(
                app.state.dsn,
                user_id,
                "approval_requested",
                {
                    "approval_id": card["id"],
                    "kind": card["kind"],
                    "target": card["target"],
                    "amount_rp": card["amount_rp"],
                    "content_hash": card["content_hash"],
                    "demo": False,
                    "simulated": False,
                },
            )
            reply_text = (
                "I have not run this yet. Check the permission card below, then choose Approve or Reject."
                if en
                else "Saya belum menjalankan ini. Periksa card izin di bawah, lalu pilih Setuju atau Tolak."
            )
            reply = _persist_message(
                user_id,
                "puspa",
                reply_text,
                {
                    "demo": False,
                    "simulated": False,
                    "approval": card,
                    "approvals": [card],
                },
            )
            status("selesai")
            return {
                "ok": True,
                "message": user_message,
                "reply": reply,
                "demo": False,
                "simulated": False,
                "approval": card,
                "approvals": [card],
            }
        selection, ready, kind = _model_state(user_id)
        from puspa.pwa.file_generation import parse_file_request

        file_request = parse_file_request(text)

        def _file_reply(content: str):
            generated = app.state.generated_file_store.create(
                user_id, file_request.filename, file_request.mime_type, content
            )
            en = locale == "en"
            reply_text = (
                f"File ready: {generated['filename']}. Tap Download below."
                if en
                else f"File siap: {generated['filename']}. Ketuk Unduh di bawah."
            )
            reply = _persist_message(
                user_id,
                "puspa",
                reply_text,
                {
                    "demo": False,
                    "simulated": False,
                    "generated_files": [generated],
                },
            )
            demo_backend.audit_append(
                app.state.dsn,
                user_id,
                "agent_message",
                {"generated_file": generated["filename"], "simulated": False},
            )
            status("selesai")
            return {
                "ok": True,
                "message": user_message,
                "reply": reply,
                "demo": False,
                "simulated": False,
                "generated_files": [generated],
            }

        # Isi persis dari user: file dibuat apa adanya, tanpa model.
        if file_request is not None and file_request.content is not None:
            status("memeriksa")
            return _file_reply(file_request.content)
        # Minta file bertopik tapi model belum siap: jujur, jangan karang isi.
        if file_request is not None and not ready:
            en = locale == "en"
            reply = _persist_message(
                user_id,
                "puspa",
                (
                    "I need an AI model to write that file. Add an API key in "
                    "Settings, or tell me the exact content, for example: "
                    "create a txt file containing hello."
                    if en
                    else "Saya perlu model AI untuk menulis file itu. Pasang API "
                    "key di Pengaturan, atau sebut isi persisnya, contoh: "
                    "buatkan file txt berisi halo."
                ),
                {"demo": False, "simulated": False, "needs_key": True},
            )
            status("selesai")
            return {
                "ok": True,
                "message": user_message,
                "reply": reply,
                "demo": False,
                "simulated": False,
                "needs_key": True,
            }
        # User minta option eksplisit dengan daftarnya: card langsung
        # tampil (tombol + Lainnya input bebas), tanpa menunggu model.
        from puspa.pwa.chat_cards import parse_option_request

        option_card = parse_option_request(text)
        if option_card is not None:
            reply = _persist_message(
                user_id, "puspa", option_card["question"],
                {"demo": False, "simulated": False, "card": option_card},
            )
            status("selesai")
            return {"ok": True, "message": user_message, "reply": reply,
                    "demo": False, "simulated": False, "card": option_card}

        intent = {"price_compare": "price", "bill_check": "bills", "safe_history": "audit"}.get(
            intent_id or ""
        ) or demo_backend.detect_intent(text)
        # Tugas deep (analisis mendalam) milik model, bukan replay
        # harga/tagihan, kecuali user klik chip eksplisit.
        if brain.depth == "deep" and not intent_id:
            intent = None

        # Tanpa model siap: replay berlabel untuk 3 intent demo, selain
        # itu jawaban jujur pasang-key-dulu. Tidak pernah pura-pura model.
        if intent in ("price", "bills") or not ready:
            if intent and (intent in ("price", "bills") or app.state.demo_mode or demo_user):
                status("memeriksa")
                if intent == "price":
                    replay = demo_backend.price_replay(locale, text, zapi_key=_zapi_key(user_id))
                elif intent == "bills":
                    replay = demo_backend.bills_replay(locale, text)
                else:
                    replay = demo_backend.audit_replay(
                        demo_backend.audit_verify(app.state.dsn, user_id, locale),
                        locale,
                    )
                card = None
                if replay.get("approval"):
                    spec = replay["approval"]
                    card = app.state.approval_store.create(
                        user_id,
                        kind=spec["kind"],
                        target=spec["target"],
                        amount_rp=spec["amount_rp"],
                        content=spec["content"],
                    )
                    card = demo_backend.localize_approval_card(card, locale)
                    if spec.get("summary"):
                        card["summary"] = spec["summary"]
                    _register_approval_card(card, user_id)
                    demo_backend.audit_append(
                        app.state.dsn,
                        user_id,
                        "approval_requested",
                        {
                            "approval_id": card["id"],
                            "kind": card["kind"],
                            "target": card["target"],
                            "amount_rp": card["amount_rp"],
                            "content_hash": card["content_hash"],
                            "demo": False,
                            "simulated": False,
                        },
                    )
                reply = _persist_message(
                    user_id,
                    "puspa",
                    replay["reply"],
                    {
                        "demo": False,
                        "simulated": False,
                        "label": demo_backend.demo_label(locale),
                        "locale": locale,
                        "intent": intent,
                        "data": replay["data"],
                        "approval": card,
                    },
                )
                demo_backend.audit_append(
                    app.state.dsn,
                    user_id,
                    "agent_message",
                    {"intent": intent, "demo": False, "simulated": False},
                )
                status("selesai")
                return {
                    "ok": True,
                    "message": user_message,
                    "reply": reply,
                    "demo": False,
                    "simulated": False,
                    "label": demo_backend.demo_label(locale),
                    "locale": locale,
                    "intent": intent,
                    "data": replay["data"],
                    "approval": card,
                    "needs_key": intent != "bills",
                }
            reply = _persist_message(
                user_id,
                "puspa",
                _no_key_reply(demo_user, locale),
                {"demo": app.state.demo_mode, "simulated": False, "needs_key": True},
            )
            demo_backend.audit_append(
                app.state.dsn,
                user_id,
                "agent_message",
                {"needs_key": True, "demo": demo_user, "simulated": False},
            )
            status("selesai")
            return {
                "ok": True,
                "message": user_message,
                "reply": reply,
                "demo": app.state.demo_mode,
                "simulated": False,
                "needs_key": True,
            }

        # Model siap: panggil model user sendiri dengan riwayat + memori.
        status("memanggil_model")
        history = _chat_history(user_id)
        messages = _build_model_messages(user_id, history)
        if brain.depth == "deep":
            messages.insert(1, {"role": "system", "content": (
                "Tugas ini deep. Mikir sedalam mungkin sebelum menjawab: "
                "pecah masalahnya, sebut asumsi yang bisa salah, lihat dari "
                "semua sisi termasuk sisi yang berlawanan, cari akar masalah, "
                "timbang untung rugi tiap jalan, cari contoh tandingan, lalu "
                "pilih jawaban paling kuat dan sebut batasnya jujur. Pakai "
                "tool bila perlu. Jangan berhenti di jawaban pertama yang "
                "kelihatan masuk akal. Jawaban akhir saja yang ditampilkan, "
                "polos, jelas, tidak bertele-tele."
            )})
        if brain.depth == "long":
            messages.insert(1, {"role": "system", "content": (
                "Tugas ini panjang. Buat rencana singkat di kepala, kerjakan "
                "langkahnya, pakai tool bila perlu, lalu cek hasilmu sendiri "
                "sebelum menjawab. Jawaban akhir saja yang ditampilkan, "
                "polos dan pendek. Bila ada bagian yang belum bisa, sebut "
                "jujur bagian itu."
            )})
        if file_request is not None:
            # Isi file saja dari model; kartu unduh dibuat server.
            for _msg in reversed(messages):
                if _msg.get("role") == "user" and isinstance(_msg.get("content"), str):
                    _msg["content"] += (
                        "\n\nTulis isi file "
                        f".{file_request.extension} saja, tanpa pembuka, "
                        "tanpa penjelasan, tanpa code fence."
                    )
                    break
        # Gambar lampiran giliran ini WAJIB sampai ke model sebagai
        # image block (OpenAI image_url; jalur Anthropic menerjemahkan
        # data URL), atau ditolak jujur sebelum model dipanggil.
        # Tidak pernah drop diam-diam lalu model menjawab seolah melihat.
        image_attachments = [
            a for a in (attachments or []) if isinstance(a, dict) and a.get("kind") == "image"
        ]
        if image_attachments:
            image_parts = []
            unreadable = False
            for attachment in image_attachments[:5]:
                try:
                    stored = app.state.attachment_store.get(
                        user_id, str(attachment.get("id") or "")
                    )
                    if stored is None:
                        unreadable = True
                        break
                    source = app.state.attachment_store.image_source(stored)
                except Exception:
                    unreadable = True
                    break
                if source.get("type") == "url":
                    url = str(source.get("url") or "")
                else:
                    url = (
                        f"data:{source.get('media_type') or 'image/png'};base64,"
                        f"{source.get('data') or ''}"
                    )
                if not url or url.endswith("base64,"):
                    unreadable = True
                    break
                image_parts.append({"type": "image_url", "image_url": {"url": url}})
            if unreadable or not image_parts:
                reply = _persist_message(
                    user_id,
                    "puspa",
                    "Gambar yang kamu kirim tidak bisa saya baca, jadi saya "
                    "tidak mengirimnya ke model. Coba kirim ulang gambarnya.",
                    {"demo": False, "simulated": False, "image_unreadable": True},
                )
                status("gagal")
                return {
                    "ok": False,
                    "error": "image_unreadable",
                    "message": user_message,
                    "reply": reply,
                    "demo": False,
                    "simulated": False,
                }
            for message in reversed(messages):
                if message.get("role") == "user":
                    text_content = message.get("content")
                    parts = (
                        [{"type": "text", "text": text_content}]
                        if isinstance(text_content, str) and text_content
                        else list(text_content)
                        if isinstance(text_content, list)
                        else []
                    )
                    message["content"] = [*parts, *image_parts]
                    break
            else:
                messages.append({"role": "user", "content": image_parts})

        def call_model_once(current_messages, tools):
            # Model reasoning makan token sebelum isi: deep/panjang
            # butuh ruang lebih, kalau tidak jawaban kepotong tengah.
            max_tokens = 4096 if brain.depth == "deep" else 2048 if brain.depth == "long" else 1024
            if streaming and kind in ("byok", "local"):
                from puspa.pwa.model_settings import resolve_completion_kwargs

                kwargs = resolve_completion_kwargs(user_id, selection, dsn=app.state.dsn, ephemeral_key=_session_byok_key(user_id, selection.provider) or None)
                kwargs["max_tokens"] = max_tokens
                if not kwargs.get("model"):
                    from puspa.router.complete import _resolve_choice

                    kwargs["model"] = _resolve_choice("reader", None).model
                return demo_backend.stream_completion(
                    kwargs, current_messages, on_token=on_token, tools=tools
                )
            from puspa.pwa.model_settings import complete_with_selection

            completed = complete_with_selection(
                user_id=user_id,
                selection=selection,
                dsn=app.state.dsn,
                ephemeral_key=_session_byok_key(user_id, selection.provider) or None,
                messages=current_messages,
                tools=tools,
                tool_choice="auto" if tools else None,
                max_tokens=max_tokens,
            )
            return {
                "text": completed.text,
                "provider": completed.provider,
                "model": completed.model,
                "input_tokens": completed.input_tokens,
                "output_tokens": completed.output_tokens,
                "cost_rp": completed.cost_rp,
                "tool_calls": completed.tool_calls,
            }

        try:
            # Real bounded tool loop: the only directly executable tool
            # is read-only confirmed-memory recall. Any other model tool
            # request falls through to an approval card below and is not
            # executed from chat.
            result = None
            for _iteration in range(3):
                messages = _cap_model_messages(messages)
                result = call_model_once(messages, [_MEMORY_RECALL_TOOL, _ASK_OPTIONS_TOOL])
                calls = result.get("tool_calls") or []
                if not calls or any(call.get("name") != "memory_recall" for call in calls):
                    break
                assistant_calls = []
                tool_messages = []
                for index, call in enumerate(calls[:3]):
                    call_id = str(call.get("id") or f"memory-recall-{index}")
                    arguments = call.get("arguments") or {}
                    arguments_json = (
                        arguments
                        if isinstance(arguments, str)
                        else json.dumps(arguments, ensure_ascii=False)
                    )
                    assistant_call = {
                        "id": call_id,
                        "type": "function",
                        "function": {
                            "name": "memory_recall",
                            "arguments": arguments_json,
                        },
                    }
                    if call.get("thought_signature"):
                        assistant_call["thought_signature"] = call["thought_signature"]
                    assistant_calls.append(assistant_call)
                    tool_result = _execute_memory_recall(user_id, arguments)
                    demo_backend.audit_append(
                        app.state.dsn,
                        user_id,
                        "tool_executed",
                        {
                            "tool": "memory_recall",
                            "ok": bool(tool_result.get("ok")),
                            "facts": len(tool_result.get("facts") or []),
                            "simulated": False,
                        },
                    )
                    tool_messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call_id,
                            "content": json.dumps(tool_result, ensure_ascii=False),
                        }
                    )
                messages = [
                    *messages,
                    {
                        "role": "assistant",
                        "content": result.get("text") or "",
                        "tool_calls": assistant_calls,
                    },
                    *tool_messages,
                ]
            else:
                result = call_model_once(_cap_model_messages(messages), None)
        except KeyError:
            # Hosted tanpa key server: keadaan tanpa-key yang jujur.
            reply = _persist_message(
                user_id,
                "puspa",
                _no_key_reply(demo_user, locale),
                {"demo": app.state.demo_mode, "simulated": False, "needs_key": True},
            )
            status("selesai")
            return {
                "ok": True,
                "message": user_message,
                "reply": reply,
                "demo": app.state.demo_mode,
                "simulated": False,
                "needs_key": True,
            }
        except Exception as exc:
            from puspa.router.complete import CompletionError

            provider_status = exc.status if isinstance(exc, CompletionError) else None
            provider_name = (selection.provider if selection else None) or kind
            error_kind, error_text = demo_backend.provider_error(provider_status, provider_name)
            reply = _persist_message(
                user_id,
                "puspa",
                error_text,
                {
                    "demo": False,
                    "simulated": False,
                    "error_kind": error_kind,
                    "provider_status": provider_status,
                },
            )
            demo_backend.audit_append(
                app.state.dsn,
                user_id,
                "agent_message",
                {"error_kind": error_kind, "provider_status": provider_status, "simulated": False},
            )
            status("gagal")
            return {
                "ok": False,
                "error": error_text,
                "error_kind": error_kind,
                "provider_status": provider_status,
                "message": user_message,
                "reply": reply,
                "demo": False,
                "simulated": False,
            }

        reply_text = (result.get("text") or "").strip()
        model_text = reply_text
        tool_calls = result.get("tool_calls") or []
        # Tool call model TIDAK pernah dieksekusi dari chat: ia lahir
        # sebagai kartu approval exact-content milik user ini (isi =
        # nama tool + argumen persis dari model, terikat hash).
        # Keputusan user tercatat; eksekusi nyata butuh jalur
        # eksekutor sendiri di luar chat ini.
        from puspa.pwa.chat_cards import options_card_from_args

        options_card_payload = None
        for call in tool_calls[:3]:
            if isinstance(call, dict) and call.get("name") == "ask_options":
                options_card_payload = options_card_from_args(call.get("arguments"))
                if options_card_payload:
                    break
        approval_cards = []
        for call in tool_calls[:3]:
            if isinstance(call, dict) and call.get("name") == "ask_options":
                continue
            if not isinstance(call, dict):
                continue
            tool_name = str(call.get("name") or "tool")[:120]
            arguments = call.get("arguments")
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments) if arguments.strip() else {}
                except ValueError:
                    arguments = {"raw": arguments[:2000]}
            if not isinstance(arguments, dict):
                arguments = {"value": arguments}
            if len(json.dumps(arguments, ensure_ascii=False, default=str)) > 4000:
                # Jangan simpan blob raksasa/rahasia dari model apa
                # adanya di kartu; tandai terpotong secara eksplisit.
                arguments = {
                    "arguments_truncated": True,
                    "preview": json.dumps(arguments, ensure_ascii=False, default=str)[:1000],
                }
            card = app.state.approval_store.create(
                user_id,
                kind="model_tool_call",
                target=tool_name,
                amount_rp=None,
                content={
                    "action": "model_tool_call",
                    "tool": tool_name,
                    "arguments": arguments,
                    "provider": result.get("provider"),
                    "model": result.get("model"),
                    "simulated": False,
                },
                simulated=False,
                demo=False,
            )
            _register_approval_card(card, user_id)
            approval_cards.append(card)
            demo_backend.audit_append(
                app.state.dsn,
                user_id,
                "approval_requested",
                {
                    "approval_id": card["id"],
                    "kind": card["kind"],
                    "target": card["target"],
                    "content_hash": card["content_hash"],
                    "demo": False,
                    "simulated": False,
                },
            )
        if options_card_payload and not reply_text:
            reply_text = options_card_payload["question"]
        if not reply_text and tool_calls and not options_card_payload:
            names = ", ".join(str(call.get("name") or "tool") for call in tool_calls)
            reply_text = (
                f"Model meminta menjalankan tool: {names}. Saya buat kartu "
                "persetujuan untuk itu; tool tidak dijalankan sebelum kamu "
                "memutuskan kartu tersebut."
            )
        elif approval_cards:
            reply_text += (
                "\n\nModel juga meminta menjalankan tool; kartu persetujuan "
                "dibuat dan tool tidak dijalankan sebelum kamu memutuskannya."
            )
        if not reply_text:
            reply_text = "(Model membalas kosong. Coba kirim ulang atau ganti model di Pengaturan.)"
        if file_request is not None and not approval_cards and model_text:
            from puspa.pwa.file_generation import clean_model_file_content

            # Only the model's own words become the file. An empty
            # reply must not download the "(model membalas kosong)"
            # placeholder as if it were the requested document.
            content = clean_model_file_content(model_text, file_request)
            if content.strip():
                return _file_reply(content)
        if brain.depth in ("long", "deep") and reply_text and not approval_cards and not options_card_payload:
            passes = (
                ("kritik", ("Kritik jawabanmu sendiri sekeras mungkin: asumsi "
                 "apa yang bisa salah, sisi apa yang belum dilihat, contoh "
                 "tandingan apa yang meruntuhkannya, bagian mana yang lemah. "
                 "Lalu tulis jawaban akhir yang sudah diperbaiki dari kritik "
                 "itu. Jawaban akhir saja, polos dan jelas.")),
                ("cek_ulang", ("Cek jawaban akhir ini terhadap permintaan awal. "
                 "Perbaiki bagian yang kurang atau salah. Tulis jawaban akhir "
                 "saja, polos dan jelas, tanpa menyebut proses cek.")),
            ) if brain.depth == "deep" else (
                ("cek_ulang", ("Cek jawabanmu terhadap permintaan awal. Perbaiki "
                 "bagian yang kurang atau salah. Tulis jawaban akhir saja, "
                 "polos dan pendek, tanpa menyebut proses cek.")),
            )
            for step, instruction in passes:
                status(step)
                try:
                    checked = call_model_once(
                        _cap_model_messages([
                            *messages,
                            {"role": "assistant", "content": reply_text},
                            {"role": "user", "content": instruction},
                        ]),
                        None,
                    )
                    checked_text = (checked.get("text") or "").strip()
                    if checked_text:
                        reply_text = checked_text
                except Exception:
                    break  # jawaban terakhir tetap dipakai, tidak dikarang
        from puspa.pwa.chat_components import components_for

        components = components_for(text, reply_text)
        if options_card_payload:
            components = {**components, "card": options_card_payload}
        latency_ms = int((time.time() - started) * 1000)
        usage = {
            "provider": result.get("provider"),
            "model": result.get("model"),
            "input_tokens": result.get("input_tokens") or 0,
            "output_tokens": result.get("output_tokens") or 0,
            "cost_rp": result.get("cost_rp"),
            "latency_ms": latency_ms,
        }
        reply = _persist_message(
            user_id,
            "puspa",
            reply_text,
            {
                "demo": False,
                "simulated": False,
                "usage": usage,
                "approval": approval_cards[0] if approval_cards else None,
                "approvals": approval_cards,
                **components,
                **usage,
            },
        )
        demo_backend.audit_append(
            app.state.dsn,
            user_id,
            "agent_message",
            {**usage, "simulated": False},
        )
        app.state.event.append(
            {
                "type": "agent_message",
                "task_id": "",
                "agent_id": "puspa",
                "content": {"text": reply_text, **usage},
                "created_at": time.time(),
            }
        )
        status("selesai")
        return {
            "ok": True,
            "message": user_message,
            "reply": reply,
            "demo": False,
            "simulated": False,
            "usage": usage,
            "provider": usage["provider"],
            "model": usage["model"],
            "latency_ms": latency_ms,
            "approval": approval_cards[0] if approval_cards else None,
            "approvals": approval_cards,
            **components,
        }

    def _chat_turn(user_id, text, attachments=None, on_status=None,
                   on_token=None, streaming=False, intent_id=None, locale=None, option=None):
        from puspa.brain.secrets_guard import contains_secret, redact
        from puspa.pwa.brain_route import classify_input

        # Rahasia tidak pernah masuk memori/riwayat/model (secrets_guard Claude).
        if text and contains_secret(text):
            text = redact(text)
        # Jawaban kartu pilihan di-routing dari teksnya sendiri;
        # intent basi tidak menimpanya.
        brain = classify_input(text, None if option else intent_id, bool(attachments))
        result = _chat_turn_run(
            user_id, text, attachments, on_status=on_status,
            on_token=on_token, streaming=streaming,
            intent_id=intent_id, locale=locale, option=option,
        )
        if not isinstance(result, dict):
            return result
        result = {**result, "brain": brain.to_dict()}
        # Turn commit WAJIB tiap chat (user asli), dua jalur
        # digabung tanpa membuang salah satu:
        # 1) chat_turn: extraction fakta, working memory durable
        #    (pwa_working_memory), edge graph, catatan giliran
        #    idempoten, satu transaksi.
        # 2) memory_wiring: extraction konservatif + outcome ke
        #    ledger + durable memory + dokumen, retry/dead queue,
        #    working memory durable (working_memory_items).
        # Urutan chat_turn dulu supaya deteksi duplikat/konfliknya
        # membaca fakta sebelum jalur durable menulis faktanya.
        # User demo/showcase dilewati eksplisit: memorinya
        # simulasi berlabel, bukan fakta user asli. Gagal di jalur
        # mana pun = giliran tidak boleh mengaku sukses.
        if _is_demo(user_id):
            result["memory_commit"] = {"committed": False, "skipped": "demo"}
            return result
        from puspa.memory import chat_turn as _chat_memory

        message = result.get("message") or {}
        reply = result.get("reply") or {}
        reply_text = str(reply.get("text") or "") if isinstance(reply, dict) else ""
        turn_id = str(
            (message.get("id") if isinstance(message, dict) else None)
            or uuid.uuid4().hex
        )
        try:
            commit = _chat_memory.commit_chat_turn(
                app.state.dsn,
                user_id,
                turn_id,
                text,
                reply_text,
            )
        except Exception as exc:
            if on_status:
                on_status("gagal")
            result["ok"] = False
            result["error"] = (
                "Pesanmu sudah terkirim, tapi memori gagal disimpan. "
                "Giliran ini tidak saya anggap selesai; coba kirim lagi."
            )
            result["memory_commit"] = {
                "committed": False,
                "turn_id": turn_id,
                "error": f"{type(exc).__name__}: {exc}",
            }
            return result
        memory_commit = {
            "committed": True,
            "turn_id": turn_id,
            "already_committed": bool(commit.get("already_committed")),
            "facts": [
                {"key": f.get("key"), "action": f.get("action")}
                for f in commit.get("facts") or []
            ],
            "working_items": commit.get("working_items"),
        }
        # Jalur durable HEAD: hanya giliran selesai dengan balasan
        # (semantik aslinya); user non-UUID/balasan kosong
        # dilaporkan jujur di sub-hasil, bukan kegagalan.
        if result.get("ok") and reply_text:
            from puspa.pwa.memory_wiring import (
                commit_chat_turn as _durable_commit_chat_turn,
            )

            try:
                durable = _durable_commit_chat_turn(
                    app.state.dsn, user_id, text, reply_text
                )
            except Exception as exc:
                if on_status:
                    on_status("gagal")
                result["ok"] = False
                result["error"] = (
                    "Pesanmu sudah terkirim, tapi memori gagal disimpan. "
                    "Giliran ini tidak saya anggap selesai; coba kirim lagi. "
                    f"({exc})"
                )
                result["memory_commit"] = {
                    **memory_commit,
                    "committed": False,
                    "completed": False,
                    "durable_error": f"{type(exc).__name__}: {exc}",
                }
                return result
            memory_commit["durable"] = durable
            memory_commit["completed"] = durable.get("completed", durable)
        result["memory_commit"] = memory_commit
        return result


    def _execute_approval(user_id, card: dict, locale=None) -> dict:
        """Jalankan kartu demo/showcase lewat executor service HEAD:
        hash isi diverifikasi ulang, hasil executed/failed jujur,
        file publik showcase boleh dibaca, email lewat SMTP bila
        terpasang. Klaim atomik sekali-jalan sudah dilakukan
        ApprovalStore.decide (pending -> running) sebelum executor
        dipanggil, jadi service tidak mengklaim ulang; status kartu
        diserahkan sebagai approved (granted) ke service."""
        from puspa.workflow.executor_service import (
            ApprovalExecutorService,
            make_chat_handlers,
        )

        service = ApprovalExecutorService(
            make_chat_handlers(
                file_lookup=lambda name: app.state.generated_file_store.get_by_filename(
                    user_id, name
                ),
                showcase=_capabilities(user_id).mode.value == "showcase",
                memory_recall=lambda args: _execute_memory_recall(user_id, args),
            ),
            hash_fn=demo_backend.content_hash,
        )
        return service.execute(
            {**card, "status": "approved"}, user_id=user_id, locale=locale
        )

    def _decide_demo_approval(
        user_id, approval_id: str, approve: bool, expected_content_hash=None, locale=None
    ):
        locale = _resolve_locale(user_id, explicit=locale)

        def _executor(card, uid):
            # Satu eksekusi, dua executor digabung menurut mode:
            # - demo/showcase: executor service HEAD (status
            #   executed/failed, file publik showcase, SMTP).
            # - privat: approval_execution vault (status
            #   completed/approved/failed, hanya file generate
            #   milik user, draf email persisten / SMTP / sender).
            # decide() sudah mengklaim pending -> running secara
            # atomik, jadi aksi tidak pernah jalan dua kali.
            if _is_demo(uid) or _capabilities(uid).mode.value == "showcase":
                execution = _execute_approval(uid, card, locale)
                return {
                    "status": execution.get("status") or "failed",
                    "execution": execution,
                }
            from puspa.pwa.approval_execution import execute_approved_card

            return execute_approved_card(
                card,
                uid,
                dsn=app.state.dsn,
                locale=locale,
                memory_recall=_execute_memory_recall,
                draft_sender=getattr(app.state, "draft_sender", None),
            )

        card = app.state.approval_store.decide(
            approval_id,
            user_id,
            approve,
            expected_content_hash=expected_content_hash,
            locale=locale,
            executor=_executor,
        )
        if approve:
            execution = card.get("execution") or {}
            note = execution.get("note") or ""
            result = execution.get("result")
            if isinstance(result, str):
                detail = result
            elif isinstance(result, dict):
                detail = result.get("preview") or "; ".join(
                    str(f.get("text") or "")
                    for f in result.get("facts") or []
                    if isinstance(f, dict) and f.get("text")
                )
            else:
                detail = ""
            text = note + (f"\n\n{detail}" if detail else "")
            if text:
                _persist_message(user_id, "puspa", text,
                                 {"demo": False, "simulated": False,
                                  "approval": card, "approvals": [card]})
            demo_backend.audit_append(
                app.state.dsn, user_id,
                "approval_executed" if execution.get("executed")
                else "approval_prepared" if execution.get("prepared")
                else "approval_execution_failed",
                {"approval_id": approval_id, "kind": card["kind"],
                 "executed": bool(execution.get("executed")),
                 "prepared": bool(execution.get("prepared")),
                 "outcome": execution.get("outcome"),
                 "money_moved": False},
            )
        card = demo_backend.localize_approval_card(card, locale)
        if approval_id in app.state.approval:
            app.state.approval[approval_id]["status"] = card["status"]
            app.state.approval[approval_id]["execution"] = card.get("execution")
        else:
            _register_approval_card(card, user_id)
        app.state.fatigue_tracker.record_decision(approval_id, approved=approve)
        demo_backend.audit_append(
            app.state.dsn,
            user_id,
            "approval_granted" if approve else "approval_rejected",
            {
                "approval_id": approval_id,
                "kind": card["kind"],
                "target": card["target"],
                "amount_rp": card["amount_rp"],
                "content_hash": card["content_hash"],
                "status": card["status"],
                "execution_outcome": (card.get("execution") or {}).get("outcome"),
                "executed": bool((card.get("execution") or {}).get("executed")),
                "demo": False,
                "simulated": False,
                "money_moved": False,
            },
        )
        app.state.event.append(
            {
                "type": "approval_granted" if approve else "approval_rejected",
                "task_id": "",
                "agent_id": "puspa",
                "content": {"request_id": approval_id},
                "created_at": time.time(),
            }
        )
        return card

    def render(name: str, request: Request, context: dict | None = None):
        ctx = {"request": request, "screen": name.replace(".html", "")}
        ctx.update(context or {})
        return HTMLResponse(jinja.get_template(name).render(ctx))

    def spa_or_template(screen: str, request: Request, context: dict | None = None):
        """Serve the built SPA shell with server bootstrap, or the Jinja
        template when `dist` has not been built yet.

        The bootstrap embeds the screen's real data as
        `window.__PUSPA_BOOTSTRAP__` (schema `Bootstrap` in
        `docs/openapi-pwa.yaml`), so the SPA hydrates without an extra
        fetch and the first paint already carries live data. The JSON
        is escaped so it can never break out of its <script> tag.
        """
        index = DIST_DIR / "index.html"
        ctx = dict(context or {})
        if index.exists():
            bootstrap = {
                "screen": screen,
                "user_id": ctx.get("user_id"),
                "messages": ctx.get("message", []),
                "approvals": ctx.get("approval", []),
                "agents": ctx.get("agents", []),
                "profile": ctx.get("profile", []),
                "office": ctx.get("office"),
                "handoffs": ctx.get("handoffs", []),
                # P-03: text shared into the PWA from another app
                # (GET /share); the Chat screen prefills its draft
                # with it. Absent on every other screen.
                "shared_text": ctx.get("shared_text"),
                # Demo production-ready: UI menampilkan banner demo dan
                # tombol masuk satu klik hanya dari fakta backend ini.
                "demo": {
                    "enabled": app.state.demo_mode,
                    "is_demo_user": _is_demo(ctx.get("user_id")),
                    "label": (
                        demo_backend.demo_label(_resolve_locale(ctx.get("user_id")))
                        if _capabilities(ctx.get("user_id")).mode.value == "showcase"
                        else "Instance Privat — data milikmu sendiri"
                        if _capabilities(ctx.get("user_id")).mode.value == "private"
                        else "Hosted — akun milikmu sendiri"
                    ),
                    # Gate UI deny-by-default: form key hanya boleh
                    # mount bila bootstrap render-pertama ini eksplisit
                    # private + BYOK boleh disimpan. Tanpa field ini
                    # (shell lama dari cache SW) UI wajib menunggu
                    # /health + /api/demo/status, bukan menebak.
                    "deployment_mode": _capabilities(ctx.get("user_id")).mode.value,
                    "byok_storage_enabled": _byok_input_enabled(ctx.get("user_id")),
                    "google_login_enabled": _capabilities(None).mode.value != "showcase"
                    and bool(os.environ.get("PUSPA_GOOGLE_CLIENT_ID", "")),
                    "password_auth_enabled": _capabilities(None).mode.value == "private",
                    "registration_open": _registration_open(),
                },
            }
            payload = (
                # default=str: bootstrap values carry datetimes (the
                # memory screen's profile facts), which JSON needs as
                # ISO strings; without it /memory crashes in the SPA
                # path whenever a fact exists.
                json.dumps(bootstrap, ensure_ascii=False, default=str)
                .replace("<", "\\u003c")
                .replace(">", "\\u003e")
                .replace("&", "\\u0026")
            )
            html = index.read_text(encoding="utf-8")
            script = f"<script>window.__PUSPA_BOOTSTRAP__={payload};</script>"
            html = html.replace(BOOTSTRAP_MARKER, script, 1)
            return HTMLResponse(html)
        return render(f"{screen}.html", request, ctx)

    # -- halaman -------------------------------------------------------
    @app.get("/", response_class=HTMLResponse)
    def home(request: Request):
        return RedirectResponse("/chat")

    @app.get("/app", response_class=HTMLResponse)
    def app_entry(request: Request):
        # E-05: the SPA entry point. Unauthenticated on purpose, like
        # /masuk: it serves only the built SPA shell (no user data —
        # the bootstrap carries an empty context), and the SPA itself
        # routes an anonymous visitor to login. The image smoke test
        # requests this path and checks the React bundle is served;
        # without the built dist it falls back to the Jinja template,
        # which the smoke check rejects as "not the SPA".
        return spa_or_template("chat", request, {})

    @app.get("/masuk", response_class=HTMLResponse)
    def login(request: Request):
        # G1: the login screen is part of the SPA; "masuk.html" never
        # existed (the old template is "login.html"), so the fallback
        # renders that name.
        return spa_or_template(
            "login",
            request,
            {"client_id_ada": bool(os.environ.get("PUSPA_GOOGLE_CLIENT_ID", ""))},
        )

    # -- demo entry: stranger masuk satu klik tanpa Google -------------
    def _demo_start(request: Request):
        if not app.state.demo_mode:
            return JSONResponse({"error": "Mode demo tidak aktif di server ini."}, status_code=404)
        client_ip = _client_ip(request)
        if not app.state.demo_rate_limiter.allow(client_ip):
            return JSONResponse(
                {"error": "Terlalu banyak percobaan masuk demo. Tunggu sebentar lalu coba lagi."},
                status_code=429,
                headers={"Retry-After": str(app.state.demo_rate_limiter.retry_after(client_ip))},
            )
        guest_locale = _resolve_locale(None, request=request)
        existing = user(request)
        if existing:
            _resolve_locale(existing, explicit=guest_locale)
            # Sudah masuk (demo atau akun asli): pakai sesi yang ada,
            # jangan buat user baru dan jangan menimpa sesi operator.
            if "application/json" in request.headers.get("accept", ""):
                return {"ok": True, "redirect": "/chat", "demo": _is_demo(existing)}
            return RedirectResponse("/chat", status_code=303)
        try:
            from puspa.accounts.ports import create_session

            user_id = demo_backend.create_demo_user(dsn=app.state.dsn)
            app.state.demo_user_ids.add(str(user_id))
            # Pilihan bahasa tamu dari layar masuk ikut tersimpan di
            # akun demo ini, supaya replay/approval/riwayat menjawab
            # dalam bahasa yang sama.
            _resolve_locale(user_id, explicit=guest_locale)
            with contextlib.suppress(Exception):
                from puspa.runtime.agents import ensure_puspa_agent

                ensure_puspa_agent(user_id, dsn=app.state.dsn)
            token = create_session(user_id, "demo", dsn=app.state.dsn)
        except Exception as exc:
            return JSONResponse(
                {"error": f"Mode demo belum bisa dimulai: {type(exc).__name__}."},
                status_code=503,
            )
        from puspa.pwa.model_settings import hosted_model_configured

        _live = hosted_model_configured()
        welcome = (
            (
                "Hi, I am Puspa. Chat is live. Do not enter personal data."
                if _live
                else "Hi, I am Puspa. This public page has no real AI model yet. "
                "Do not put a real key here. Use your own Puspa with a free key "
                "or your own key. Price comparison and bill checking are not available yet."
            )
            if guest_locale == "en"
            else (
                "Halo, saya Puspa. Chat sudah live. Jangan masukkan data pribadi."
                if _live
                else "Halo, saya Puspa. Halaman publik ini belum punya model AI asli. "
                "Jangan pasang kunci asli di sini. Pakai Puspa punyamu dengan kunci "
                "gratis atau kunci milikmu. Bandingkan harga dan cek tagihan belum tersedia."
            )
        )
        _persist_message(
            user_id,
            "puspa",
            welcome,
            {
                "demo": False,
                "simulated": False,
                "label": (
                    demo_backend.demo_label(guest_locale)
                    if _capabilities(user_id).mode.value == "showcase"
                    else "Instance Privat — data milikmu sendiri"
                    if _capabilities(user_id).mode.value == "private"
                    else "Hosted — akun milikmu sendiri"
                ),
                "locale": guest_locale,
                "memory_facts": demo_backend.demo_memory_facts(guest_locale),
            },
        )
        demo_backend.audit_append(
            app.state.dsn,
            user_id,
            "task_created",
            {"demo": False, "simulated": False, "label": demo_backend.demo_label(guest_locale)},
        )
        demo_backend.audit_append(
            app.state.dsn,
            user_id,
            "agent_message",
            {"demo": False, "simulated": False, "text": "Sesi publik dimulai."},
        )
        if "application/json" in request.headers.get("accept", ""):
            response: Response = JSONResponse({"ok": True, "redirect": "/chat", "demo": True})
        else:
            response = RedirectResponse("/chat", status_code=303)
        response.set_cookie(
            "puspa_sesi",
            token,
            max_age=7 * 24 * 3600,
            httponly=True,
            samesite="lax",
            secure=request.url.scheme == "https"
            or request.headers.get("x-forwarded-proto") == "https",
        )
        return response

    def _demo_start_confirm_page(request: Request):
        """GET tidak membuat sesi (POST-only untuk efek samping).

        Tombol frontend adalah link GET /demo/start, jadi GET
        menampilkan halaman konfirmasi berisi form POST yang
        terkirim otomatis: alur tetap satu klik dari layar masuk,
        tapi GET polos (prefetch, img tag, crawler) tidak pernah
        membuat user/sesi demo. Tanpa JavaScript, tombol manual
        yang sama tetap bekerja."""
        if not app.state.demo_mode:
            return JSONResponse({"error": "Mode demo tidak aktif di server ini."}, status_code=404)
        if user(request):
            return RedirectResponse("/chat", status_code=303)
        locale = _resolve_locale(None, request=request)
        en = locale == "en"
        html = (
            f'<!doctype html><html lang="{locale}"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f"<title>{'Enter the example showcase' if en else 'Masuk Mode Demo'} — PuspaBot</title></head><body>"
            f"<main><h1>{'Public page — not available yet' if en else 'Halaman publik — belum tersedia'}</h1>"
            "<p>"
            + (
                "You enter as a guest. Add your API key in Settings to chat "
                "with a real model."
                if en
                else "Kamu akan masuk sebagai tamu. Pasang API key di Pengaturan "
                "untuk chat dengan model asli."
            )
            + "</p>"
            '<form id="demo-start" method="post" action="/demo/start">'
            f'<button type="submit">{"Continue" if en else "Lanjut"}</button></form>'
            f"<script>var f=document.getElementById('demo-start');"
            f"f.action='/demo/start?locale={locale}';f.submit();</script>"
            "</main></body></html>"
        )
        return HTMLResponse(html)

    @app.get("/demo")
    def demo_entry(request: Request):
        return _demo_start_confirm_page(request)

    @app.post("/demo")
    def demo_entry_post(request: Request):
        return _demo_start(request)

    @app.post("/demo/start")
    def demo_start(request: Request):
        return _demo_start(request)

    @app.get("/demo/start")
    def demo_start_get(request: Request):
        return _demo_start_confirm_page(request)

    @app.post("/api/logout")
    @app.post("/api/auth/logout")
    def logout(request: Request):
        """Keluar: cabut sesi server-side + hapus cookie.

        Idempoten: tanpa sesi pun balas ok, supaya UI tidak
        terjebak. Token lama tidak bisa dipakai lagi setelah ini."""
        # Key BYOK sesi (showcase) ikut mati saat logout, tidak
        # menunggu kedaluwarsa 2 jam di memori server.
        with contextlib.suppress(Exception):
            _uid = user(request)
            if _uid is not None:
                app.state.session_byok_keys.pop(str(_uid), None)
        token = request.cookies.get("puspa_sesi")
        if token:
            with contextlib.suppress(Exception):
                from puspa.accounts.ports import revoke_session

                revoke_session(token, dsn=app.state.dsn)
        response = JSONResponse({"ok": True})
        response.delete_cookie("puspa_sesi", httponly=True, samesite="lax")
        return response

    @app.get("/api/demo/status")
    def demo_status(request: Request):
        user_id = user(request)
        locale = _resolve_locale(user_id, request=request)
        selection, ready, _kind = _model_state(user_id) if user_id else (None, False, "none")
        return {
            "demo_mode": app.state.demo_mode,
            "authenticated": bool(user_id),
            "is_demo_user": _is_demo(user_id),
            "label": (
                demo_backend.demo_label(locale)
                if _capabilities(user_id).mode.value == "showcase"
                else "Instance Privat — data milikmu sendiri"
                if _capabilities(user_id).mode.value == "private"
                else "Hosted — akun milikmu sendiri"
            ),
            "model_ready": ready,
            "has_byok_key": bool(selection and selection.has_byok_key),
            "vault_ready": _vault_ready(),
            "byok_storage_enabled": _byok_input_enabled(user_id),
            "deployment_mode": _capabilities(user_id).mode.value,
            "password_auth_enabled": _capabilities(None).mode.value == "private",
            "registration_open": _registration_open(),
            "locale": locale,
            "memory_facts": demo_backend.demo_memory_facts(locale) if _is_demo(user_id) else [],
            "intents": [
                {
                    "id": "price",
                    "label": "Compare prices for Sony WF-1000XM5 earbuds"
                    if locale == "en"
                    else "Bandingkan harga Sony WF-1000XM5",
                },
                {
                    "id": "bills",
                    "label": "Check and prepare my PLN/PDAM bills"
                    if locale == "en"
                    else "Cek & siapkan bayar PLN/PDAM",
                },
                {
                    "id": "audit",
                    "label": "See how Puspa keeps you safe"
                    if locale == "en"
                    else "Lihat keamanan & audit ledger",
                },
            ],
            "schema_error": app.state.demo_schema_error,
        }

    # -- auth password instance privat ----------------------------------
    # Argon2id sudah ada di puspa.accounts.ports (create_user /
    # authenticate); yang ditambah di sini hanya permukaan HTTP-nya.
    # Aturan aman (deny-by-default):
    # - Hanya mode private. Showcase (demo_mode / user demo) dan
    #   hosted menolak: akun password tidak boleh lahir di showcase
    #   bersama lalu lolos dari allowlist demo, dan hosted
    #   multi-tenant adalah deploy terpisah.
    # - Register hanya bootstrap pemilik pertama. Setelah ada user
    #   non-demo, register tertutup kecuali operator eksplisit
    #   menyalakan PUSPA_ALLOW_REGISTRATION=1. Instance privat yang
    #   terekspos tidak boleh bisa didaftari orang asing menjadi
    #   operator (capability private = computer/admin).
    # - JSON saja + Origin se-host bila ada (anti login-CSRF form),
    #   rate limit per IP, error login generik yang sama untuk
    #   email-tidak-dikenal dan password-salah, sesi cookie httpOnly
    #   baru setiap login/register (sesi lama dicabut).
    def _registration_allowed_env() -> bool:
        return os.environ.get("PUSPA_ALLOW_REGISTRATION", "").strip().lower() in (
            "1",
            "true",
            "yes",
            "on",
        )

    def _ensure_auth_schema() -> bool:
        if app.state.auth_schema_ready:
            return True
        try:
            from puspa.migrations import apply_migrations

            apply_migrations(app.state.dsn)
            demo_backend.ensure_demo_schema(app.state.dsn)
        except Exception:
            return False
        app.state.auth_schema_ready = True
        return True

    def _non_demo_user_count() -> int | None:
        try:
            from puspa.accounts.ports import _connect

            with _connect(app.state.dsn) as conn, conn.cursor() as cur:
                cur.execute(
                    "SELECT COUNT(*) FROM users u"
                    " LEFT JOIN pwa_demo_users d ON d.user_id = CAST(u.id AS TEXT)"
                    " WHERE d.user_id IS NULL"
                )
                return int(cur.fetchone()[0])
        except Exception:
            return None

    def _registration_open() -> bool:
        if _capabilities(None).mode.value != "private":
            return False
        if _registration_allowed_env():
            return True
        count = _non_demo_user_count()
        # DB belum termigrasi (instance fresh) = belum ada pemilik.
        return count is None or count == 0

    def _auth_gate(request: Request):
        """None bila boleh lanjut; JSONResponse penolakan bila tidak."""
        if _capabilities(None).mode.value != "private":
            return JSONResponse(
                {
                    "ok": False,
                    "error_kind": "password_auth_disabled",
                    "error": (
                        "Login password hanya tersedia di instance privat "
                        "milikmu sendiri, bukan di showcase/hosted ini."
                    ),
                },
                status_code=403,
            )
        if "application/json" not in request.headers.get("content-type", ""):
            return JSONResponse(
                {"ok": False, "error": "Kirim JSON {email, password}."},
                status_code=415,
            )
        origin = request.headers.get("origin", "")
        if origin:
            from urllib.parse import urlparse

            if urlparse(origin).netloc != request.headers.get("host", ""):
                return JSONResponse({"ok": False, "error": "Origin tidak cocok."}, status_code=403)
        client_ip = _client_ip(request)
        if not app.state.auth_rate_limiter.allow(client_ip):
            return JSONResponse(
                {
                    "ok": False,
                    "error": "Terlalu banyak percobaan. Tunggu sebentar lalu coba lagi.",
                },
                status_code=429,
                headers={"Retry-After": str(app.state.auth_rate_limiter.retry_after(client_ip))},
            )
        return None

    async def _auth_credentials(request: Request):
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}
        email = str(body.get("email") or "").strip().lower()
        password = body.get("password")
        return email, password if isinstance(password, str) else ""

    def _start_password_session(request: Request, user_id, status_code: int):
        from puspa.accounts.ports import create_session, revoke_session

        old_token = request.cookies.get("puspa_sesi")
        if old_token:
            with contextlib.suppress(Exception):
                revoke_session(old_token, dsn=app.state.dsn)
        with contextlib.suppress(Exception):
            from puspa.runtime.agents import ensure_puspa_agent

            ensure_puspa_agent(user_id, dsn=app.state.dsn)
        app.state.non_demo_user_ids.add(str(user_id))
        token = create_session(user_id, "password", dsn=app.state.dsn)
        response = JSONResponse(
            {"ok": True, "user_id": str(user_id), "redirect": "/chat"},
            status_code=status_code,
        )
        response.set_cookie(
            "puspa_sesi",
            token,
            max_age=30 * 24 * 3600,
            httponly=True,
            samesite="lax",
            secure=request.url.scheme == "https"
            or request.headers.get("x-forwarded-proto") == "https",
        )
        return response

    @app.post("/api/auth/register")
    async def auth_register(request: Request):
        gate = _auth_gate(request)
        if gate is not None:
            return gate
        if user(request):
            return JSONResponse(
                {"ok": False, "error": "Kamu sudah masuk. Keluar dulu untuk mendaftar."},
                status_code=409,
            )
        email, password = await _auth_credentials(request)
        if not _valid_email(email):
            return JSONResponse({"ok": False, "error": "Email tidak valid."}, status_code=400)
        if not 10 <= len(password) <= 256:
            return JSONResponse(
                {"ok": False, "error": "Password minimal 10 karakter."},
                status_code=400,
            )
        if not _ensure_auth_schema():
            return JSONResponse(
                {"ok": False, "error": "Server belum siap. Coba lagi nanti."},
                status_code=503,
            )
        from starlette.concurrency import run_in_threadpool

        from puspa.accounts.ports import DuplicateEmailError, create_user

        def _register_sync():
            # Kunci proses-lokal: dua register bersamaan tidak boleh
            # sama-sama lolos cek bootstrap "belum ada pemilik".
            with app.state.auth_register_lock:
                if not _registration_open():
                    return None, "closed"
                try:
                    return create_user(email, password, dsn=app.state.dsn), None
                except DuplicateEmailError:
                    return None, "duplicate"
                except ValueError:
                    return None, "invalid"

        user_id, error_kind = await run_in_threadpool(_register_sync)
        if error_kind == "closed":
            return JSONResponse(
                {
                    "ok": False,
                    "error_kind": "registration_closed",
                    "error": (
                        "Pendaftaran tertutup: instance privat ini sudah "
                        "punya pemilik. Masuk dengan akun pemilik."
                    ),
                },
                status_code=403,
            )
        if error_kind == "duplicate":
            return JSONResponse(
                {"ok": False, "error": "Email sudah terdaftar. Coba masuk."},
                status_code=409,
            )
        if error_kind is not None:
            return JSONResponse(
                {"ok": False, "error": "Email atau password tidak valid."},
                status_code=400,
            )
        return _start_password_session(request, user_id, 201)

    @app.post("/api/auth/login")
    async def auth_login(request: Request):
        gate = _auth_gate(request)
        if gate is not None:
            return gate
        email, password = await _auth_credentials(request)
        if not _valid_email(email) or not password or len(password) > 256:
            return JSONResponse(
                {"ok": False, "error": "Email atau password salah."}, status_code=401
            )
        if not _ensure_auth_schema():
            return JSONResponse(
                {"ok": False, "error": "Server belum siap. Coba lagi nanti."},
                status_code=503,
            )
        from starlette.concurrency import run_in_threadpool

        from puspa.accounts.ports import AuthError, authenticate

        try:
            user_id = await run_in_threadpool(authenticate, email, password, dsn=app.state.dsn)
        except AuthError:
            return JSONResponse(
                {"ok": False, "error": "Email atau password salah."}, status_code=401
            )
        if _is_demo(user_id):
            # Akun demo password-nya acak dan dibuang; jalur password
            # tidak pernah untuk user demo.
            return JSONResponse(
                {"ok": False, "error": "Email atau password salah."}, status_code=401
            )
        return _start_password_session(request, user_id, 200)

    @app.get("/auth/google")
    def auth_google(request: Request, desktop_port: int | None = None):
        from puspa.auth.google_oauth import build_auth_url

        if _capabilities(None).mode.value == "showcase":
            # Showcase publik hanya simulasi demo; login Google di
            # sana akan membuat user non-demo yang lolos allowlist
            # demo (P0 18 Dec 2026).
            return JSONResponse(
                {"error": "Login Google tidak tersedia di showcase demo."},
                status_code=403,
            )

        client_id = os.environ.get("PUSPA_GOOGLE_CLIENT_ID", "")
        # COW-10: no env override -> derive the redirect from the
        # request's own base URL, so a desktop backend on a random
        # free port gets its own loopback redirect (Google allows
        # any port on loopback redirect URIs) instead of port 8000.
        redirect = os.environ.get("PUSPA_GOOGLE_REDIRECT_URI") or (
            str(request.base_url).rstrip("/") + "/auth/google/callback"
        )
        if not client_id:
            return JSONResponse(
                {"error": render_server_line("error.google_login_not_configured")},
                status_code=503,
            )
        if desktop_port is not None and not 1024 <= desktop_port <= 65535:
            return JSONResponse({"error": "desktop_port tidak valid"}, status_code=400)
        auth = build_auth_url(client_id, redirect)
        # COW-10: the PKCE verifier + state ride in an httpOnly
        # cookie so the callback can verify the round trip; a
        # desktop login also carries the app's loopback port, so
        # the callback can hand the login back to the native app.
        response = RedirectResponse(auth["url"])
        response.set_cookie(
            "puspa_oauth",
            json.dumps(
                {
                    "state": auth["state"],
                    "code_verifier": auth["code_verifier"],
                    "desktop_port": desktop_port,
                }
            ),
            max_age=600,
            httponly=True,
            samesite="lax",
        )
        return response

    @app.get("/auth/google/callback")
    def auth_callback(request: Request, code: str = "", state: str = ""):
        if _capabilities(None).mode.value == "showcase":
            return JSONResponse(
                {"error": "Login Google tidak tersedia di showcase demo."},
                status_code=403,
            )
        from puspa.auth.google_oauth import (
            OAuthError,
            complete_google_login,
            fetch_jwks,
            google_client_secret,
        )

        try:
            saved = json.loads(request.cookies.get("puspa_oauth", "{}"))
        except json.JSONDecodeError:
            saved = {}
        if not code or not state or saved.get("state") != state:
            return JSONResponse(
                {"error": render_server_line("error.oauth_state_mismatch")},
                status_code=400,
            )
        client_id = os.environ.get("PUSPA_GOOGLE_CLIENT_ID", "")
        # COW-10: same rule as /auth/google above — the token
        # exchange must use the redirect URI the browser was sent
        # with, i.e. this backend's own base URL when no env
        # override is set.
        redirect = os.environ.get("PUSPA_GOOGLE_REDIRECT_URI") or (
            str(request.base_url).rstrip("/") + "/auth/google/callback"
        )
        try:
            secret = google_client_secret()
        except OAuthError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        try:
            jwks = fetch_jwks(app.state.google_http_client)
            login = complete_google_login(
                code,
                saved["code_verifier"],
                client_id,
                secret,
                redirect,
                jwks,
                device_label="desktop" if saved.get("desktop_port") else "web",
                http_client=app.state.google_http_client,
                dsn=app.state.dsn,
            )
        except OAuthError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        desktop_port = saved.get("desktop_port")
        if desktop_port:
            # COW-10: desktop login — the browser never gets the
            # session cookie. Instead the app gets a one-time code
            # on its loopback listener and exchanges it for a
            # session token at POST /api/desktop/session. The code
            # is single-use and lives 5 minutes; the session token
            # itself never travels in a URL.
            one_time = secrets.token_urlsafe(32)
            app.state.desktop_codes[one_time] = (login["user_id"], time.time() + 300)
            response = RedirectResponse(
                f"http://127.0.0.1:{desktop_port}/puspabot-callback?code={one_time}"
            )
        else:
            response = RedirectResponse("/masuk")
            response.set_cookie(
                "puspa_sesi",
                login["session_token"],
                max_age=30 * 24 * 3600,
                httponly=True,
                samesite="lax",
            )
        response.delete_cookie("puspa_oauth")
        return response

    @app.post("/api/desktop/session")
    async def exchange_desktop_session(request: Request):
        # COW-10: exchange a one-time desktop login code (minted by
        # the Google callback) for a session token. The code is
        # consumed on first use, valid or expired.
        from puspa.accounts.ports import create_session

        try:
            body = await request.json()
        except json.JSONDecodeError:
            body = {}
        code = (body.get("code") or "").strip()
        entry = app.state.desktop_codes.pop(code, None)
        if entry is None:
            return JSONResponse({"error": "kode tidak dikenal"}, status_code=401)
        user_id, expires_at = entry
        if time.time() > expires_at:
            return JSONResponse({"error": "kode kedaluwarsa"}, status_code=401)
        token = create_session(user_id, "desktop", dsn=app.state.dsn)
        return {"ok": True, "session_token": token, "user_id": user_id}

    for screen in SCREENS:

        def _create_page(screen=screen):
            def page(request: Request):
                user_id = need_user(request)
                if user_id is None:
                    return RedirectResponse("/masuk")
                return spa_or_template(screen, request, _context_screen(screen, user_id))

            return page

        app.get(f"/{screen}", response_class=HTMLResponse)(_create_page())

    # -- G32 WebUI lite + trial (BEGIN: lite-mode wiring, do not move) --
    from puspa.pwa import lite as lite_mode

    app.state.trial_secret = secrets.token_urlsafe(32)

    def _trial_state_for(request: Request, user_id: str):
        token = lite_mode.decode_trial_cookie(request.cookies.get(lite_mode.TRIAL_COOKIE))
        return lite_mode.check_trial(user_id, secret=app.state.trial_secret, token=token)

    @app.get("/trial", response_class=HTMLResponse)
    def trial_page(request: Request):
        user_id = need_user(request)
        if user_id is None:
            return RedirectResponse("/masuk")
        state = _trial_state_for(request, user_id)
        return render(
            "trial.html",
            request,
            {
                "user_id": user_id,
                "trial": state.to_dict(),
                "message": app.state.chat[user_id],
                "upgrade_url": lite_mode.upgrade_url(),
                "error": request.query_params.get("error", ""),
            },
        )

    @app.post("/trial/start")
    def trial_start(request: Request):
        user_id = need_user(request)
        if user_id is None:
            return RedirectResponse("/masuk")
        secret = app.state.trial_secret
        existing = _trial_state_for(request, user_id)
        if existing.status in ("active", "grace") and existing.entitlement is not None:
            # Already trialling: reuse the presented entitlement,
            # never mint a second trial.
            entitlement = existing.entitlement
        elif (
            lite_mode.prior_trial_entitlement(
                user_id,
                secret=secret,
                token=lite_mode.decode_trial_cookie(request.cookies.get(lite_mode.TRIAL_COOKIE)),
            )
            is not None
        ):
            # A previous trial token is still presented (expired):
            # one trial per user, send them to the upgrade offer.
            return RedirectResponse("/trial?error=trial_already_used", status_code=303)
        else:
            try:
                entitlement = lite_mode.start_trial(
                    user_id,
                    machine_id=lite_mode.machine_id_for_user(user_id),
                    secret=secret,
                )
            except ValueError:
                return RedirectResponse("/trial?error=trial_unavailable", status_code=303)
        response = RedirectResponse("/trial", status_code=303)
        response.set_cookie(
            lite_mode.TRIAL_COOKIE,
            lite_mode.encode_trial_cookie(entitlement),
            max_age=lite_mode.trial_cookie_max_age(),
            httponly=True,
            samesite="lax",
        )
        return response

    @app.post("/trial/chat")
    async def trial_chat(request: Request, text: str = Form(...)):
        # Plain-HTML chat post for the lite trial page (no htmx, no
        # JS needed): same message + event shape as /api/chat, then
        # back to the trial page.
        user_id = need_user(request)
        if user_id is None:
            return RedirectResponse("/masuk")
        state = _trial_state_for(request, user_id)
        if state.status not in ("active", "grace"):
            return RedirectResponse("/trial", status_code=303)
        message = {"sender": "users", "text": text, "created_at": time.time()}
        app.state.chat[user_id].append(message)
        app.state.event.append(
            {
                "type": "user_message",
                "task_id": "",
                "agent_id": "puspa",
                "content": {"sender": user_id, "text": text},
                "created_at": time.time(),
            }
        )
        return RedirectResponse("/trial", status_code=303)

    def _context_screen(screen: str, user_id: str) -> dict:
        return context_screen(app, screen, user_id, _chat_history)

    # -- G32 WebUI lite + trial (END) -----------------------------------

    # -- SSE: update live dari proyeksi Buku Kerja ----------------------
    @app.get("/sse")
    def sse(request: Request):
        user_id = user(request)
        if user_id is None:
            return JSONResponse(
                {"error": render_server_line("error.not_logged_in")}, status_code=401
            )

        def aliran():
            from puspa.evidence.projections import office as office_projection

            visible = (
                app.state.event
                if _capabilities(user_id).can_operator_admin
                else [e for e in app.state.event if str(e.get("user_id") or "") == str(user_id)]
            )
            yield f"data: {json.dumps({'type': 'office', 'content': office_projection(visible)}, ensure_ascii=False)}\n\n"
            # P-05: the same stream carries room activity, filtered
            # to the rooms this user belongs to — the Rooms screen
            # refreshes when one arrives. Membership is checked
            # here, so a removed member stops seeing a room's
            # activity the moment their membership is gone.
            try:
                from puspa.rooms import RoomStore

                mine = {room.id for room in RoomStore(app.state.dsn).list_rooms_for_user(user_id)}
                for event in app.state.event:
                    if event.get("type") == "room_activity" and event.get("room_id") in mine:
                        yield (
                            "data: "
                            + json.dumps(
                                {
                                    "type": "room_activity",
                                    "room_activity": {
                                        "room_id": event.get("room_id"),
                                        "kind": event.get("kind"),
                                        "actor": event.get("actor"),
                                        "summary": event.get("summary"),
                                        "created_at": event.get("created_at"),
                                    },
                                    "created_at": time.time(),
                                },
                                ensure_ascii=False,
                            )
                            + "\n\n"
                        )
            except (*_db_Error, ValueError, TypeError, KeyError, AttributeError):
                # Room activity is best effort: the office frame
                # above already went out, and the stream must not
                # die because the room lookup failed. The narrowed
                # failure modes are the room lookup itself (a
                # database error, or an invalid user id) and the
                # frame encoding (a malformed event or row, or a
                # value json cannot encode).
                pass
            yield f"data: {json.dumps({'type': 'heartbeat', 'created_at': time.time()}, ensure_ascii=False)}\n\n"

        return StreamingResponse(
            aliran(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"}
        )

    # -- G31: serve modes — operator status (local mode only) -----------
    # The Office screen polls this endpoint for its operator panels.
    # In local mode the payload is pairing + gateway + live log, all
    # read from the live objects above; in hosted mode it carries
    # operator_panels=false and null panels, and the client hides the
    # panels. Login is required either way: the operator surface is
    # for the logged-in machine owner.
    @app.get("/api/operator/status")
    def operator_status_endpoint(request: Request):
        user_id = need_user(request)
        if user_id is None:
            return JSONResponse(
                {"error": render_server_line("error.not_logged_in")}, status_code=401
            )
        from puspa.observability.health import observability_block
        from puspa.pwa.serve_modes import operator_status

        if not _capabilities(user_id).can_operator_admin:
            return {
                "mode": _capabilities(user_id).mode.value,
                "operator_panels": False,
                "pairing": None,
                "gateway": None,
                "log": [],
                "observability": None,
            }

        # E-18: the same observability block /health serves.
        block = None
        with contextlib.suppress(Exception):
            block = observability_block()
        return operator_status(
            app.state.serve_mode,
            pairing_store=app.state.pairing_store,
            gateway=app.state.gateway,
            decision_log=app.state.gateway_log,
            recent_events=app.state.event,
            embedding=getattr(app.state, "embedding_health", None),
            observability=block,
        )

    # -- end G31 ---------------------------------------------------------

    # -- AST-10: local admin dashboard page ------------------------------
    # Jinja-only on purpose, like /trial: the admin screen must work
    # with no React build, and it is an operator surface, not a user
    # screen. Login required; in hosted mode the surface does not
    # exist here (the hosted operator panel lives in the private
    # cloud backend), so it answers 403 with that reason instead of
    # a redirect. The page is server-rendered from the same readers
    # the /api/admin/* endpoints serve, so the numbers on the page
    # and the numbers from the API cannot disagree.
    @app.get("/admin", response_class=HTMLResponse)
    def admin_page(request: Request):
        user_id = need_user(request)
        if user_id is None:
            return RedirectResponse("/masuk")
        from puspa.pwa import admin_api
        from puspa.pwa.serve_modes import operator_panels_visible

        if not operator_panels_visible(app.state.serve_mode):
            return HTMLResponse(admin_api.HOSTED_REFUSAL, status_code=403)
        return render(
            "admin.html",
            request,
            {
                "user_id": user_id,
                "admin": admin_api.admin_page_context(app, user_id),
            },
        )

    # -- end AST-10 ------------------------------------------------------

    # -- E-14: health endpoint (plan 7.4) --------------------------------
    # Public and login-free (see puspa/hosting/service_allow.py):
    # it reports whether the server is up and whether its embedding
    # subsystem runs degraded. Always 200 while the server is up;
    # the status field carries ok / degraded.
    @app.get("/health")
    def health_endpoint():
        from puspa.observability.health import observability_block
        from puspa.pwa.health import build_health_payload

        # E-18: the same observability block the operator surface
        # serves, so /health and the operator status never disagree
        # about the alarms.
        block = None
        with contextlib.suppress(Exception):
            block = observability_block()
        payload = build_health_payload(
            app.state.embedding_health,
            serve_mode=app.state.serve_mode,
            observability=block,
        )
        # Mode + kesiapan vault sebagai boolean saja; detail
        # konfigurasi hanya di log operator, bukan health publik.
        payload["deployment_mode"] = _capabilities(None).mode.value
        payload["vault_ready"] = _vault_ready()
        payload["byok_storage_enabled"] = _byok_input_enabled(None)
        if payload["deployment_mode"] != "private":
            # Health publik showcase/hosted: status + boolean saja,
            # tanpa detail observability/embedding/serve_mode
            # (temuan live 18 Dec 2026).
            payload = {
                "status": payload["status"],
                "deployment_mode": payload["deployment_mode"],
                "vault_ready": payload["vault_ready"],
                "byok_storage_enabled": payload["byok_storage_enabled"],
            }
        return payload

    # -- end E-14 --------------------------------------------------------

    # -- panel Bukti -----------------------------------------------------
    @app.get("/bukti/{evidence_id}", response_class=HTMLResponse)
    def panel_evidence(request: Request, evidence_id: str):
        user_id = need_user(request)
        if user_id is None:
            return RedirectResponse("/masuk")
        operator = _capabilities(user_id).can_operator_admin
        evidence = next(
            (
                b
                for b in app.state.event
                if b.get("type") == "evidence_recorded"
                and (b.get("content") or {}).get("evidence_id") == evidence_id
                and (
                    operator
                    or str(b.get("user_id") or "") == str(user_id)
                    or str((b.get("content") or {}).get("user_id") or "") == str(user_id)
                )
            ),
            None,
        )
        return render(
            "panel_evidence.html",
            request,
            {
                "evidence": (evidence or {}).get("content") if evidence else None,
                "evidence_id": evidence_id,
            },
        )

    # -- API -------------------------------------------------------------
    def _chat_rate_limited(request: Request):
        client_ip = _client_ip(request)
        if app.state.chat_rate_limiter.allow(client_ip):
            return None
        return JSONResponse(
            {"error": "Terlalu banyak pesan dalam waktu singkat. Tunggu sebentar lalu coba lagi."},
            status_code=429,
            headers={"Retry-After": str(app.state.chat_rate_limiter.retry_after(client_ip))},
        )

    def _option_from(option_id, option_question):
        """Marker jawaban kartu pilihan dari klien, divalidasi.

        id "other" = input bebas "Lainnya"; id lain = tombol preset.
        Tanpa id yang sah ini bukan jawaban kartu (None), dan chat
        biasa tidak berubah. Pertanyaan dipotong 300 karakter —
        cukup untuk konteks routing/model dan kunci kartu sesudah
        restart, bukan tempat menumpuk teks bebas."""
        oid = str(option_id or "").strip()[:64]
        if not oid or not all(c.isalnum() or c in "-_" for c in oid):
            return None
        return {"id": oid, "question": str(option_question or "").strip()[:300]}

    @app.post("/api/chat")
    async def send_chat(
        request: Request,
        text: str = Form(""),
        intent: str = Form(""),
        locale: str = Form(""),
        option_id: str = Form(""),
        option_question: str = Form(""),
        files: Annotated[list[UploadFile] | None, File()] = None,
    ):
        user_id = need_user(request)
        if user_id is None:
            return JSONResponse(
                {"error": render_server_line("error.not_logged_in")}, status_code=401
            )
        limited = _chat_rate_limited(request)
        if limited is not None:
            return limited
        # JSON body diterima juga (klien SPA baru); form lama tetap jalan.
        if "application/json" in request.headers.get("content-type", ""):
            try:
                body = await request.json()
            except Exception:
                body = {}
            if isinstance(body, dict):
                text = str(body.get("text") or text or "")
                locale = str(body.get("locale") or locale or "")
                intent = str(body.get("intent") or intent or "")
                option_id = str(body.get("option_id") or option_id or "")
                option_question = str(body.get("option_question") or option_question or "")
        # COW-19: a message may carry files (photo, recording,
        # document) as well as text. Each file is validated and
        # stored as an attachment on the message; a refused file
        # fails the whole send loudly, so a message never claims
        # an attachment it does not have.
        from puspa.multimodal.attachments import AttachmentError

        attachments: list[dict] = []
        if files and len(files) > 5:
            return JSONResponse({"error": "Maksimal 5 berkas per pesan."}, status_code=400)
        for upload in files or []:
            # Baca berchunk dengan cap: berkas raksasa ditolak tanpa
            # pernah utuh di memori (batas attachment 10 MB).
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = await upload.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > 10 * 1024 * 1024:
                    return JSONResponse(
                        {"error": "Berkas melebihi batas 10 MB."},
                        status_code=413,
                    )
                chunks.append(chunk)
            content = b"".join(chunks)
            try:
                attachment = request.app.state.attachment_store.store_bytes(
                    user_id,
                    content,
                    upload.content_type or "",
                    filename=upload.filename,
                )
            except AttachmentError as exc:
                return JSONResponse({"error": str(exc)}, status_code=400)
            attachments.append(attachment.to_public_dict())
        if not text.strip() and not attachments:
            return JSONResponse(
                {"error": "Pesan kosong. Tulis pesan dulu, lalu kirim."}, status_code=400
            )
        from starlette.concurrency import run_in_threadpool

        resolved = _resolve_locale(user_id, explicit=locale, request=request)
        return await run_in_threadpool(
            _chat_turn,
            user_id,
            text,
            attachments,
            intent_id=intent,
            locale=resolved,
            option=_option_from(option_id, option_question),
        )

    @app.post("/api/chat/stream")
    async def stream_chat(request: Request):
        """SSE: status nyata (diterima/memanggil_model/selesai), token
        model asli bila provider mendukung stream, lalu payload final
        yang sama bentuknya dengan POST /api/chat."""
        user_id = need_user(request)
        if user_id is None:
            return JSONResponse(
                {"error": render_server_line("error.not_logged_in")}, status_code=401
            )
        limited = _chat_rate_limited(request)
        if limited is not None:
            return limited
        text = ""
        stream_locale = ""
        stream_intent = ""
        stream_option_id = ""
        stream_option_question = ""
        if "application/json" in request.headers.get("content-type", ""):
            try:
                body = await request.json()
            except Exception:
                body = {}
            if isinstance(body, dict):
                text = str(body.get("text") or "")
                stream_locale = str(body.get("locale") or "")
                stream_intent = str(body.get("intent") or "")
                stream_option_id = str(body.get("option_id") or "")
                stream_option_question = str(body.get("option_question") or "")
        else:
            form = await request.form()
            # Jalur stream teks-saja: berkas/gambar tidak boleh drop
            # diam-diam. Tolak jujur; lampiran lewat POST /api/chat.
            if form.get("files") or form.get("file"):
                return JSONResponse(
                    {
                        "error": (
                            "Lampiran belum bisa lewat chat streaming. "
                            "Kirim gambar/berkas lewat chat biasa."
                        )
                    },
                    status_code=400,
                )
            text = str(form.get("text") or "")
            stream_locale = str(form.get("locale") or "")
            stream_intent = str(form.get("intent") or "")
            stream_option_id = str(form.get("option_id") or "")
            stream_option_question = str(form.get("option_question") or "")
        if not text.strip():
            return JSONResponse(
                {"error": "Pesan kosong. Tulis pesan dulu, lalu kirim."}, status_code=400
            )

        import queue
        import threading

        events: queue.Queue = queue.Queue()

        def run_turn():
            try:
                payload = _chat_turn(
                    user_id,
                    text,
                    intent_id=stream_intent or None,
                    option=_option_from(stream_option_id, stream_option_question),
                    locale=_resolve_locale(user_id, explicit=stream_locale, request=request),
                    on_status=lambda step: events.put(("status", {"step": step})),
                    on_token=lambda piece: events.put(("token", {"text": piece})),
                    streaming=True,
                )
                events.put(("final", payload))
            except Exception as exc:  # jangan biarkan stream menggantung
                events.put(("error", {"error": f"Chat gagal: {type(exc).__name__}."}))

        threading.Thread(target=run_turn, daemon=True).start()

        def aliran():
            while True:
                try:
                    kind, payload = events.get(timeout=30)
                except queue.Empty:
                    yield f"data: {json.dumps({'type': 'heartbeat', 'created_at': time.time()})}\n\n"
                    continue
                yield (
                    "data: "
                    + json.dumps({"type": kind, **payload}, ensure_ascii=False, default=str)
                    + "\n\n"
                )
                if kind in ("final", "error"):
                    break

        return StreamingResponse(
            aliran(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/chat/messages")
    def list_chat_messages(request: Request):
        # Riwayat persisten per user (bertahan refresh + restart),
        # digabung pesan in-memory lama (kartu/widget) tanpa duplikat.
        user_id = need_user(request)
        if user_id is None:
            return JSONResponse(
                {"error": render_server_line("error.not_logged_in")}, status_code=401
            )
        return {"messages": _chat_history(user_id)}

    @app.get("/api/chat/generated-files/{file_id}")
    def download_generated_file(request: Request, file_id: str):
        user_id = need_user(request)
        if user_id is None:
            return JSONResponse(
                {"error": render_server_line("error.not_logged_in")}, status_code=401
            )
        generated = app.state.generated_file_store.get(user_id, file_id)
        if generated is None:
            return JSONResponse({"error": "File tidak ditemukan."}, status_code=404)
        import re as _re

        from fastapi.responses import Response as _Response

        safe_name = _re.sub(r"[^A-Za-z0-9._-]", "_", generated["filename"]) or "puspa-file"
        return _Response(
            generated["content"].encode("utf-8"),
            media_type=f'{generated["mime_type"]}; charset=utf-8',
            headers={
                "Content-Disposition": f'attachment; filename="{safe_name}"',
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "private, no-store",
            },
        )

    # -- demo approvals + audit -----------------------------------------
    @app.get("/api/demo/approvals")
    def list_demo_approvals(request: Request):
        user_id = need_user(request)
        if user_id is None:
            return JSONResponse(
                {"error": render_server_line("error.not_logged_in")}, status_code=401
            )
        locale = _resolve_locale(user_id, request=request)
        return {
            "approvals": [
                demo_backend.localize_approval_card(card, locale)
                for card in app.state.approval_store.list(user_id)
            ],
            "locale": locale,
        }

    @app.get("/api/demo/approvals/{approval_id}")
    def get_demo_approval(request: Request, approval_id: str):
        user_id = need_user(request)
        if user_id is None:
            return JSONResponse(
                {"error": render_server_line("error.not_logged_in")}, status_code=401
            )
        card = app.state.approval_store.get(approval_id, user_id)
        if card is None:
            return JSONResponse({"error": "Kartu persetujuan tidak ditemukan."}, status_code=404)
        locale = _resolve_locale(user_id, request=request)
        return {"approval": demo_backend.localize_approval_card(card, locale), "locale": locale}

    @app.post("/api/demo/approvals/{approval_id}/decide")
    async def decide_demo_approval(request: Request, approval_id: str):
        user_id = need_user(request)
        if user_id is None:
            return JSONResponse(
                {"error": render_server_line("error.not_logged_in")}, status_code=401
            )
        approve = None
        expected_hash = None
        if "application/json" in request.headers.get("content-type", ""):
            try:
                body = await request.json()
            except Exception:
                body = {}
            if isinstance(body, dict) and "approve" in body:
                approve = bool(body["approve"])
            if isinstance(body, dict):
                raw_hash = body.get("content_hash") or body.get("expected_content_hash")
                if isinstance(raw_hash, str) and raw_hash:
                    expected_hash = raw_hash
        if approve is None:
            form = await request.form()
            raw = str(form.get("approve") or "").lower()
            if raw in ("ya", "true", "1", "setujui", "approve"):
                approve = True
            elif raw in ("tidak", "false", "0", "tolak", "reject"):
                approve = False
        if approve is None:
            return JSONResponse(
                {"error": "Kirim approve=true (setujui) atau approve=false (tolak)."},
                status_code=400,
            )
        try:
            card = _decide_demo_approval(
                user_id,
                approval_id,
                approve,
                expected_hash,
                locale=_resolve_locale(user_id, request=request),
            )
        except demo_backend.ApprovalError as exc:
            return JSONResponse({"error": str(exc)}, status_code=exc.status)
        return {"ok": True, "status": card["status"], "approval": card}

    @app.get("/api/audit/verify")
    def audit_verify_endpoint(request: Request):
        user_id = need_user(request)
        if user_id is None:
            return JSONResponse(
                {"error": render_server_line("error.not_logged_in")}, status_code=401
            )
        return demo_backend.audit_verify(
            app.state.dsn, user_id, _resolve_locale(user_id, request=request)
        )

    @app.get("/api/audit/entries")
    def audit_entries_endpoint(request: Request):
        user_id = need_user(request)
        if user_id is None:
            return JSONResponse(
                {"error": render_server_line("error.not_logged_in")}, status_code=401
            )
        return {"entries": demo_backend.audit_entries(app.state.dsn, user_id)}

    @app.post("/api/demo/audit/tamper-test")
    def audit_tamper_endpoint(request: Request):
        if not app.state.demo_mode:
            return JSONResponse(
                {"error": "Uji manipulasi hanya tersedia di mode demo."}, status_code=404
            )
        user_id = need_user(request)
        if user_id is None:
            return JSONResponse(
                {"error": render_server_line("error.not_logged_in")}, status_code=401
            )
        return demo_backend.audit_tamper_test(
            app.state.dsn, user_id, _resolve_locale(user_id, request=request)
        )

    @app.post("/api/agen")
    async def api_create_agent(
        request: Request, name: str = Form(...), role: str = Form(""), purpose: str = Form("")
    ):
        user_id = need_user(request)
        if user_id is None:
            return JSONResponse(
                {"error": render_server_line("error.not_logged_in")}, status_code=401
            )
        from puspa.runtime.agents import create_agent

        try:
            return create_agent(user_id, name, role, purpose, dsn=app.state.dsn)
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    @app.delete("/api/agen/{agent_id}")
    async def api_delete_agent(request: Request, agent_id: str):
        user_id = need_user(request)
        if user_id is None:
            return JSONResponse(
                {"error": render_server_line("error.not_logged_in")}, status_code=401
            )
        from puspa.runtime.agents import delete_agent

        try:
            delete_agent(user_id, agent_id, dsn=app.state.dsn)
            return {"ok": True}
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    @app.post("/api/tugas")
    async def api_create_task(request: Request, purpose: str = Form(...)):
        user_id = need_user(request)
        if user_id is None:
            return JSONResponse(
                {"error": render_server_line("error.not_logged_in")}, status_code=401
            )
        # Executor tugas nyata belum ada: jangan fake-complete.
        return JSONResponse({"error": "Belum tersedia."}, status_code=503)

    @app.post("/api/tugas/{task_id}/hentikan")
    async def api_stop(request: Request, task_id: str):
        user_id = need_user(request)
        if user_id is None:
            return JSONResponse(
                {"error": render_server_line("error.not_logged_in")}, status_code=401
            )
        if not _capabilities(user_id).can_operator_admin:
            # Tugas tidak membawa pemilik; menghentikan tugas adalah
            # aksi operator instance, bukan user biasa (P0 BOLA).
            return JSONResponse(
                {"error": "Hanya operator instance yang bisa menghentikan tugas."},
                status_code=403,
            )
        from puspa.runtime.subagents import SubagentPool

        pool = app.state.__dict__.setdefault("pool", SubagentPool())
        result = pool.stop_task(task_id)
        app.state.event.append(
            {
                "type": "task_stopped",
                "task_id": task_id,
                "agent_id": "puspa",
                "content": {"reason": "dihentikan user"},
                "created_at": time.time(),
            }
        )
        return result

    @app.post("/api/persetujuan/{request_id}")
    async def api_approval(
        request: Request,
        request_id: str,
        approve: str = Form(...),
        content_hash: str = Form(""),
    ):
        user_id = need_user(request)
        if user_id is None:
            return JSONResponse(
                {"error": render_server_line("error.not_logged_in")}, status_code=401
            )
        # Kartu approval demo exact-content lewat jalur yang sama:
        # keputusan tersimpan persisten + tercatat audit hash-chain.
        if app.state.approval_store.get(request_id, user_id) is not None:
            try:
                card = _decide_demo_approval(
                    user_id,
                    request_id,
                    approve.lower() in ("ya", "true", "1", "setujui"),
                    content_hash or None,
                    locale=_resolve_locale(user_id, request=request),
                )
            except demo_backend.ApprovalError as exc:
                return JSONResponse({"error": str(exc)}, status_code=exc.status)
            return {"ok": True, "status": card["status"], "approval": card}
        item = app.state.approval.get(request_id)
        # Owner-check jalur legacy: kartu tanpa pemilik tercatat,
        # atau milik user lain, terbaca sama seperti tidak ada
        # (404) supaya id kartu tidak bisa diprobe antar user.
        if item is None or str(item.get("user_id") or "") != str(user_id):
            return JSONResponse(
                {"error": user_error("error.unknown_request", user_id)}, status_code=404
            )
        expires_at = item.get("expires_at")
        if expires_at is None and item.get("presented_at"):
            expires_at = float(item["presented_at"]) + 24 * 3600
        if expires_at is not None and time.time() > float(expires_at):
            return JSONResponse(
                {
                    "error": (
                        "Kartu persetujuan ini sudah kedaluwarsa dan tidak "
                        "bisa diputuskan. Minta kartu baru."
                    )
                },
                status_code=409,
            )
        if item.get("status") not in (None, "pending"):
            return JSONResponse(
                {
                    "error": (
                        f"Kartu ini sudah diputuskan ({item.get('status')}) dan tidak bisa diubah."
                    )
                },
                status_code=409,
            )
        item["status"] = "approved" if approve == "ya" else "rejected"
        # E-10: record the decision latency for the fatigue signal.
        # The presentation time comes from the item when the card
        # was shown (tasks screen); without it the decision is
        # counted but cannot be judged unread.
        app.state.fatigue_tracker.record_decision(
            request_id,
            approved=(approve == "ya"),
            presented_at=item.get("presented_at"),
        )
        # E-18: approval latency, from the card being shown to the decision.
        presented_at = item.get("presented_at")
        if presented_at:
            with contextlib.suppress(Exception):
                from puspa.observability import metrics as observability_metrics

                observability_metrics.get_metrics().record_approval_latency(
                    max(0.0, time.time() - float(presented_at)),
                    request_id=request_id,
                    approved=(approve == "ya"),
                )
        app.state.event.append(
            {
                "type": "approval_granted" if approve == "ya" else "approval_rejected",
                "task_id": item.get("task_id", ""),
                "agent_id": "puspa",
                "content": {"request_id": request_id},
                "created_at": time.time(),
            }
        )
        return {"ok": True, "status": item["status"]}

    @app.get("/api/approvals/fatigue")
    async def api_approval_fatigue(request: Request):
        """E-10: approval-fatigue numbers (plan 6.3).

        Share of decisions made faster than a human could read
        the card (under one second). Measurement only.
        """
        user_id = need_user(request)
        if user_id is None:
            return JSONResponse(
                {"error": render_server_line("error.not_logged_in")}, status_code=401
            )
        return app.state.fatigue_tracker.stats()

    @app.post("/api/konektor/{konektor}")
    async def api_connector(
        request: Request, connector: str, agent_id: str = Form(...), action: str = Form(...)
    ):
        user_id = need_user(request)
        if user_id is None:
            return JSONResponse(
                {"error": render_server_line("error.not_logged_in")}, status_code=401
            )
        from puspa.connectors.grants import give_connector, revoke_connector

        try:
            if action == "cabut":
                revoke_connector(user_id, agent_id, connector, dsn=app.state.dsn)
                return {"ok": True, "connected": False}
            return give_connector(user_id, agent_id, connector, dsn=app.state.dsn)
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    @app.post("/api/push/langganan")
    async def api_push(request: Request):
        user_id = need_user(request)
        if user_id is None:
            return JSONResponse(
                {"error": render_server_line("error.not_logged_in")}, status_code=401
            )
        data = await request.json()
        from puspa.push.ports import save_subscription

        subscription_id = save_subscription(
            user_id,
            endpoint=data["endpoint"],
            p256dh=data["keys"]["p256dh"],
            auth=data["keys"]["auth"],
            dsn=app.state.dsn,
        )
        return {"ok": True, "subscription_id": subscription_id}

    # -- G33: own-model selection in Settings -------------------------
    # Own block: GET/POST /api/model-settings + BYOK key endpoints.
    # The selection (hosted / BYOK / local) is persisted by
    # puspa.pwa.model_settings; a BYOK key goes to the vault only
    # and is never accepted, stored, or returned here.
    @app.get("/api/model-settings")
    async def api_get_model_settings(request: Request):
        user_id = need_user(request)
        if user_id is None:
            return JSONResponse(
                {"error": render_server_line("error.not_logged_in")}, status_code=401
            )
        from puspa.pwa.model_settings import get_selection

        try:
            selection = get_selection(user_id, dsn=app.state.dsn).to_public_dict()
            selection["vault_ready"] = _vault_ready()
            selection["byok_storage_enabled"] = _byok_input_enabled(user_id)
            selection["byok_session_only"] = not _capabilities(user_id).can_store_byok_key
            if selection.get("provider") and _session_byok_key(user_id, selection["provider"]):
                selection["has_byok_key"] = True
            _user_zapi = bool(_zapi_key(user_id))
            _env_zapi = bool(__import__("os").environ.get("PUSPA_ZAPI_API_KEY", "").strip())
            selection["has_zapi_key"] = _user_zapi or _env_zapi
            selection["zapi_key_source"] = "user" if _user_zapi else ("server" if _env_zapi else "none")
            return selection
        except Exception:
            return JSONResponse(
                {"error": "Pengaturan model belum bisa dibaca. Coba lagi sebentar."},
                status_code=400,
            )

    @app.post("/api/model-settings")
    async def api_save_model_settings(request: Request):
        user_id = need_user(request)
        if user_id is None:
            return JSONResponse(
                {"error": render_server_line("error.not_logged_in")}, status_code=401
            )
        from puspa.pwa.model_settings import save_selection

        try:
            data = await request.json()
            if not isinstance(data, dict):
                raise ValueError("model settings body must be a JSON object")
            saved = save_selection(
                user_id,
                {
                    "source": data.get("source", "hosted"),
                    "base_url": data.get("base_url"),
                    "model": data.get("model"),
                    "provider": data.get("provider"),
                    # Any key field the client sends is passed
                    # through so save_selection refuses it loudly
                    # instead of silently dropping it.
                    **{
                        k: v
                        for k, v in data.items()
                        if k not in ("source", "base_url", "model", "provider")
                    },
                },
                dsn=app.state.dsn,
            )
            result = saved.to_public_dict()
            result["vault_ready"] = _vault_ready()
            result["byok_storage_enabled"] = _byok_input_enabled(user_id)
            result["byok_session_only"] = not _capabilities(user_id).can_store_byok_key
            if result.get("provider") and _session_byok_key(user_id, result["provider"]):
                result["has_byok_key"] = True
            return result
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except Exception:
            if not _vault_ready():
                return _vault_not_ready_response()
            return JSONResponse(
                {"error": "Pengaturan model belum bisa disimpan. Coba lagi sebentar."},
                status_code=400,
            )

    @app.post("/api/model-settings/byok-key")
    async def api_save_byok_key(request: Request):
        user_id = need_user(request)
        if user_id is None:
            return JSONResponse(
                {"error": render_server_line("error.not_logged_in")}, status_code=401
            )
        from puspa.pwa.model_settings import save_byok_key

        try:
            data = await request.json()
            if not isinstance(data, dict):
                raise ValueError("Body key BYOK harus objek JSON.")
            provider = str(data.get("provider", "")).strip().lower()
            key = str(data.get("key", "")).strip()
            if not provider or not key:
                raise ValueError("Provider dan API key wajib diisi.")
            if not _capabilities(user_id).can_store_byok_key:
                # Demo publik: key hanya di memori server untuk sesi
                # user ini, tidak masuk DB dan tidak ditampilkan lagi.
                rows = app.state.session_byok_keys.get(str(user_id)) or {}
                if "key" in rows:
                    rows = {str(rows.get("provider") or ""): rows}
                rows[provider] = {
                    "provider": provider,
                    "key": key,
                    "expires_at": time.time() + 2 * 3600,
                }
                app.state.session_byok_keys[str(user_id)] = rows
                return {"ok": True, "vault_ready": False, "session_only": True, "persistent": False}
            save_byok_key(user_id, provider, key, dsn=app.state.dsn)
            return {"ok": True, "vault_ready": True, "session_only": False, "persistent": True}
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except Exception:
            # Vault belum siap (konfigurasi server) dan kegagalan
            # simpan lain sama-sama tidak membocorkan detail
            # internal (nama env, pesan library) ke user.
            if not _vault_ready():
                return _vault_not_ready_response()
            return JSONResponse(
                {
                    "ok": False,
                    "error_kind": "vault_error",
                    "error": "Key belum bisa disimpan. Coba lagi sebentar.",
                },
                status_code=400,
            )

    @app.delete("/api/model-settings/byok-key")
    async def api_delete_byok_key(request: Request, provider: str = ""):
        user_id = need_user(request)
        if user_id is None:
            return JSONResponse(
                {"error": render_server_line("error.not_logged_in")}, status_code=401
            )
        from puspa.pwa.model_settings import delete_byok_key

        app.state.session_byok_keys.pop(str(user_id), None)
        if not _capabilities(user_id).can_store_byok_key:
            return {"ok": True, "vault_ready": False, "session_only": True}
        try:
            delete_byok_key(user_id, provider, dsn=app.state.dsn)
            return {"ok": True, "vault_ready": _vault_ready()}
        except Exception:
            if not _vault_ready():
                return _vault_not_ready_response()
            return JSONResponse(
                {"ok": False, "error": "Key belum bisa dihapus. Coba lagi sebentar."},
                status_code=400,
            )

    @app.post("/api/model-settings/test-connection")
    @app.post("/api/model-settings/test")
    async def api_test_model_connection(request: Request):
        """Uji koneksi BYOK: panggilan nyata ke provider (completion
        1 token bila model disebut, daftar model bila tidak), timeout
        10 detik. Key dari body hanya dipakai sebagai header, tidak
        pernah disimpan, di-log, atau dikembalikan. Bila key kosong,
        key vault user untuk provider itu yang diuji."""
        user_id = need_user(request)
        if user_id is None:
            return JSONResponse(
                {"error": render_server_line("error.not_logged_in")}, status_code=401
            )
        try:
            data = await request.json()
        except Exception:
            data = {}
        if not isinstance(data, dict):
            data = {}
        provider = str(data.get("provider") or "").strip().lower()
        model = str(data.get("model") or "").strip()
        api_format = str(data.get("api_format") or "openai_chat").strip().lower()
        auth_header = str(data.get("auth_header") or "").strip() or None
        auth_scheme = str(data.get("auth_scheme") or "").strip().lower() or None
        from puspa.router.complete import API_FORMATS, validate_auth, validate_custom_headers

        custom_headers = data.get("custom_headers")
        if api_format not in API_FORMATS:
            return JSONResponse(
                {"ok": False, "status": "error", "error": "Format API itu belum tersedia."},
                status_code=400,
            )
        try:
            # Same shared validator as save + completion/stream.
            auth_header, auth_scheme = validate_auth(
                auth_header, auth_scheme, api_format=api_format
            )
            custom_headers = validate_custom_headers(
                custom_headers, auth_header=auth_header, api_format=api_format
            )
        except ValueError as exc:
            return JSONResponse(
                {"ok": False, "status": "error", "error": str(exc)}, status_code=400
            )
        if not model and api_format != "openai_chat":
            return JSONResponse(
                {
                    "ok": False,
                    "status": "error",
                    "error": "Isi nama model dulu untuk menguji format ini.",
                },
                status_code=400,
            )
        key = str(data.get("key") or "")
        from puspa.pwa.model_settings import (
            KNOWN_BYOK_BASE_URLS,
            byok_strict_context,
            validate_base_url,
            validate_provider_base_url,
        )

        raw_base_url = str(data.get("base_url") or "").strip()
        strict = (
            app.state.demo_mode
            or app.state.serve_mode == "hosted"
            or _is_demo(user_id)
            or byok_strict_context(user_id, dsn=app.state.dsn)
        )
        if strict:
            # Guard SSRF: provider dikenal wajib host resmi https,
            # custom wajib https publik, local/Ollama dilarang,
            # provider tak dikenal tanpa base URL = error jelas.
            try:
                base_url = validate_provider_base_url(
                    provider, raw_base_url, allow_local=False
                ).rstrip("/")
            except ValueError as exc:
                return JSONResponse(
                    {
                        "ok": False,
                        "status": "error",
                        "error_kind": "invalid_base_url",
                        "error": str(exc),
                    },
                    status_code=400,
                )
        else:
            base_url = raw_base_url or KNOWN_BYOK_BASE_URLS.get(provider, "")
            if not base_url:
                return JSONResponse(
                    {
                        "ok": False,
                        "status": "error",
                        "error_kind": "missing_base_url",
                        "error": "Base URL provider belum diisi dan provider ini tidak dikenal.",
                    },
                    status_code=400,
                )
            try:
                base_url = validate_base_url(base_url).rstrip("/")
            except ValueError as exc:
                return JSONResponse(
                    {
                        "ok": False,
                        "status": "error",
                        "error_kind": "invalid_base_url",
                        "error": str(exc),
                    },
                    status_code=400,
                )
        if (
            api_format == "gemini_native"
            and provider in ("gemini", "google")
            and base_url.rstrip("/").endswith("/openai")
        ):
            from puspa.pwa.model_settings import GEMINI_NATIVE_BASE_URL

            base_url = GEMINI_NATIVE_BASE_URL
        if not key and provider and auth_scheme != "none":
            key = _session_byok_key(user_id, provider)
            if not key and _capabilities(user_id).can_store_byok_key:
                with contextlib.suppress(Exception):
                    from puspa.accounts.vault import get as vault_get

                    key = vault_get(user_id, f"byok:{provider}", dsn=app.state.dsn)
        if not custom_headers and provider:
            # Header tambahan tersimpan di vault ikut diuji, sama
            # seperti jalur chat; body tetap menang bila dikirim.
            with contextlib.suppress(Exception):
                from puspa.pwa.model_settings import _load_custom_headers, get_selection

                selection = get_selection(user_id, dsn=app.state.dsn)
                if (selection.provider or selection.source) == provider:
                    custom_headers = _load_custom_headers(user_id, selection, dsn=app.state.dsn)
        if auth_scheme == "none":
            key = ""  # no key is sent, even if one was pasted/stored
        if not key and auth_scheme != "none":
            return JSONResponse(
                {
                    "ok": False,
                    "status": "invalid",
                    "error_kind": "missing_key",
                    "error": "API key belum diisi. Masukkan key untuk menguji koneksi.",
                },
                status_code=400,
            )

        def _probe():
            import httpx

            started = time.time()

            def done(ok, status, error_kind=None, http_status=None, error=None):
                out = {
                    "ok": ok,
                    "status": status,
                    "http_status": http_status,
                    "provider": provider or None,
                    "model": model or None,
                    "latency_ms": int((time.time() - started) * 1000),
                }
                if error_kind:
                    out["error_kind"] = error_kind
                if error:
                    out["error"] = error
                return out

            if not model:
                # OpenAI Chat only: list models proves key+endpoint.
                import ssl

                from puspa.router.complete import api_auth_headers, proxy_for_url

                headers = api_auth_headers(
                    key,
                    api_format=api_format,
                    auth_header=auth_header,
                    auth_scheme=auth_scheme,
                    custom_headers=custom_headers,
                )
                try:
                    with httpx.Client(
                        timeout=30.0,
                        proxy=proxy_for_url(base_url),
                        trust_env=False,
                        follow_redirects=False,
                        verify=ssl.create_default_context(),
                    ) as client:
                        response = client.get(
                            f"{base_url}/models", headers=headers, follow_redirects=False
                        )
                except httpx.TimeoutException:
                    return done(
                        False,
                        "timeout",
                        "timeout",
                        None,
                        "Provider tidak menjawab dalam 30 detik (timeout).",
                    )
                except httpx.HTTPError as exc:
                    return done(
                        False,
                        "error",
                        "network_error",
                        None,
                        f"Tidak bisa menghubungi provider ({type(exc).__name__}).",
                    )
                status_code = response.status_code
            else:
                # Same adapter as chat: exact URL/body/headers per format,
                # redirects never followed, error detail redacted inside.
                from puspa.router.complete import CompletionError, complete_messages

                try:
                    complete_messages(
                        [{"role": "user", "content": "Reply with OK only."}],
                        model=model,
                        provider=provider or "custom",
                        api_key=key,
                        base_url=base_url,
                        api_format=api_format,
                        auth_header=auth_header,
                        auth_scheme=auth_scheme,
                        custom_headers=custom_headers,
                        max_tokens=256,
                        timeout=30.0,
                    )
                    return done(True, "success", http_status=200)
                except CompletionError as exc:
                    if exc.status is None:
                        kind = "timeout" if "timed out" in exc.message else "network_error"
                        return done(False, kind, kind, None, exc.message)
                    status_code = exc.status
                except ValueError as exc:
                    return done(False, "error", "invalid_request", None, str(exc))
            if 200 <= status_code < 300:
                return done(True, "success", http_status=status_code)
            error_kind, error_text = demo_backend.provider_error(
                status_code, provider or "provider"
            )
            status = {
                "invalid_key": "invalid",
                "rate_limited": "rate_limited",
                "model_not_found": "model_unavailable",
            }.get(error_kind, "error")
            return done(False, status, error_kind, status_code, error_text)

        from starlette.concurrency import run_in_threadpool

        return await run_in_threadpool(_probe)

    @app.get("/api/model-settings/pool-quota")
    async def api_get_pool_quota(request: Request, provider: str = ""):
        """Quota bars for the Settings screen (V2-40, gsb /ui pattern).

        One dict per account the user holds for ``provider``: used
        fraction and remaining tokens per 5h / weekly window, the
        reset countdown, and availability. Empty ``accounts`` when
        the user has no credential for the provider. Never returns
        key material.
        """
        user_id = need_user(request)
        if user_id is None:
            return JSONResponse(
                {"error": render_server_line("error.not_logged_in")}, status_code=401
            )
        from puspa.pwa.model_settings import pool_quota_bars

        try:
            return pool_quota_bars(user_id, provider, dsn=app.state.dsn)
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    # -- end G33 ---------------------------------------------------------

    # -- P-02: stop-all + autonomy dial + weekly report -------------
    # One dial per process, owned by the app: the turn loop consults
    # this same instance when it runs in-process, and the PWA
    # controls (ceilings, suggestions) read and write it. The
    # controls set every shown area's ceiling to Ask first at
    # startup; Money is locked there by the dial itself.
    from puspa.autonomy.controls import AutonomyControls
    from puspa.autonomy.dial import AutonomyDial

    app.state.autonomy_dial = AutonomyDial()
    app.state.autonomy_controls = AutonomyControls(app.state.autonomy_dial)
    # -- end P-02 ------------------------------------------------------

    # -- G28: insights + onboarding (wiring) ---------------------------
    # The two G28 API modules mount their own routes on this app
    # with the app's login resolver; the pages themselves already
    # exist through the SCREENS loop above. Insights and Onboarding
    # fetch all their data through these APIs, so _context_screen
    # needs no new bootstrap data for them.
    from puspa.pwa import (
        admin_api,
        approval_overlay_api,
        artifacts_api,
        chat_cards_api,
        chat_widgets_api,
        computer_api,
        controls_api,
        diagnostics_api,
        drafts_api,
        gallery_api,
        graph_api,
        hub_api,
        insights_api,
        knowledge_api,
        language_api,
        live_view_api,
        memory_api,
        missions_api,
        mockup_api,
        names_api,
        onboarding_api,
        personas_api,
        proof_api,
        replay_api,
        support_api,
        telemetry_api,
        wiki_api,
    )
    # The hosted-only APIs (room sharing, room membership, payments)
    # live in the hosted service and mount their routes there; the
    # local app does not import them.

    app.state.graph_views = graph_api.GraphViewService(dsn=app.state.dsn)
    app.state.memory_service = memory_api.MemoryReadService(dsn=app.state.dsn)
    graph_api.register_routes(app, need_user)
    wiki_api.register_routes(app, need_user)
    memory_api.register_routes(app, need_user)
    # V2-27: the caller's own display name (read + edit). The room
    # routes themselves live in rooms_api (local rooms, backed by
    # the public rooms stores); only delegation and money splits
    # stay in the hosted service.
    names_api.register_routes(app, need_user)
    # Multiple switchable personas (one active at a time; the
    # turn loop reads the active one fresh every turn).
    personas_api.register_routes(app, need_user)
    from puspa.pwa import rooms_api

    rooms_api.register_routes(app, need_user)
    controls_api.register_routes(app, need_user)
    # V2-35: computer tiers (allowlist, emergency stop, audit).
    # The allowlist and the stop flag are the same files the
    # `puspa computer` CLI reads and writes, so the panel and the
    # CLI always agree; the audit sink reads the app's ledger.
    from puspa.computer.allowlist import Allowlist
    from puspa.computer.audit import LedgerComputerAudit
    from puspa.computer.stop import ComputerStop
    from puspa.ledger import Ledger

    app.state.computer_allowlist = Allowlist()
    app.state.computer_stop = ComputerStop()
    app.state.computer_audit = LedgerComputerAudit(Ledger(dsn=app.state.dsn))
    computer_api.register_routes(app, need_user)

    # P-09: live view + takeover. The store is one per process;
    # the turn loop consults the same table through its own
    # TakeoverStore, so the hold the PWA sets is the hold the
    # loop enforces.
    from puspa.pwa.live_view import TakeoverStore

    app.state.takeover_store = TakeoverStore(dsn=app.state.dsn)
    live_view_api.register_routes(app, need_user)
    # P-11: visual approval overlay over the G4 gate. The store
    # is one per process, like the gate's requests; the ledger is
    # the durable record of every proposal and decision.
    from puspa.pwa.approval_overlay import OverlayStore

    app.state.overlay_store = OverlayStore(dsn=app.state.dsn)
    approval_overlay_api.register_routes(app, need_user)
    # P-12: rich cards in Chat (draft / options / chart / map).
    # The cards ride on the in-memory chat store, so no new
    # table and no new screen: the Chat screen renders them.
    chat_cards_api.register_routes(app, need_user)
    # P-14: interactive widgets in Chat (calculator / form /
    # comparison / diagram). Same seam as the
    # cards: declarative JSON on a chat message, in-memory
    # chat store, no new table and no new screen.
    chat_widgets_api.register_routes(app, need_user)
    # P-10: replay timeline + GIF export, same login resolver.
    replay_api.register_routes(app, need_user)
    # Redacted diagnostics export for bug reports (one-click
    # download); the screen itself needs no bootstrap data.
    diagnostics_api.register_routes(app, need_user)
    # Artifacts + run-logs browser (list + download; run-log half reuses replay).
    artifacts_api.register_routes(app, need_user)
    # Skill marketplace hub (COW-03): browse, search, one-click install.
    hub_api.register_routes(app, need_user)
    # AST-02: document knowledge base (upload / list / ask / delete).
    # The screen itself needs no bootstrap data: it fetches
    # everything through the knowledge APIs.
    knowledge_api.register_routes(app, need_user)
    mockup_api.register_routes(app, need_user)
    # Community gallery (publish + rate cultural works): the publish
    # source is a B7 mockup, the aggregate always carries its count.
    gallery_api.register_routes(app, need_user)
    # Creator support (B17): pay to support a gallery work; the
    # creator's share is Puspa credits only, never cash, and the
    # credit value stays below the price paid.
    support_api.register_routes(app, need_user)
    # Missions with checklist (V2-42): one multi-step goal the
    # agent works through in the background, with a step-ask
    # when a step needs a decision and a webhook that wakes it.
    missions_api.register_routes(app, need_user)
    insights_api.register_routes(app, need_user)
    onboarding_api.register_routes(app, need_user)
    drafts_api.register_routes(app, need_user)
    proof_api.register_routes(app, need_user)
    # P-03: Web Share Target (GET/POST /share) and voice messages
    # (POST /api/voice/*). The share handler renders the Chat screen
    # with the shared text prefilled as a draft; nothing is sent
    # until the user taps Send.
    from puspa.pwa import share_api, voice_api

    def _render_shared_chat(request, user_id, shared_text):
        return spa_or_template(
            "chat",
            request,
            {**_context_screen("chat", user_id), "shared_text": shared_text},
        )

    share_api.register_routes(app, need_user, _render_shared_chat, share_inbox_dir=share_inbox_dir)
    voice_api.register_routes(app, need_user)
    # COW-19: multimodal chat (attachments on messages, image
    # understanding, image generation). The store lives under
    # the share inbox, so attachments share the inbox's
    # per-user directory; registered after share_api so
    # app.state.share_inbox_dir is already set.
    from puspa.multimodal.attachments import AttachmentStore
    from puspa.pwa import multimodal_api

    app.state.attachment_store = AttachmentStore(app.state.share_inbox_dir / "attachments")
    app.state.vision_http_client = vision_http_client
    app.state.image_http_client = image_http_client
    multimodal_api.register_routes(app, need_user)
    # COW-08: per-capability model routing (GET/POST/DELETE
    # /api/routing[/{capability}] + the routing key endpoints).
    from puspa.pwa import capability_routing_api

    capability_routing_api.register_routes(app, need_user)
    # Receipt photos (plan section 12.5): upload -> draft ->
    # confirm-or-discard. Nothing is recorded from a photo alone.
    from puspa.pwa import receipt_api

    receipt_api.register_routes(app, need_user)
    # V2-28: Puspa-native subscription login (terminal + PWA share
    # the same ProviderLoginService; see puspa/pwa/provider_login_api.py).
    from puspa.pwa import provider_login_api

    provider_login_api.register_routes(app, need_user)
    # V2-26: agent avatar photo (upload / get / serve / delete).
    # Registered after share_api so app.state.share_inbox_dir is
    # already set; the avatar lives under the same per-user base.
    from puspa.pwa import avatar_api

    avatar_api.register_routes(app, need_user)
    # P-07: morning summary + notes-to-actions (plan section 12.8).
    # The screen itself needs no bootstrap data: it fetches
    # everything through the morning APIs.
    from puspa.pwa import morning_api

    morning_api.register_routes(app, need_user)
    # AST-09: the telemetry toggle in Settings (GET/POST
    # /api/telemetry/settings). Off by default; the sender in
    # puspa.telemetry only posts when the effective switch is on.
    telemetry_api.register_routes(app, need_user)
    # COW-18: the language switch in Settings (GET/POST
    # /api/language) and the UI-string catalog the client
    # translates with (GET /api/i18n/catalog). Default Indonesian.
    language_api.register_routes(app, need_user)
    # AST-10: the local admin dashboard (GET/POST /api/admin/*).
    # Local-only by design: in hosted mode the routes answer 403
    # (see puspa.pwa.admin_api); the /admin page below renders
    # the same data server-side for the Jinja template.
    admin_api.register_routes(app, need_user)
    # -- end G28 ---------------------------------------------------------
    _register_shell_routes(app, need_user)

    app.add_middleware(_BodyCapMiddleware)
    return app


def run(*, host: str = "127.0.0.1", port: int = 8000) -> None:
    """Jalankan PWA lokal (uvicorn)."""
    import uvicorn

    uvicorn.run(create_app(), host=host, port=port)
