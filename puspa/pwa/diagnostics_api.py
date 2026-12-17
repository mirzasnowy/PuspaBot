"""HTTP layer for the redacted diagnostics export.

Plain handler functions over :mod:`puspa.diagnostics.export`,
plus :func:`register_routes`, which mounts them on a FastAPI
app. This module deliberately does not import
``puspa.pwa.app``: the coordinator wires it into
``create_app`` with a few lines::

    from puspa.pwa import diagnostics_api
    diagnostics_api.register_routes(app, need_user)

``need_user`` is the app's own login resolver (``Request`` ->
user id or None); it is passed in rather than reimplemented
here, so login behaviour stays in exactly one place.

Contract (all routes require login):

- ``GET /api/diagnostics/export`` -> the user's redacted
  diagnostics bundle as a JSON download (``Content-Disposition:
  attachment``): recent log lines, the message trace (spans
  for the user's recent tasks), and the recent ledger events
  for the user's agents. Every string is redacted before it
  is sent; secrets, email addresses, and vault values never
  leave the server. Optional ``?task_id=...`` scopes the
  bundle to one task.
- ``401 {"error": "belum masuk"}`` when not logged in.

The app event log (``app.state.event``) is the log source
here: those entries are already in memory, so the download
needs no log file on disk. The CLI (``puspa diagnostics
export``) takes a ``--log-file`` instead.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from puspa.diagnostics.export import collect_diagnostics
from puspa.i18n.server_lines import render as render_server_line

__all__ = ["export_diagnostics_bundle", "register_routes"]


def _not_logged_in():
    return JSONResponse({"error": render_server_line("error.not_logged_in")}, status_code=401)


def _event_belongs_to(event, user_id: str) -> bool:
    """True hanya bila event jelas milik ``user_id``.

    Log event aplikasi bersifat global (semua user satu daftar),
    jadi tanpa filter ini bundle satu user memuat chat user lain.
    Event tanpa penanda pemilik yang jelas dibuang (fail-closed):
    lebih baik log bundle kosong daripada bocor."""
    if not isinstance(event, dict):
        return False
    if str(event.get("user_id") or "") == str(user_id):
        return True
    content = event.get("content")
    if isinstance(content, dict):
        if str(content.get("sender") or "") == str(user_id):
            return True
        if str(content.get("user_id") or "") == str(user_id):
            return True
    return False


def _own_log_lines(user_id: str, events) -> list[str]:
    lines = []
    for event in events or []:
        if isinstance(event, str):
            try:
                parsed = json.loads(event)
            except ValueError:
                continue
            if _event_belongs_to(parsed, user_id):
                lines.append(event)
        elif _event_belongs_to(event, user_id):
            lines.append(json.dumps(event, ensure_ascii=False, default=str))
    return lines


def _scope_trace_to_own_tasks(document: dict) -> dict:
    """Buang span trace yang task-nya bukan milik user ini.

    ``collect_diagnostics(task_id=...)`` mengambil span per task
    tanpa cek pemilik; ledger events di bundle sudah terfilter ke
    agen user ini, jadi task yang sah adalah task dari ledger itu.
    Span di luar daftar itu dibuang dan hitungannya diperbarui."""
    sections = document.get("sections") or {}
    own_task_ids = {
        str(event.get("task_id"))
        for event in sections.get("ledger_events") or []
        if isinstance(event, dict) and event.get("task_id")
    }
    trace = sections.get("message_trace") or []
    kept = [
        span
        for span in trace
        if isinstance(span, dict) and str(span.get("trace_id") or "") in own_task_ids
    ]
    if len(kept) != len(trace):
        sections["message_trace"] = kept
        if isinstance(document.get("counts"), dict):
            document["counts"]["message_trace"] = len(kept)
    return document


def export_diagnostics_bundle(
    user_id: str, *, dsn: str | None = None, task_id: str | None = None, log_lines=None
) -> dict:
    """The redacted bundle for ``user_id`` (no file written).

    Log lines are filtered to events that clearly belong to this
    user; other users' chat never enters the bundle."""
    document = collect_diagnostics(
        user_id, dsn=dsn, task_id=task_id, log_lines=_own_log_lines(user_id, log_lines)
    )
    return _scope_trace_to_own_tasks(document)


def register_routes(app: FastAPI, need_user, audit_dir: str | Path | None = None) -> None:
    """Mount the diagnostics export route on ``app``."""

    @app.get("/api/diagnostics/export")
    def export_bundle(request: Request, task_id: str | None = None):
        user_id = need_user(request)
        if user_id is None:
            return _not_logged_in()
        # User demo tidak pernah boleh export diagnostics: bundle
        # berisi log/trace dan demo adalah permukaan publik.
        # (Middleware allowlist demo di app juga menolak path ini;
        # cek di sini adalah lapis kedua bila route dipasang di
        # app lain.)
        from puspa.pwa.deployment_mode import capabilities_for_user

        if not capabilities_for_user(user_id, dsn=request.app.state.dsn).can_diagnostics:
            return JSONResponse(
                {"error": "Export diagnostics tidak tersedia di mode demo/showcase."},
                status_code=403,
            )
        # Hanya event milik user ini; daftar event aplikasi global
        # memuat chat semua user.
        log_lines = _own_log_lines(user_id, getattr(request.app.state, "event", []))
        try:
            document = _scope_trace_to_own_tasks(
                collect_diagnostics(
                    user_id,
                    dsn=request.app.state.dsn,
                    task_id=task_id or None,
                    log_lines=log_lines,
                )
            )
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        if audit_dir is not None:
            from puspa.ledger.audit import AuditExportLog

            AuditExportLog(audit_dir).record(
                exporter=user_id,
                rows=sum(document["counts"].values()),
                truncated=any(document["truncated"].values()),
                filters={"kind": "diagnostics", "task_id": task_id},
            )
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
        body = json.dumps(document, indent=2, ensure_ascii=False)
        return Response(
            content=body,
            media_type="application/json",
            headers={
                "Content-Disposition": (f'attachment; filename="puspa-diagnostics-{stamp}.json"')
            },
        )
