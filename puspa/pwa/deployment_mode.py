"""DeploymentMode: satu sumber kebenaran mode deploy + capability.

Konsep produk (koreksi Nero 17 Des 2026): PuspaBot privat lokal
per user adalah produknya; Render publik hanya showcase simulasi;
hosted berbayar terpisah dengan isolasi tenant penuh. Tiga mode:

- ``private``  — instance privat milik user sendiri (self-host
  lokal). Semua capability milik user sendiri boleh: simpan BYOK
  key di vault, model lokal, diagnostics, computer panel.
- ``showcase`` — showcase publik simulasi (``PUSPA_DEMO_MODE=1``
  atau user-nya user demo, di mode serve apa pun). Hanya chat
  simulasi, approval demo, audit sendiri, memori sendiri. Tidak
  boleh simpan/test key asli, diagnostics, computer, operator.
- ``hosted``   — hosted multi-tenant (``PUSPA_SERVE_MODE=hosted``,
  bukan demo). User asli boleh simpan BYOK key miliknya dan
  diagnostics miliknya, tapi tidak ada panel computer/operator
  mesin dan guard SSRF ketat.

Semua guard (middleware allowlist demo, simpan/test BYOK,
diagnostics, model lokal, SSRF) membaca capability dari sini,
bukan mengecek env/flag tersebar sendiri-sendiri.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from enum import StrEnum

__all__ = [
    "Capabilities",
    "DeploymentMode",
    "capabilities_for",
    "capabilities_for_user",
    "resolve_deployment_mode",
    "startup_config_problems",
]


class DeploymentMode(StrEnum):
    PRIVATE = "private"
    SHOWCASE = "showcase"
    HOSTED = "hosted"


@dataclass(frozen=True)
class Capabilities:
    """Apa yang boleh dilakukan user pada satu mode deploy."""

    mode: DeploymentMode
    can_chat: bool = True
    can_demo_approvals: bool = True
    can_own_audit: bool = True
    can_own_memory: bool = True
    can_store_byok_key: bool = True
    can_test_byok_key: bool = True
    can_use_session_byok_key: bool = True
    can_diagnostics: bool = True
    can_computer: bool = True
    can_operator_admin: bool = True
    local_model_allowed: bool = True
    ssrf_strict: bool = False


_CAPABILITIES = {
    DeploymentMode.PRIVATE: Capabilities(mode=DeploymentMode.PRIVATE),
    DeploymentMode.SHOWCASE: Capabilities(
        mode=DeploymentMode.SHOWCASE,
        can_store_byok_key=False,
        can_test_byok_key=True,
        can_use_session_byok_key=True,
        can_diagnostics=False,
        can_computer=False,
        can_operator_admin=False,
        local_model_allowed=False,
        ssrf_strict=True,
    ),
    DeploymentMode.HOSTED: Capabilities(
        mode=DeploymentMode.HOSTED,
        can_computer=False,
        can_operator_admin=False,
        local_model_allowed=False,
        ssrf_strict=True,
    ),
}


def _env_flag(env, name: str) -> bool:
    return str((env if env is not None else os.environ).get(name, "")).strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def resolve_deployment_mode(
    *,
    demo_mode: bool | None = None,
    serve_mode: str | None = None,
    is_demo_user: bool = False,
    env=None,
) -> DeploymentMode:
    """Mode dari fakta deploy + fakta user.

    User demo selalu showcase, mode serve apa pun. Demo mode
    menyala = showcase untuk semua. Selain itu hosted bila serve
    mode hosted, sisanya private."""
    if demo_mode is None:
        demo_mode = _env_flag(env, "PUSPA_DEMO_MODE")
    if serve_mode is None:
        serve_mode = (
            str((env if env is not None else os.environ).get("PUSPA_SERVE_MODE", ""))
            .strip()
            .lower()
        )
    if demo_mode or is_demo_user:
        return DeploymentMode.SHOWCASE
    if serve_mode == "hosted":
        return DeploymentMode.HOSTED
    return DeploymentMode.PRIVATE


def capabilities_for(mode: DeploymentMode) -> Capabilities:
    return _CAPABILITIES[DeploymentMode(mode)]


def capabilities_for_user(
    user_id=None,
    dsn=None,
    *,
    demo_mode: bool | None = None,
    serve_mode: str | None = None,
    is_demo_user: bool | None = None,
    env=None,
) -> Capabilities:
    """Capability untuk satu user (atau konteks server bila
    ``user_id`` None). ``is_demo_user`` bisa diberikan pemanggil
    yang sudah punya cache; bila None dan ada user_id, dicek ke
    tabel user demo."""
    if is_demo_user is None:
        is_demo_user = False
        if user_id:
            try:
                from puspa.pwa.demo_backend import is_demo_user as _is_demo_user

                is_demo_user = bool(_is_demo_user(user_id, dsn=dsn))
            except ImportError:
                # demo_backend tidak terpasang: bukan user demo.
                is_demo_user = False
            except Exception:
                # Status demo tidak bisa dipastikan: fail-closed ke
                # showcase (terbatas), bukan private (P0 18 Dec 2026).
                is_demo_user = True
    mode = resolve_deployment_mode(
        demo_mode=demo_mode,
        serve_mode=serve_mode,
        is_demo_user=is_demo_user,
        env=env,
    )
    caps = capabilities_for(mode)
    # Operator may explicitly run the public demo on a persistent
    # external database + encrypted vault. Then a guest API key is
    # stored per guest in the vault and survives restart/deploy,
    # instead of living only in server memory. Default remains
    # session-only for a plain showcase.
    if mode is DeploymentMode.SHOWCASE and _env_flag(env, "PUSPA_PERSISTENT_BYOK"):
        caps = replace(caps, can_store_byok_key=True)
    return caps


def startup_config_problems(
    *,
    demo_mode: bool | None = None,
    serve_mode: str | None = None,
    vault_ready: bool,
    env=None,
) -> list[str]:
    """Masalah konfigurasi mode untuk log operator saat startup.

    Pesan di sini untuk operator (boleh menyebut nama env), tidak
    pernah dikirim ke user. Aturan:
    - Showcase + seam matikan-guard-SSRF menyala = tidak konsisten
      dan berbahaya (pemanggil wajib gagal start).
    - Private/hosted tanpa vault key = BYOK tidak akan bisa
      disimpan; harus jelas di startup, bukan ketahuan dari error
      saat user menyimpan. Showcase tanpa vault key BOLEH jalan:
      key memang ditolak di sana.
    """
    environ = env if env is not None else os.environ
    mode = resolve_deployment_mode(demo_mode=demo_mode, serve_mode=serve_mode, env=env)
    problems: list[str] = []
    if mode is DeploymentMode.SHOWCASE and _env_flag(environ, "PUSPA_BYOK_ALLOW_LOCAL_BASE_URL"):
        problems.append(
            "FATAL: PUSPA_DEMO_MODE (showcase) bersama "
            "PUSPA_BYOK_ALLOW_LOCAL_BASE_URL=1 mematikan guard SSRF "
            "di showcase publik. Matikan seam itu di deploy publik."
        )
    if mode is not DeploymentMode.SHOWCASE and not vault_ready:
        problems.append(
            f"Vault belum siap di mode {mode.value}: PUSPA_VAULT_MASTER_KEY "
            "(atau PUSPA_VAULT_MASTER_KEY_FILE) belum terpasang/valid, "
            "jadi BYOK key tidak bisa disimpan. Pasang master key acak "
            "kuat sebelum user memakai BYOK."
        )
    if mode is DeploymentMode.SHOWCASE and _env_flag(environ, "PUSPA_PERSISTENT_BYOK"):
        # Opt-in operator: key tamu disimpan persisten per tamu di
        # vault. Itu hanya jujur bila vault siap DAN databasenya
        # persisten (DATABASE_URL/PUSPA_DSN eksternal atau volume
        # persisten); di disk ephemeral key hilang saat redeploy
        # walau UI bilang tersimpan.
        if not vault_ready:
            problems.append(
                "PUSPA_PERSISTENT_BYOK=1 di showcase tapi vault belum siap: "
                "PUSPA_VAULT_MASTER_KEY (atau file-nya) belum terpasang/valid, "
                "jadi key tamu tidak akan bisa disimpan persisten."
            )
        if not (environ.get("DATABASE_URL") or environ.get("PUSPA_DSN")):
            problems.append(
                "PUSPA_PERSISTENT_BYOK=1 tanpa DATABASE_URL/PUSPA_DSN: "
                "vault memakai SQLite lokal; pastikan disk/volume-nya "
                "persisten, kalau tidak key tamu hilang saat redeploy/restart."
            )
    return problems
