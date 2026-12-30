"""Archive boundary tests for issue #30 (S2/S3)."""

from __future__ import annotations

import bz2
import gzip
import io
import stat
import tarfile
import tempfile
import zipfile
from pathlib import Path

import pytest

import src.handlers.archive as archive_module
from src.handlers.archive import ArchiveConverter, ArchiveSafetyError
from src.registry import UnsupportedFormatError


@pytest.fixture(autouse=True)
def _isolated_temp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep all handler scratch directories inside this test's tmp_path."""
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(scratch))
    return scratch


def _make_zip(path: Path, entries: list[tuple[str, bytes]], *, compression: int = zipfile.ZIP_STORED) -> Path:
    with zipfile.ZipFile(path, "w", compression=compression) as zf:
        for name, data in entries:
            if "\\" in name:
                info = zipfile.ZipInfo("placeholder")
                info.filename = name
                info.orig_filename = name
                zf.writestr(info, data)
            else:
                zf.writestr(name, data)
    return path


def _zip_bytes(entries: list[tuple[str, bytes]], *, compression: int = zipfile.ZIP_STORED) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=compression) as zf:
        for name, data in entries:
            zf.writestr(name, data)
    return buffer.getvalue()


def _make_tar(path: Path, entries: list[tuple[str, bytes]], *, mode: str = "w") -> Path:
    with tarfile.open(path, mode) as tf:
        for name, data in entries:
            info = tarfile.TarInfo(name)
            if name.endswith("/"):
                info.type = tarfile.DIRTYPE
                info.size = 0
                tf.addfile(info)
            else:
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
    return path


def _make_archive(tmp_path: Path, kind: str, entries: list[tuple[str, bytes]]) -> Path:
    if kind == "zip":
        return _make_zip(tmp_path / "sample.zip", entries)
    if kind == "tar":
        return _make_tar(tmp_path / "sample.tar", entries)
    if kind == "tgz":
        return _make_tar(tmp_path / "sample.tgz", entries, mode="w:gz")
    if kind == "gz":
        path = tmp_path / "sample.gz"
        with gzip.open(path, "wb") as stream:
            stream.write(entries[0][1])
        return path
    if kind == "bz2":
        path = tmp_path / "sample.bz2"
        with bz2.open(path, "wb") as stream:
            stream.write(entries[0][1])
        return path
    raise AssertionError(f"Unknown fixture archive kind: {kind}")


def _snapshot(root: Path) -> set[Path]:
    return {path.relative_to(root) for path in root.rglob("*")}


def test_ordinary_archives_convert_across_formats(tmp_path: Path, _isolated_temp: Path) -> None:
    payload = b"ordinary archive content"

    zip_path = _make_zip(tmp_path / "bundle.zip", [("b.md", b"# Note\nBeta body"), ("a.txt", b"Alpha body"), (".hidden.txt", b"secret"), ("notes/c.txt", b"Gamma body")])
    zip_out = ArchiveConverter().convert(zip_path, tmp_path / "zip_out")
    zip_text = zip_out.read_text(encoding="utf-8")
    assert "# bundle — Archive Contents" in zip_text
    assert "- a.txt" in zip_text
    assert "- b.md" in zip_text
    assert "- notes/c.txt" in zip_text
    assert ".hidden.txt" not in zip_text
    assert zip_text.index("=== FILE: a.txt ===") < zip_text.index("=== FILE: b.md ===") < zip_text.index("=== FILE: notes/c.txt ===")
    assert "Alpha body" in zip_text and "# Note\nBeta body" in zip_text and "Gamma body" in zip_text

    tar_path = _make_tar(tmp_path / "bundle.tar", [("./nested/readme.txt", b"Tar body")])
    tar_text = ArchiveConverter().convert(tar_path, tmp_path / "tar_out").read_text(encoding="utf-8")
    assert "=== FILE: nested/readme.txt ===" in tar_text
    assert "Tar body" in tar_text

    tgz_text = ArchiveConverter().convert(_make_tar(tmp_path / "bundle.tgz", [("readme.txt", payload)], mode="w:gz"), tmp_path / "tgz_out").read_text(encoding="utf-8")
    assert "ordinary archive content" in tgz_text
    assert "=== FILE: readme.txt ===" in tgz_text

    gz_out = ArchiveConverter().convert(_make_archive(tmp_path, "gz", [("readme.txt", payload)]), tmp_path / "gz_out")
    gz_text = gz_out.read_text(encoding="utf-8")
    assert gz_out.name == "sample.md"
    assert "=== FILE: sample.txt ===" in gz_text
    assert "ordinary archive content" in gz_text

    bz2_out = ArchiveConverter().convert(_make_archive(tmp_path, "bz2", [("readme.txt", payload)]), tmp_path / "bz2_out")
    bz2_text = bz2_out.read_text(encoding="utf-8")
    assert bz2_out.name == "sample.md"
    assert "=== FILE: sample.txt ===" in bz2_text
    assert "ordinary archive content" in bz2_text

    assert list(_isolated_temp.iterdir()) == []


def test_ordinary_nested_archive_still_converts(tmp_path: Path) -> None:
    inner_bytes = _zip_bytes([("nested.txt", b"Hello nested")])
    outer = _make_zip(tmp_path / "outer.zip", [("inner.zip", inner_bytes)])

    out = ArchiveConverter().convert(outer, tmp_path / "output")
    text = out.read_text(encoding="utf-8")
    assert "=== FILE: inner.zip ===" in text
    assert "# inner — Archive Contents" in text
    assert "Hello nested" in text


@pytest.mark.parametrize("kind", ["zip", "tar", "tgz", "gz", "bz2"])
def test_exact_byte_boundary_across_formats(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    monkeypatch.setattr(archive_module, "ARCHIVE_CHUNK_SIZE", 8)
    payload = b"SECRET-CONTENT-0123456789"
    path = _make_archive(tmp_path, kind, [("data.txt", payload)])

    exact_out = ArchiveConverter(max_bytes=len(payload)).convert(path, tmp_path / "exact")
    assert payload.decode() in exact_out.read_text(encoding="utf-8")

    rejected_out = tmp_path / "rejected"
    with pytest.raises(ArchiveSafetyError, match="byte limit") as excinfo:
        ArchiveConverter(max_bytes=len(payload) - 1).convert(path, rejected_out)
    assert "SECRET-CONTENT" not in str(excinfo.value)
    assert not rejected_out.exists()


@pytest.mark.parametrize("kind", ["zip", "tar", "tgz"])
def test_exact_member_boundary_across_multi_member_formats(tmp_path: Path, kind: str) -> None:
    path = _make_archive(tmp_path, kind, [("one.txt", b"one"), ("two.txt", b"two")])

    exact_out = ArchiveConverter(max_members=2).convert(path, tmp_path / "exact")
    exact_text = exact_out.read_text(encoding="utf-8")
    assert "one" in exact_text and "two" in exact_text

    rejected_out = tmp_path / "rejected"
    with pytest.raises(ArchiveSafetyError, match="member limit"):
        ArchiveConverter(max_members=1).convert(path, rejected_out)
    assert not rejected_out.exists()


@pytest.mark.parametrize("kind", ["gz", "bz2"])
def test_exact_member_boundary_across_single_member_formats(tmp_path: Path, kind: str) -> None:
    path = _make_archive(tmp_path, kind, [("data.txt", b"single")])

    exact_out = ArchiveConverter(max_members=1).convert(path, tmp_path / "exact")
    assert "single" in exact_out.read_text(encoding="utf-8")

    rejected_out = tmp_path / "rejected"
    with pytest.raises(ArchiveSafetyError, match="member limit"):
        ArchiveConverter(max_members=0).convert(path, rejected_out)
    assert not rejected_out.exists()


@pytest.mark.parametrize("bad_name", ["../escape.txt", "nested/../../escape.txt", "/absolute.txt", "C:/escape.txt", "C:\\escape.txt", "..\\escape.txt", "nested\\file.txt", "nested/./file.txt", "nested//file.txt", "file.txt:stream", "CON.txt", "trailing.", "trailing ", "bad?name.txt"])
@pytest.mark.parametrize("kind", ["zip", "tar"])
def test_rejects_traversal_and_ambiguous_paths_without_writes(tmp_path: Path, kind: str, bad_name: str) -> None:
    path = _make_archive(tmp_path, kind, [(bad_name, b"blocked")])
    before = _snapshot(tmp_path)
    output = tmp_path / "output"

    with pytest.raises(ArchiveSafetyError, match="rejected member"):
        ArchiveConverter().convert(path, output)

    assert not output.exists()
    assert _snapshot(tmp_path) == before


@pytest.mark.parametrize("kind", ["zip", "tar", "tgz"])
@pytest.mark.parametrize(("name", "reason"), [
    ("a/" * 4000 + "file.txt", "path length limit"),
    ("a/" * 65 + "file.txt", "path depth limit"),
])
def test_rejects_oversized_member_paths_before_tracking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, name: str, reason: str
) -> None:
    path = _make_archive(tmp_path, kind, [(name, b"blocked")])

    def unexpected_reserve(*args: object, **kwargs: object) -> None:
        pytest.fail("oversized path reached member tracker")

    monkeypatch.setattr(archive_module._MemberTracker, "reserve", unexpected_reserve)
    with pytest.raises(ArchiveSafetyError, match=reason):
        ArchiveConverter().convert(path, tmp_path / "output")
    assert not (tmp_path / "output").exists()


def test_rejects_tar_links_devices_and_special_members(tmp_path: Path) -> None:
    special_types = [tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.CHRTYPE, tarfile.BLKTYPE, tarfile.FIFOTYPE]
    for member_type in special_types:
        path = tmp_path / f"special-{member_type.decode('ascii')}.tar"
        with tarfile.open(path, "w") as tf:
            info = tarfile.TarInfo("unsafe-link")
            info.type = member_type
            info.linkname = "../outside.txt"
            tf.addfile(info)
        before = _snapshot(tmp_path)
        output = tmp_path / f"out-{member_type.decode('ascii')}"

        with pytest.raises(ArchiveSafetyError, match="links, devices, and special files"):
            ArchiveConverter().convert(path, output)

        assert not output.exists()
        assert _snapshot(tmp_path) == before


@pytest.mark.parametrize("mode", [stat.S_IFLNK, stat.S_IFCHR, stat.S_IFBLK, stat.S_IFIFO])
def test_rejects_zip_links_devices_and_special_members(tmp_path: Path, mode: int) -> None:
    path = tmp_path / "special.zip"
    with zipfile.ZipFile(path, "w") as zf:
        info = zipfile.ZipInfo("unsafe-link")
        info.create_system = 3
        info.external_attr = (mode | 0o777) << 16
        zf.writestr(info, b"../outside.txt")
    before = _snapshot(tmp_path)
    output = tmp_path / "output"

    with pytest.raises(ArchiveSafetyError, match="links, devices, and special files"):
        ArchiveConverter().convert(path, output)

    assert not output.exists()
    assert _snapshot(tmp_path) == before


@pytest.mark.parametrize("kind", ["zip", "tar"])
@pytest.mark.parametrize("entries", [
    [("dir/nested/note.txt", b"content"), ("dir/nested/", b""), ("dir/", b"")],
    [("dir/", b""), ("dir/nested/", b""), ("dir/nested/note.txt", b"content")],
])
def test_explicit_directory_before_or_after_contents(
    tmp_path: Path, kind: str, entries: list[tuple[str, bytes]]
) -> None:
    path = _make_archive(tmp_path, kind, entries)
    text = ArchiveConverter().convert(path, tmp_path / "output").read_text(encoding="utf-8")
    assert "=== FILE: dir/nested/note.txt ===" in text
    assert "content" in text


@pytest.mark.parametrize("collision_entries", [[("dup.txt", b"one"), ("dup.txt", b"two")], [("A.txt", b"one"), ("a.txt", b"two")], [("a", b"one"), ("a/b.txt", b"two")], [("a/b.txt", b"one"), ("a", b"two")], [("dir/", b""), ("dir", b"one")], [("dir/note.txt", b"one"), ("dir/", b""), ("DIR/", b"")], [("dir", b"one"), ("dir/", b"")]])
@pytest.mark.parametrize("kind", ["zip", "tar"])
def test_rejects_colliding_members(tmp_path: Path, kind: str, collision_entries: list[tuple[str, bytes]]) -> None:
    path = _make_archive(tmp_path, kind, collision_entries)
    output = tmp_path / "output"

    with pytest.raises(ArchiveSafetyError, match="colliding member"):
        ArchiveConverter().convert(path, output)

    assert not output.exists()


@pytest.mark.parametrize("outer_kind", ["zip", "tar", "tgz"])
def test_nested_archive_charges_shared_byte_budget(tmp_path: Path, outer_kind: str) -> None:
    note = b"SECRET-NESTED-PAYLOAD"
    inner_bytes = _zip_bytes([("note.txt", note)])
    path = _make_archive(tmp_path, outer_kind, [("inner.zip", inner_bytes)])
    total_bytes = len(inner_bytes) + len(note)

    exact_out = ArchiveConverter(max_bytes=total_bytes).convert(path, tmp_path / "exact")
    exact_text = exact_out.read_text(encoding="utf-8")
    assert "# inner — Archive Contents" in exact_text
    assert "SECRET-NESTED-PAYLOAD" in exact_text

    rejected_out = tmp_path / "rejected"
    with pytest.raises(ArchiveSafetyError, match="byte limit") as excinfo:
        ArchiveConverter(max_bytes=total_bytes - 1).convert(path, rejected_out)
    assert "SECRET-NESTED-PAYLOAD" not in str(excinfo.value)
    assert not rejected_out.exists()


@pytest.mark.parametrize("outer_kind", ["zip", "tar"])
def test_nested_archive_charges_shared_member_budget(tmp_path: Path, outer_kind: str) -> None:
    inner_bytes = _zip_bytes([("one.txt", b"one"), ("two.txt", b"two")])
    path = _make_archive(tmp_path, outer_kind, [("inner.zip", inner_bytes)])

    exact_out = ArchiveConverter(max_members=3).convert(path, tmp_path / "exact")
    exact_text = exact_out.read_text(encoding="utf-8")
    assert "one" in exact_text and "two" in exact_text

    rejected_out = tmp_path / "rejected"
    with pytest.raises(ArchiveSafetyError, match="member limit"):
        ArchiveConverter(max_members=2).convert(path, rejected_out)
    assert not rejected_out.exists()


def test_nested_archive_enforces_shared_depth_limit(tmp_path: Path) -> None:
    inner_bytes = _zip_bytes([("note.txt", b"nested depth")])
    path = _make_zip(tmp_path / "outer.zip", [("inner.zip", inner_bytes)])

    exact_out = ArchiveConverter(max_depth=2).convert(path, tmp_path / "exact")
    assert "nested depth" in exact_out.read_text(encoding="utf-8")

    rejected_out = tmp_path / "rejected"
    with pytest.raises(ArchiveSafetyError, match="nesting depth limit"):
        ArchiveConverter(max_depth=1).convert(path, rejected_out)
    assert not rejected_out.exists()


def test_nested_safety_error_propagates_instead_of_falling_back(tmp_path: Path) -> None:
    inner_bytes = _zip_bytes([("../escape.txt", b"blocked")])
    path = _make_zip(tmp_path / "outer.zip", [("inner.zip", inner_bytes)])
    before = _snapshot(tmp_path)
    output = tmp_path / "output"

    with pytest.raises(ArchiveSafetyError, match="rejected member"):
        ArchiveConverter().convert(path, output)

    assert not output.exists()
    assert _snapshot(tmp_path) == before


def test_budget_scope_resets_after_failure(tmp_path: Path) -> None:
    path = _make_zip(tmp_path / "sample.zip", [("note.txt", b"payload")])

    with pytest.raises(ArchiveSafetyError, match="byte limit"):
        ArchiveConverter(max_bytes=1).convert(path, tmp_path / "failed")

    out = ArchiveConverter().convert(path, tmp_path / "ok")
    assert "payload" in out.read_text(encoding="utf-8")


@pytest.mark.parametrize("kind", ["zip", "tar", "tgz", "gz", "bz2"])
def test_compressed_expansion_is_streamed_and_bounded(tmp_path: Path, _isolated_temp: Path, kind: str) -> None:
    payload = b"\0" * (64 * 1024)
    if kind == "zip":
        path = _make_zip(tmp_path / "sample.zip", [("zeros.txt", payload)], compression=zipfile.ZIP_DEFLATED)
    else:
        path = _make_archive(tmp_path, kind, [("zeros.txt", payload)])
    output = tmp_path / "output"

    with pytest.raises(ArchiveSafetyError, match="byte limit"):
        ArchiveConverter(max_bytes=4096).convert(path, output)

    assert not output.exists()
    assert list(_isolated_temp.iterdir()) == []


@pytest.mark.parametrize(("suffix", "raw"), [(".zip", b"PRIVATE-PAYLOAD"), (".tar", b"PRIVATE-PAYLOAD"), (".gz", b"PRIVATE-PAYLOAD"), (".bz2", b"PRIVATE-PAYLOAD")])
def test_malformed_archives_fail_predictably_without_content_leak(tmp_path: Path, suffix: str, raw: bytes) -> None:
    path = tmp_path / f"broken{suffix}"
    path.write_bytes(raw)
    output = tmp_path / "output"

    with pytest.raises(UnsupportedFormatError, match="Could not extract archive") as excinfo:
        ArchiveConverter().convert(path, output)

    assert "PRIVATE-PAYLOAD" not in str(excinfo.value)
    assert not output.exists()
