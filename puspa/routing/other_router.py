"""Router "Lainnya": teks bebas user hanya ke capability terdaftar.

Saat user memilih Lainnya lalu menulis bebas, teks itu tidak boleh
menjadi aksi karangan. Aturannya:

- Hanya capability yang terdaftar di registry yang bisa dipilih.
  Teks yang tidak cocok dengan apa pun tidak dijalankan; user ditanya
  mau yang mana dari daftar yang memang ada.
- Ambigu (dua capability sama-sama cocok) tidak ditebak: user ditanya
  dengan kandidatnya sebagai pilihan.
- Capability berisiko (kirim keluar, bayar, baca file) tidak pernah
  langsung jalan dari router ini. Hasilnya permintaan kartu
  persetujuan; eksekusi hanya lewat jalur approval
  (``puspa.workflow.executor_service``) setelah user menyetujui isi
  persisnya.
- Capability aman yang cocok tunggal diteruskan sebagai ``routed``
  ke pemanggil; router sendiri tidak mengeksekusi apa pun.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = [
    "Capability",
    "CapabilityRegistry",
    "RouteResult",
    "default_registry",
    "route_other",
]


@dataclass(frozen=True)
class Capability:
    """Satu kemampuan nyata yang boleh dipilih lewat Lainnya."""

    name: str
    label: str
    keywords: tuple[str, ...]
    risky: bool = False
    #: Kind kartu persetujuan bila risky (mis. ``send_email``).
    approval_kind: str | None = None


@dataclass(frozen=True)
class RouteResult:
    """Hasil routing: ``routed`` | ``ask`` | ``approval``.

    ``ask`` membawa ``question`` + ``candidates`` (nama capability
    terdaftar) untuk ditampilkan sebagai pilihan. ``approval``
    membawa ``approval`` berisi kind/target/summary siap dibuatkan
    kartu persetujuan oleh pemanggil. Router tidak mengeksekusi.
    """

    status: str
    capability: str | None = None
    candidates: tuple[str, ...] = ()
    question: str = ""
    approval: dict | None = None
    text: str = ""


class CapabilityRegistry:
    """Daftar capability yang boleh dipilih. Di luar daftar = tidak ada."""

    def __init__(self, capabilities=()):
        self._by_name: dict[str, Capability] = {}
        for capability in capabilities:
            self.register(capability)

    def register(self, capability: Capability) -> None:
        if capability.risky and not capability.approval_kind:
            raise ValueError(
                f"capability berisiko {capability.name!r} wajib punya approval_kind"
            )
        self._by_name[capability.name] = capability

    def get(self, name: str) -> Capability | None:
        return self._by_name.get(name)

    def names(self) -> tuple[str, ...]:
        return tuple(self._by_name)

    def all(self) -> tuple[Capability, ...]:
        return tuple(self._by_name.values())


def default_registry() -> CapabilityRegistry:
    """Capability chat yang benar-benar ada jalurnya saat ini.

    Aman = baca/cek saja. Berisiko = kirim keluar, bayar, baca file:
    selalu lewat kartu persetujuan dulu.
    """
    return CapabilityRegistry(
        [
            Capability(
                name="price_check",
                label="Cek harga",
                keywords=("harga", "price", "banding harga", "compare price", "murah"),
            ),
            Capability(
                name="bill_check",
                label="Cek tagihan",
                keywords=("cek tagihan", "tagihan berapa", "check bill", "bill amount"),
            ),
            Capability(
                name="create_file",
                label="Buatkan file",
                keywords=("buatkan file", "buat file", "bikin file", "create file", "make file"),
            ),
            Capability(
                name="memory_recall",
                label="Ingat memori saya",
                keywords=("ingat", "memori", "recall", "remember", "catatan saya"),
            ),
            Capability(
                name="read_file",
                label="Baca file",
                keywords=("baca file", "buka file", "lihat file", "read file", "open file"),
                risky=True,
                approval_kind="read_file",
            ),
            Capability(
                name="send_email",
                label="Kirim email",
                keywords=("kirim email", "kirim surel", "send email", "email ke", "email to"),
                risky=True,
                approval_kind="send_email",
            ),
            Capability(
                name="pay_bill",
                label="Bayar tagihan",
                keywords=("bayar tagihan", "bayar pln", "bayar pdam", "pay bill", "pay the bill"),
                risky=True,
                approval_kind="pay_bill",
            ),
        ]
    )


_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_FILE_RE = re.compile(r"(/[\w./-]+|[\w.-]+\.(?:txt|pdf|md|csv|json))")


def _score(capability: Capability, lowered: str) -> int:
    score = 0
    for keyword in capability.keywords:
        if keyword in lowered:
            # Frasa panjang lebih spesifik daripada kata tunggal.
            score += 2 if " " in keyword else 1
    if capability.name.replace("_", " ") in lowered:
        score += 2
    return score


def _approval_payload(capability: Capability, text: str) -> dict:
    target = ""
    if capability.approval_kind == "send_email":
        match = _EMAIL_RE.search(text)
        target = match.group(0) if match else "penerima belum disebut"
    elif capability.approval_kind == "read_file":
        match = _FILE_RE.search(text)
        target = match.group(1) if match else "file belum disebut"
    elif capability.approval_kind == "pay_bill":
        lowered = text.lower()
        target = "PLN" if "pln" in lowered else "PDAM" if "pdam" in lowered else "tagihan"
    return {
        "kind": capability.approval_kind,
        "target": target,
        "summary": f"{capability.label}: {target}" if target else capability.label,
        "content": {
            "action": capability.approval_kind,
            "summary": capability.label,
            "request": text[:2000],
            "simulated": False,
        },
    }


def route_other(
    text: str,
    *,
    registry: CapabilityRegistry | None = None,
    locale: str | None = None,
) -> RouteResult:
    """Rutekan teks Lainnya. Tidak pernah mengeksekusi apa pun."""
    en = locale == "en"
    registry = registry or default_registry()
    raw = (text or "").strip()
    if not raw:
        return RouteResult(
            status="ask",
            candidates=registry.names(),
            question=(
                "What would you like to do? Pick one of these."
                if en
                else "Mau melakukan apa? Pilih salah satu yang tersedia."
            ),
            text=raw,
        )
    lowered = raw.lower()
    scored = [
        (score, capability)
        for capability in registry.all()
        if (score := _score(capability, lowered)) > 0
    ]
    if not scored:
        return RouteResult(
            status="ask",
            candidates=registry.names(),
            question=(
                "I do not have that capability yet. Pick one of these instead."
                if en
                else "Kemampuan itu belum ada. Pilih salah satu yang tersedia ini."
            ),
            text=raw,
        )
    scored.sort(key=lambda item: item[0], reverse=True)
    top_score = scored[0][0]
    top = [capability for score, capability in scored if score == top_score]
    if len(top) > 1:
        labels = ", ".join(capability.label for capability in top)
        return RouteResult(
            status="ask",
            candidates=tuple(capability.name for capability in top),
            question=(
                f"Did you mean: {labels}? Pick one."
                if en
                else f"Maksudmu yang mana: {labels}? Pilih satu."
            ),
            text=raw,
        )
    capability = top[0]
    if capability.risky:
        return RouteResult(
            status="approval",
            capability=capability.name,
            approval=_approval_payload(capability, raw),
            text=raw,
        )
    return RouteResult(status="routed", capability=capability.name, text=raw)
