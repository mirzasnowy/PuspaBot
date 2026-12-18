"""HTTP layer for the P-14 interactive widgets in Chat (plan section 12.10).

Plain handler functions over :mod:`puspa.pwa.chat_widgets`, plus
:func:`register_routes`, which mounts them on a FastAPI app.
This module deliberately does not import ``puspa.pwa.app``: the
coordinator wires it into ``create_app`` later with a few lines::

    from puspa.pwa import chat_widgets_api
    chat_widgets_api.register_routes(app, need_user)

``need_user`` is the app's own login resolver (``Request`` ->
user id or None); it is passed in rather than reimplemented
here, so login behaviour stays in exactly one place.

Widgets ride on the in-memory chat store (``app.state.chat``):
posting a widget appends a ``"puspa"`` message carrying the
widget, so the Chat screen shows it in the thread like any
other message. Interaction endpoints are stateless: the client
sends the widget it shows plus the user's input, the server
validates and computes, and the new state comes back as a
fresh chat message (or, for the calculator, as a bare result).
No new table, no migration.

Contract (all responses are JSON; all routes require login):

- ``POST /api/chat/widgets`` (JSON: ``{"text": ..., "widget":
  {...}}``) -> the appended message, widget validated first.
  400 for a bad widget (unknown kind, bad formula, or a cycle
  in a diagram).
- ``POST /api/chat/widgets/compute`` (JSON: ``{"widget": ...,
  "values": {...}}``) -> ``{"result": n, "formatted": "..."}``,
  the calculator result for the given values. 400 for a bad
  widget, a missing value, or an out-of-range value.
- ``POST /api/chat/widgets/submit`` (JSON: ``{"widget": ...,
  "answers": {...}}``) -> the appended message carrying the
  validated form answers as its text. 400 for a missing
  required field or an answer outside the field's options.
- ``401 {"error": "belum masuk"}```` when not logged in.
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from ..i18n.server_lines import render as render_server_line
from .chat_widgets import (
    _require_dict,
    append_widget_message,
    compute_calculator,
    format_widget_value,
    validate_form_submission,
    validate_widget,
)

__all__ = [
    "compute_widget",
    "post_widget",
    "register_routes",
    "submit_widget_form",
]


def _not_logged_in():
    return JSONResponse({"error": render_server_line("error.not_logged_in")}, status_code=401)


def post_widget(user_id: str, *, body: dict, chat_state=None) -> dict:
    """Validate a widget and append it as a ``"puspa"`` chat message.

    ``chat_state`` is the app's in-memory chat store
    (``app.state.chat``); a fresh dict when none is passed, for
    tests. Raises ``ValueError`` (400) for a bad body or widget.
    """
    if not isinstance(body, dict):
        raise ValueError("widget body must be a JSON object")
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("text must be a non-empty string")
    widget = validate_widget(_require_dict(body.get("widget"), "widget"))
    store = chat_state if chat_state is not None else {}
    return append_widget_message(store, user_id, text, widget)


def compute_widget(body: dict) -> dict:
    """Compute a calculator widget's result for the given values.

    Raises ``ValueError`` (400) for a bad widget, a missing
    value, or an out-of-range value. The client evaluates the
    same formula locally for the live result as the user types;
    this endpoint is the authoritative check the bot uses when
    it generates the widget and the tests use to pin the maths.
    """
    if not isinstance(body, dict):
        raise ValueError("compute body must be a JSON object")
    widget = validate_widget(_require_dict(body.get("widget"), "widget"))
    if widget.get("kind") != "calculator":
        raise ValueError("compute needs a calculator widget")
    result = compute_calculator(widget, _require_dict(body.get("values"), "values"))
    return {"result": result, "formatted": format_widget_value(result, widget["value_format"])}


def submit_widget_form(user_id: str, *, body: dict, chat_state=None) -> dict:
    """Validate a form submission and post the answers as a chat message.

    Raises ``ValueError`` (400) for a bad widget, a missing
    required field, or an answer outside the field's options.
    The message text lists the answers (``label: value``), so
    the thread keeps a readable record of what the user sent.
    """
    if not isinstance(body, dict):
        raise ValueError("submit body must be a JSON object")
    widget = validate_widget(_require_dict(body.get("widget"), "widget"))
    if widget.get("kind") != "form":
        raise ValueError("submit needs a form widget")
    answers = validate_form_submission(widget, _require_dict(body.get("answers"), "answers"))
    lines = []
    for field in widget["fields"]:
        answer = answers.get(field["id"])
        shown = "—" if answer is None else str(answer)
        lines.append(f"{field['label']}: {shown}")
    text = f"Formulir '{widget['title']}' terkirim: " + "; ".join(lines)
    store = chat_state if chat_state is not None else {}
    return append_widget_message(store, user_id, text, widget)


def register_routes(app: FastAPI, need_user) -> FastAPI:
    """Mount the P-14 chat-widget routes on ``app`` using its login resolver."""

    @app.post("/api/chat/widgets")
    async def post_widget_endpoint(request: Request):
        user_id = need_user(request)
        if user_id is None:
            return _not_logged_in()
        try:
            body = await request.json()
            return post_widget(user_id, body=body, chat_state=request.app.state.chat)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    @app.post("/api/chat/widgets/compute")
    async def compute_widget_endpoint(request: Request):
        user_id = need_user(request)
        if user_id is None:
            return _not_logged_in()
        try:
            body = await request.json()
            return compute_widget(body)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    @app.post("/api/chat/widgets/submit")
    async def submit_widget_endpoint(request: Request):
        user_id = need_user(request)
        if user_id is None:
            return _not_logged_in()
        try:
            body = await request.json()
            return submit_widget_form(user_id, body=body, chat_state=request.app.state.chat)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    return app
