import { useEffect, useState } from "react";
import {
  gateFromBootstrap,
  type DeploymentGate,
  type PuspaBootstrap,
} from "../api/bootstrap";

/**
 * Gate UI deny-by-default untuk form key (BYOK/routing/voice/provider).
 *
 * Render pertama hanya boleh membuka form bila bootstrap server
 * eksplisit private (lihat gateFromBootstrap). Bootstrap tidak ada /
 * shell lama dari cache service worker = "unknown": form TIDAK mount,
 * lalu /health + /api/demo/status dicek; form hanya mount bila
 * keduanya eksplisit private + BYOK boleh disimpan + bukan user demo.
 * Fetch gagal / jawaban tidak eksplisit = tetap tertutup.
 */
export function useDeploymentGate(bootstrap?: PuspaBootstrap): DeploymentGate {
  const [gate, setGate] = useState<DeploymentGate>(() =>
    gateFromBootstrap(bootstrap),
  );

  useEffect(() => {
    const initial = gateFromBootstrap(bootstrap);
    setGate(initial);
    if (initial !== "unknown") return;
    let cancelled = false;
    Promise.all([
      fetch("/health", { credentials: "same-origin" })
        .then((r) => (r.ok ? r.json() : null))
        .catch(() => null),
      fetch("/api/demo/status", { credentials: "same-origin" })
        .then((r) => (r.ok ? r.json() : null))
        .catch(() => null),
    ]).then(([health, status]) => {
      if (cancelled) return;
      const explicitPrivate =
        health?.deployment_mode === "private" &&
        health?.byok_storage_enabled === true &&
        status?.deployment_mode === "private" &&
        status?.byok_storage_enabled === true &&
        status?.demo_mode === false &&
        status?.is_demo_user === false;
      const explicitBlocked =
        health?.deployment_mode === "showcase" ||
        health?.deployment_mode === "hosted" ||
        status?.deployment_mode === "showcase" ||
        status?.deployment_mode === "hosted" ||
        status?.demo_mode === true ||
        status?.is_demo_user === true;
      if (explicitPrivate) setGate("private");
      else if (explicitBlocked) setGate("blocked");
      // Selain itu tetap "unknown" = tertutup.
    });
    return () => {
      cancelled = true;
    };
  }, [bootstrap]);

  return gate;
}
