"""App shell: screen list, screen bootstrap context, shell routes.

Split out of ``puspa.pwa.app`` (size ratchet): the ``SCREENS``
tuple (re-exported from ``app``), the per-screen bootstrap context
builder, and the manifest / service-worker / onboarding-time
routes, registered by ``create_app`` like the other ``*_api``
route modules.
"""

from __future__ import annotations

import time
from pathlib import Path

from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse

from puspa.db import Error as _db_Error
from puspa.i18n.server_lines import render as render_server_line

_PACKAGE_DIR = Path(__file__).resolve().parent
STATIC_DIR = _PACKAGE_DIR / "static"

SCREENS = (
    "chat",
    "tasks",
    "modules",
    "connectors",
    "memory",
    "settings",
    # Multiple switchable personas: one persona per role (work vs
    # personal), one active at a time (see puspa.persona.switcher).
    "personas",
    "office",
    "live",
    # P-10: replay timeline of a bot's steps (plan section 12.10).
    "replay",
    # Artifacts + run-logs browser (CowAgent research): the
    # artifacts a run produced plus its ledger log, in one
    # screen with two tabs.
    "artifacts",
    "insights",
    "onboarding",
    "mockup",
    # Community gallery: published cultural works, rated by other
    # users (one rating per user per work).
    "gallery",
    # Broken-rooms fix: the SPA lists Rooms, but the server had no
    # "rooms" screen, so /rooms and /api/rooms both 404'd.
    "rooms",
    # P-07: morning summary + notes-to-actions (plan section 12.8).
    "morning",
    # Redacted diagnostics export for bug reports: one-click
    # download of logs + message trace + ledger events, secrets
    # scrubbed before they leave the server.
    "diagnostics",
    # Skill marketplace hub (COW-03): browse, search, one-click install.
    "hub",
    "wiki",
    # AST-02: document knowledge base (upload files, ask about them).
    "knowledge",
)


def context_screen(app, screen: str, user_id: str, chat_history) -> dict:
    from puspa.evidence.projections import office as office_projection

    ctx: dict = {"user_id": user_id}
    if screen == "chat":
        ctx["message"] = chat_history(user_id)
    elif screen == "office":
        ctx["office"] = office_projection(app.state.event)
        ctx["handoffs"] = [e for e in app.state.event if e.get("type", "").startswith("handoff_")]
    elif screen == "tasks":
        # Hanya kartu milik user ini; daftar approval in-memory
        # global tidak boleh bocor antar user lewat bootstrap.
        # Store persisten adalah sumber status jujur (termasuk
        # sesudah restart, saat in-memory kosong); in-memory hanya
        # melengkapi kartu legacy yang belum ada di store.
        by_id = {}
        for item in app.state.approval.values():
            if isinstance(item, dict) and str(item.get("user_id") or "") == str(user_id):
                by_id[str(item.get("request_id") or item.get("id"))] = item
        try:
            for card in app.state.approval_store.list(user_id):
                merged = {**by_id.get(str(card["id"]), {}), **card}
                content = card.get("content") or {}
                if not merged.get("summary") and isinstance(content, dict):
                    merged["summary"] = content.get("summary")
                by_id[str(card["id"])] = merged
        except Exception:
            pass
        ctx["approval"] = list(by_id.values())
        # E-10: first showing of each card starts the fatigue
        # clock. The timestamp is stamped on the item (so a
        # decision without a live tracker still has it) and
        # recorded in the tracker.
        for item in ctx["approval"]:
            if isinstance(item, dict) and item.get("request_id"):
                shown_at = item.setdefault("presented_at", time.time())
                app.state.fatigue_tracker.record_presented(item["request_id"], at=shown_at)
    elif screen == "memory":
        try:
            from puspa.pwa.memory_api import MemoryReadService

            service = getattr(app.state, "memory_service", None) or MemoryReadService(
                dsn=app.state.dsn
            )
            ctx["profile"] = service.list_facts(user_id)["facts"]
            ctx["memory_consent"] = service.consent_status(user_id)
            ctx["guest_mode"] = service.is_guest(user_id)
        except (*_db_Error, ImportError, KeyError, TypeError, ValueError, AttributeError):
            ctx["profile"] = []
            ctx["memory_consent"] = {"status": "none"}
            ctx["guest_mode"] = False
    elif screen == "connectors":
        try:
            from puspa.runtime.agents import list_agents

            ctx["agents"] = list_agents(user_id, dsn=app.state.dsn)
        except (*_db_Error, ValueError, TypeError, AttributeError):
            ctx["agents"] = []
    elif screen == "live":
        # P-09: the live screen needs the user's agents to
        # pick which bot to watch (same source as connectors).
        # Narrowed failure modes, like the room-activity SSE
        # frame: the agent list read itself (a database error
        # or an invalid user id), never a bare except.
        try:
            from puspa.runtime.agents import list_agents

            ctx["agents"] = list_agents(user_id, dsn=app.state.dsn)
        except (*_db_Error, ValueError, TypeError, AttributeError):
            ctx["agents"] = []
    elif screen in ("replay", "artifacts"):
        # P-10: the replay screen needs the same agent list
        # to pick which bot's task to replay. The artifacts
        # screen needs it too: one picker serves both its
        # tabs (artifacts list + run-log list).
        try:
            from puspa.runtime.agents import list_agents

            ctx["agents"] = list_agents(user_id, dsn=app.state.dsn)
        except (*_db_Error, ValueError, TypeError, AttributeError):
            ctx["agents"] = []
    elif screen == "hub":
        from puspa.pwa import hub_api

        ctx["skills"] = hub_api.hub_screen_context(app)
    return ctx


def register_routes(app, need_user) -> None:
    """Manifest, service worker, and onboarding-time routes."""

    @app.post("/api/onboarding/waktu")
    async def api_onboarding_time(request: Request):
        user_id = need_user(request)
        if user_id is None:
            return JSONResponse(
                {"error": render_server_line("error.not_logged_in")}, status_code=401
            )
        data = await request.json()
        app.state.time_onboarding.append(
            {"user_id": user_id, "seconds": data.get("seconds"), "created_at": time.time()}
        )
        return {"ok": True}

    @app.get("/manifest.json")
    def manifest():
        return {
            "name": "PuspaBot",
            "short_name": "PuspaBot",
            "start_url": "/chat",
            "display": "standalone",
            "background_color": "#FFF5F2",
            "theme_color": "#D7404D",
            "icons": [
                {"src": "/static/icon-192.png", "sizes": "192x192", "type": "image/png"},
                {"src": "/static/icon-512.png", "sizes": "512x512", "type": "image/png"},
                {
                    "src": "/static/icon-maskable-512.png",
                    "sizes": "512x512",
                    "type": "image/png",
                    "purpose": "maskable",
                },
            ],
            # P-03: Web Share Target. The installed PWA appears in
            # Android's share menu; shared text/URL/files land on
            # POST /share (multipart, so files arrive too). iOS
            # Safari does not support share targets — see
            # docs/pwa-share-and-voice.md for per-platform support.
            "share_target": {
                "action": "/share",
                "method": "POST",
                "enctype": "multipart/form-data",
                "params": {
                    "title": "title",
                    "text": "text",
                    "url": "url",
                    "files": [
                        {
                            "name": "files",
                            "accept": ["image/*", "application/pdf", "text/plain"],
                        }
                    ],
                },
            },
        }

    @app.get("/sw.js")
    def service_worker():
        sw = (
            (STATIC_DIR / "sw.js").read_text(encoding="utf-8")
            if (STATIC_DIR / "sw.js").exists()
            else ""
        )
        return HTMLResponse(sw, media_type="application/javascript")


def valid_email(email: str) -> bool:
    import re

    return (
        len(email) <= 254
        and not email.endswith("@demo.puspabot.local")
        and re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) is not None
    )
