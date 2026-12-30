"""Archive converter handler (.zip, .tar, .gz, .tgz, .bz2)."""

from __future__ import annotations

import bz2
import contextvars
import gzip
import os
import stat
import tarfile
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

from ..registry import Converter, UnsupportedFormatError, convert_file

ARCHIVE_EXTENSIONS = frozenset({".zip", ".tar", ".gz", ".tgz", ".bz2"})

IGNORE_NAMES = {".DS_Store", "desktop.ini", "thumbs.db"}

MAX_ARCHIVE_MEMBERS = 1000
MAX_ARCHIVE_BYTES = 100 * 1024 * 1024
MAX_ARCHIVE_DEPTH = 4
MAX_ARCHIVE_MEMBER_PATH_LENGTH = 4096
MAX_ARCHIVE_MEMBER_PATH_DEPTH = 64
ARCHIVE_CHUNK_SIZE = 64 * 1024

_WINDOWS_RESERVED_NAMES = frozenset({"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))})


class ArchiveSafetyError(UnsupportedFormatError):
    """Raised when an archive member violates a safety policy or resource limit."""


@dataclass
class _ArchiveBudget:
    max_members: int
    max_bytes: int
    max_depth: int
    members: int = 0
    bytes: int = 0
    depth: int = 0


_ACTIVE_ARCHIVE_BUDGET: contextvars.ContextVar[_ArchiveBudget | None] = contextvars.ContextVar("tokens_md_archive_budget", default=None)


class _MemberTracker:
    """Tracks normalized member paths to reject duplicate and file/directory collisions."""

    def __init__(self) -> None:
        self._files: set[str] = set()
        self._dirs: set[str] = set()
        self._explicit_dirs: set[str] = set()
        self._root_seen = False

    def reserve(self, parts: tuple[str, ...], is_dir: bool, archive_name: str, member_name: str) -> None:
        if not parts:
            if not is_dir:
                raise ArchiveSafetyError(f"Archive '{archive_name}' has an invalid root file member '{member_name}'.")
            if self._root_seen:
                raise ArchiveSafetyError(f"Archive '{archive_name}' has a colliding member '{member_name}'.")
            self._root_seen = True
            return

        key = "/".join(part.casefold() for part in parts)
        if key in self._files or key in self._explicit_dirs or (not is_dir and key in self._dirs):
            raise ArchiveSafetyError(f"Archive '{archive_name}' has a colliding member '{member_name}'.")

        ancestors: list[str] = []
        for part in parts[:-1]:
            ancestors.append(part.casefold())
            ancestor_key = "/".join(ancestors)
            if ancestor_key in self._files:
                raise ArchiveSafetyError(f"Archive '{archive_name}' has a colliding member '{member_name}'.")

        for end in range(1, len(parts)):
            self._dirs.add("/".join(part.casefold() for part in parts[:end]))
        if is_dir:
            self._dirs.add(key)
            self._explicit_dirs.add(key)
        else:
            self._files.add(key)


def _reject_member(archive_name: str, member_name: object, reason: str) -> None:
    raise ArchiveSafetyError(f"Archive '{archive_name}' rejected member {member_name!r}: {reason}.")


def _validate_member_name(name: str, archive_name: str) -> tuple[tuple[str, ...], bool]:
    """Validate a relative member path and return its normalized parts and directory hint."""
    if not isinstance(name, str) or not name:
        _reject_member(archive_name, name, "empty member name")
    if len(name) > MAX_ARCHIVE_MEMBER_PATH_LENGTH:
        raise ArchiveSafetyError(f"Archive '{archive_name}' rejected member: path length limit exceeded.")
    if name.count("/") > MAX_ARCHIVE_MEMBER_PATH_DEPTH:
        _reject_member(archive_name, name, "path depth limit exceeded")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        _reject_member(archive_name, name, "control characters are not allowed")
    if "\\" in name:
        _reject_member(archive_name, name, "ambiguous Windows path separator")
    if ":" in name:
        _reject_member(archive_name, name, "drive letters and alternate streams are not allowed")
    if name.startswith("/"):
        _reject_member(archive_name, name, "absolute path is not allowed")

    is_dir_hint = name.endswith("/")
    normalized = name
    while normalized.startswith("./"):
        normalized = normalized[2:]
    if normalized == ".":
        normalized = ""
    if normalized == "":
        if is_dir_hint or name in {".", "./"}:
            return (), True
        _reject_member(archive_name, name, "empty member path")
    if normalized.startswith("/"):
        _reject_member(archive_name, name, "absolute path is not allowed")

    raw_parts = normalized[:-1].split("/") if normalized.endswith("/") else normalized.split("/")
    if len(raw_parts) > MAX_ARCHIVE_MEMBER_PATH_DEPTH:
        _reject_member(archive_name, name, "path depth limit exceeded")
    parts: list[str] = []
    for part in raw_parts:
        if part in {"", ".", ".."}:
            _reject_member(archive_name, name, "relative traversal or empty path segment is not allowed")
        if part != part.rstrip(" ."):
            _reject_member(archive_name, name, "trailing dot or space is ambiguous on Windows")
        if any(ch in '<>"|?*' for ch in part):
            _reject_member(archive_name, name, "reserved path characters are not allowed")
        if part.split(".", 1)[0].rstrip(" ").upper() in _WINDOWS_RESERVED_NAMES:
            _reject_member(archive_name, name, "reserved Windows device name is not allowed")
        parts.append(part)
    return tuple(parts), is_dir_hint


def _member_destination(extract_dir: Path, parts: tuple[str, ...], archive_name: str, member_name: str) -> Path:
    destination = extract_dir.joinpath(*parts)
    try:
        root = extract_dir.resolve()
        resolved = destination.resolve(strict=False)
    except OSError as exc:
        raise ArchiveSafetyError(f"Archive '{archive_name}' rejected member {member_name!r}: could not resolve destination ({exc}).") from exc
    if not resolved.is_relative_to(root):
        _reject_member(archive_name, member_name, "resolved path escapes the extraction root")
    return destination


def _charge_member(budget: _ArchiveBudget, archive_name: str, member_name: str) -> None:
    if budget.members >= budget.max_members:
        raise ArchiveSafetyError(f"Archive '{archive_name}' exceeded the shared member limit ({budget.max_members}) at member {member_name!r}.")
    budget.members += 1


def _write_member(stream, destination: Path, archive_name: str, member_name: str, budget: _ArchiveBudget) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("xb") as out_file:
        while True:
            chunk = stream.read(ARCHIVE_CHUNK_SIZE)
            if not chunk:
                break
            if budget.bytes + len(chunk) > budget.max_bytes:
                raise ArchiveSafetyError(f"Archive '{archive_name}' exceeded the shared extracted byte limit ({budget.max_bytes}) at member {member_name!r}.")
            budget.bytes += len(chunk)
            out_file.write(chunk)


def _zip_member_is_dir(info: zipfile.ZipInfo, archive_name: str) -> bool:
    mode = info.external_attr >> 16
    file_type = stat.S_IFMT(mode)
    has_dir_name = info.is_dir()
    if file_type == stat.S_IFDIR:
        return True
    if file_type == stat.S_IFREG:
        if has_dir_name:
            _reject_member(archive_name, info.filename, "file member has a directory name")
        return False
    if file_type == 0:
        return has_dir_name
    _reject_member(archive_name, info.filename, "links, devices, and special files are not allowed")
    return False


def _compressed_member_name(input_path: Path) -> str:
    out_name = input_path.stem if input_path.stem != input_path.name else f"{input_path.stem}.txt"
    if not Path(out_name).suffix:
        out_name = f"{out_name}.txt"
    return out_name


class ArchiveConverter(Converter):
    """Unpacks archive files (.zip, .tar, .tgz, etc.) and converts contained documents into a unified Markdown output."""

    extensions = ARCHIVE_EXTENSIONS
    name = "archive"

    def __init__(self, *, max_members: int | None = None, max_bytes: int | None = None, max_depth: int | None = None) -> None:
        self.max_members = MAX_ARCHIVE_MEMBERS if max_members is None else max_members
        self.max_bytes = MAX_ARCHIVE_BYTES if max_bytes is None else max_bytes
        self.max_depth = MAX_ARCHIVE_DEPTH if max_depth is None else max_depth

    def convert(self, input_path: Path, output_dir: Path, **kwargs: object) -> Path:
        active_budget = _ACTIVE_ARCHIVE_BUDGET.get()
        owns_budget = active_budget is None
        budget = _ArchiveBudget(self.max_members, self.max_bytes, self.max_depth) if active_budget is None else active_budget
        token = _ACTIVE_ARCHIVE_BUDGET.set(budget) if owns_budget else None
        try:
            if budget.depth + 1 > budget.max_depth:
                raise ArchiveSafetyError(f"Archive '{input_path.name}' exceeded the shared nesting depth limit ({budget.max_depth}).")
            budget.depth += 1
            try:
                return self._convert_with_budget(input_path, output_dir, budget, kwargs)
            finally:
                budget.depth -= 1
        finally:
            if token is not None:
                _ACTIVE_ARCHIVE_BUDGET.reset(token)

    def _convert_with_budget(self, input_path: Path, output_dir: Path, budget: _ArchiveBudget, kwargs: dict[str, object]) -> Path:
        suffix = input_path.suffix.lower()
        archive_name = input_path.name
        extracted_files: list[Path] = []

        with tempfile.TemporaryDirectory() as tmp_dir_str:
            tmp_dir = Path(tmp_dir_str)
            extract_dir = tmp_dir / "extracted"
            extract_dir.mkdir(parents=True, exist_ok=True)

            try:
                if suffix == ".zip":
                    self._extract_zip(input_path, extract_dir, budget)
                elif suffix in {".tar", ".tgz"}:
                    self._extract_tar(input_path, extract_dir, budget)
                elif suffix == ".gz":
                    self._extract_compressed(input_path, extract_dir, budget, gzip.open, archive_name)
                elif suffix == ".bz2":
                    self._extract_compressed(input_path, extract_dir, budget, bz2.open, archive_name)
                else:
                    raise UnsupportedFormatError(f"Unsupported archive format '{suffix}'")
            except ArchiveSafetyError:
                raise
            except UnsupportedFormatError:
                raise
            except Exception as exc:
                raise UnsupportedFormatError(f"Could not extract archive '{archive_name}': {exc}") from exc

            for root, _, filenames in os.walk(extract_dir):
                rel_parts = Path(root).relative_to(extract_dir).parts
                if any(part.startswith(".") or part == "__MACOSX" for part in rel_parts):
                    continue
                for fname in filenames:
                    if fname in IGNORE_NAMES or fname.startswith("."):
                        continue
                    extracted_files.append(Path(root) / fname)

            if not extracted_files:
                raise UnsupportedFormatError(f"Archive '{archive_name}' contains no readable files.")

            extracted_files.sort(key=lambda p: str(p.relative_to(extract_dir)).lower())

            sections: list[str] = [f"# {input_path.stem} — Archive Contents", ""]
            sections.append("## Table of Contents")
            for fpath in extracted_files:
                rel = fpath.relative_to(extract_dir).as_posix()
                sections.append(f"- {rel}")
            sections.append("")

            for fpath in extracted_files:
                rel = fpath.relative_to(extract_dir).as_posix()
                sections.append(f"=== FILE: {rel} ===")

                if fpath.suffix.lower() in {".md", ".markdown", ".txt"}:
                    text = fpath.read_text(encoding="utf-8", errors="replace")
                    sections.append(text)
                else:
                    try:
                        single_out_dir = tmp_dir / "converted"
                        single_out_dir.mkdir(parents=True, exist_ok=True)
                        out_md = convert_file(fpath, single_out_dir, **kwargs)
                        text = out_md.read_text(encoding="utf-8", errors="replace")
                        sections.append(text)
                    except ArchiveSafetyError:
                        raise
                    except Exception:
                        try:
                            text = fpath.read_text(encoding="utf-8", errors="replace")
                            lang = fpath.suffix.lstrip(".").lower()
                            sections.append(f"```{lang}\n{text}\n```")
                        except Exception:
                            sections.append("*(Binary or unparseable content omitted)*")

                sections.append("")

            output_dir.mkdir(parents=True, exist_ok=True)
            output_path = output_dir / f"{input_path.stem}.md"
            output_path.write_text("\n".join(sections), encoding="utf-8")
            return output_path

    def _extract_zip(self, input_path: Path, extract_dir: Path, budget: _ArchiveBudget) -> None:
        archive_name = input_path.name
        tracker = _MemberTracker()
        with zipfile.ZipFile(input_path, "r") as zf:
            for info in zf.infolist():
                raw_name = getattr(info, "orig_filename", "") or info.filename
                if raw_name != info.filename:
                    _validate_member_name(raw_name, archive_name)
                parts, is_dir_hint = _validate_member_name(info.filename, archive_name)
                is_dir = _zip_member_is_dir(info, archive_name)
                if is_dir_hint and not is_dir:
                    _reject_member(archive_name, info.filename, "file member has a directory name")
                if info.flag_bits & 0x41:
                    _reject_member(archive_name, info.filename, "encrypted members are not allowed")

                _charge_member(budget, archive_name, info.filename)
                tracker.reserve(parts, is_dir, archive_name, info.filename)
                if not parts:
                    continue
                destination = _member_destination(extract_dir, parts, archive_name, info.filename)
                if is_dir:
                    destination.mkdir(parents=True, exist_ok=True)
                else:
                    with zf.open(info, "r") as stream:
                        _write_member(stream, destination, archive_name, info.filename, budget)

    def _extract_tar(self, input_path: Path, extract_dir: Path, budget: _ArchiveBudget) -> None:
        archive_name = input_path.name
        tracker = _MemberTracker()
        with tarfile.open(input_path, "r:*") as tf:
            for member in tf:
                parts, is_dir_hint = _validate_member_name(member.name, archive_name)
                if member.isdir():
                    is_dir = True
                elif member.isreg():
                    if is_dir_hint:
                        _reject_member(archive_name, member.name, "file member has a directory name")
                    is_dir = False
                else:
                    _reject_member(archive_name, member.name, "links, devices, and special files are not allowed")

                _charge_member(budget, archive_name, member.name)
                tracker.reserve(parts, is_dir, archive_name, member.name)
                if not parts:
                    continue
                destination = _member_destination(extract_dir, parts, archive_name, member.name)
                if is_dir:
                    destination.mkdir(parents=True, exist_ok=True)
                else:
                    stream = tf.extractfile(member)
                    if stream is None:
                        raise UnsupportedFormatError(f"Could not read regular member '{member.name}' from archive '{archive_name}'.")
                    with stream:
                        _write_member(stream, destination, archive_name, member.name, budget)

    def _extract_compressed(self, input_path: Path, extract_dir: Path, budget: _ArchiveBudget, opener, archive_name: str) -> None:
        member_name = _compressed_member_name(input_path)
        parts, is_dir_hint = _validate_member_name(member_name, archive_name)
        if not parts or is_dir_hint:
            _reject_member(archive_name, member_name, "invalid compressed member name")
        tracker = _MemberTracker()
        _charge_member(budget, archive_name, member_name)
        tracker.reserve(parts, False, archive_name, member_name)
        destination = _member_destination(extract_dir, parts, archive_name, member_name)
        with opener(input_path, "rb") as stream:
            _write_member(stream, destination, archive_name, member_name, budget)
