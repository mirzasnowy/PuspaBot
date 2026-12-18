/**
 * Agent photo picker (V2-26): change the agent's profile photo
 * from Settings.
 *
 * Shows the current photo (or the default Puspa logo), a file
 * input for a new one, and a remove button that restores the
 * logo. The upload goes through `uploadAgentPhoto`; the server
 * keeps one photo per user and refuses anything that is not a
 * displayable image (jpeg, png, webp, gif; at most 2 MiB).
 * A too-large file is refused in the browser first, before any
 * upload, with the limit in the visible helper text.
 */
import { useEffect, useState } from "react";
import {
  deleteAgentPhoto,
  fetchAgentAvatar,
  uploadAgentPhoto,
  type AvatarStatus,
} from "../api/client";
import { avatarPhotoSrc } from "../state/avatar";
import { AgentAvatar } from "./AgentAvatar";
import { useLanguage } from "../state/language";

const MAX_PHOTO_BYTES = 2 * 1024 * 1024;
const ACCEPT = "image/jpeg,image/png,image/webp,image/gif";

export function AgentPhotoPicker() {
  const { t } = useLanguage();
  const [status, setStatus] = useState<AvatarStatus | null>(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    fetchAgentAvatar()
      .then((loaded) => {
        if (!cancelled) setStatus(loaded);
      })
      .catch(() => {
        if (!cancelled) setMessage(t("ui.photo.load_failed", "Foto belum bisa dimuat. Logo dipakai."));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  async function onPickFile(event: React.ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) return;
    if (file.size > MAX_PHOTO_BYTES) {
      setMessage(t("ui.photo.too_big", "Foto terlalu besar. Maksimal 2 MB."));
      return;
    }
    setBusy(true);
    setMessage("");
    try {
      const saved = await uploadAgentPhoto(file);
      setStatus(saved);
      setMessage(t("ui.photo.saved", "Foto tersimpan."));
    } catch (err) {
setMessage(t("ui.photo.failed", "Foto gagal disimpan. Coba lagi."));
    } finally {
      setBusy(false);
    }
  }

  async function onRemove() {
    setBusy(true);
    setMessage("");
    try {
      await deleteAgentPhoto();
      setStatus({
        ok: true,
        has_photo: false,
        photo_url: null,
        updated_at: null,
        mime_type: null,
      });
      setMessage(t("ui.photo.removed", "Foto dihapus. Logo dipakai lagi."));
    } catch (err) {
setMessage(t("ui.photo.remove_failed", "Foto gagal dihapus. Coba lagi."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <AgentAvatar state="idle" photoSrc={avatarPhotoSrc(status)} />
      <p className="muted">
        {status?.has_photo
          ? t("ui.photo.current", "Foto Puspa terpasang.")
          : t("ui.photo.none", "Belum ada foto. Logo Puspa dipakai.")}
      </p>
      <label htmlFor="agent-photo-input">{t("ui.photo.new", "Foto baru")}</label>
      <input
        id="agent-photo-input"
        name="agent-photo"
        type="file"
        accept={ACCEPT}
        aria-describedby="agent-photo-help"
        onChange={(event) => void onPickFile(event)}
        disabled={busy}
      />
      <p id="agent-photo-help" className="muted">
{t("ui.photo.help", "JPEG, PNG, WebP, atau GIF. Maksimal 2 MB.")}
      </p>
      {status?.has_photo ? (
        <button type="button" className="button-secondary" onClick={() => void onRemove()} disabled={busy}>
          {busy ? t("ui.photo.removing", "Menghapus…") : t("ui.photo.remove", "Hapus foto")}
        </button>
      ) : null}
      {message ? (
        <p className="muted" role="status">
          {message}
        </p>
      ) : null}
    </div>
  );
}
