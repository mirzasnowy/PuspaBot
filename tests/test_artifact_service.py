"""Artifact service: persistence, owner-only download, checksum."""

from __future__ import annotations

import hashlib

import pytest

from puspa.files.artifact_service import (
    ArtifactError,
    ArtifactIntegrityError,
    ArtifactNotFoundError,
    ArtifactPermissionError,
    ArtifactService,
)


@pytest.fixture
def service(tmp_path):
    with ArtifactService(tmp_path / "artifacts") as opened:
        yield opened


def test_put_download_roundtrip_with_checksum(service):
    meta = service.put(
        "user-1", name="laporan.md", content=b"# hasil\n", media_type="text/markdown"
    )
    assert meta.sha256 == hashlib.sha256(b"# hasil\n").hexdigest()
    assert meta.size_bytes == 8
    download = service.download("user-1", meta.artifact_id)
    assert download.content == b"# hasil\n"
    headers = download.headers()
    assert headers["Content-Type"] == "text/markdown"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["ETag"] == f'"{meta.sha256}"'
    assert 'filename="laporan.md"' in headers["Content-Disposition"]
    assert service.verify("user-1", meta.artifact_id) is True


def test_persists_across_reopen(tmp_path):
    with ArtifactService(tmp_path / "artifacts") as first:
        meta = first.put("user-1", name="a.txt", content=b"tetap ada")
    with ArtifactService(tmp_path / "artifacts") as second:
        assert second.download("user-1", meta.artifact_id).content == b"tetap ada"
        assert [m.artifact_id for m in second.list_artifacts("user-1")] == [meta.artifact_id]


def test_other_user_is_403_unknown_is_404(service):
    meta = service.put("user-1", name="a.txt", content=b"rahasia")
    with pytest.raises(ArtifactPermissionError) as caught:
        service.download("user-2", meta.artifact_id)
    assert caught.value.status == 403
    with pytest.raises(ArtifactPermissionError):
        service.delete("user-2", meta.artifact_id)
    with pytest.raises(ArtifactNotFoundError) as missing:
        service.download("user-1", "0" * 32)
    assert missing.value.status == 404
    with pytest.raises(ArtifactNotFoundError):
        service.download("user-1", "../../etc/passwd")
    assert service.list_artifacts("user-2") == []


def test_hostile_filename_cannot_escape_root(service, tmp_path):
    meta = service.put("user-1", name="../../evil.sh", content=b"x")
    assert meta.name == "evil.sh"
    assert not (tmp_path / "evil.sh").exists()
    assert service.download("user-1", meta.artifact_id).content == b"x"


def test_corrupted_blob_is_refused(service, tmp_path):
    meta = service.put("user-1", name="a.txt", content=b"asli")
    blob = tmp_path / "artifacts" / "blobs" / meta.artifact_id
    blob.write_bytes(b"palsu!")
    assert service.verify("user-1", meta.artifact_id) is False
    with pytest.raises(ArtifactIntegrityError):
        service.download("user-1", meta.artifact_id)


def test_delete_removes_metadata_and_blob(service, tmp_path):
    meta = service.put("user-1", name="a.txt", content=b"x")
    assert service.delete("user-1", meta.artifact_id) is True
    assert not (tmp_path / "artifacts" / "blobs" / meta.artifact_id).exists()
    with pytest.raises(ArtifactNotFoundError):
        service.download("user-1", meta.artifact_id)


def test_validation(service):
    with pytest.raises(ArtifactError):
        service.put("user-1", name="  ", content=b"x")
    with pytest.raises(ArtifactError):
        service.put("user-1", name="a.txt", content=b"x", media_type="not a type")
    small = ArtifactService(service._root / "small", max_bytes=3)
    with pytest.raises(ArtifactError):
        small.put("user-1", name="a.txt", content=b"1234")
    small.close()
