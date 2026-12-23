"""Managed immutable versioned local raw document storage."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import hmac
import os
import re
import stat
import uuid
from pathlib import Path, PurePosixPath, PureWindowsPath

from rag.ingestion.hashing import DEFAULT_HASH_BLOCK_SIZE, calculate_file_hash

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_VERSION_DIR_RE = re.compile(r"^v[1-9][0-9]*$")
_TEMP_FILE_RE = re.compile(r"^\.rag-tmp-[0-9a-f]{32}$")
_FORBIDDEN_NAME_CHARS = frozenset('<>:"/\\|?*')
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)
_WINDOWS_LINK_UNSUPPORTED = frozenset({1, 50})


def _normalize_sha256_hash(expected_hash: str) -> str:
    if not isinstance(expected_hash, str) or not _SHA256_RE.fullmatch(expected_hash):
        raise ValueError("expected_hash must be a 64-character hexadecimal SHA-256 digest.")
    return expected_hash.lower()


def _validate_file_name(file_name: str) -> str:
    if not isinstance(file_name, str) or not file_name or not file_name.strip():
        raise ValueError("file_name must be a non-empty string.")
    if file_name in {".", ".."}:
        raise ValueError(f"Unsafe file_name: {file_name!r}.")
    if any(ord(ch) < 32 or ch in _FORBIDDEN_NAME_CHARS for ch in file_name):
        raise ValueError(f"file_name contains forbidden characters: {file_name!r}.")
    if file_name.endswith((" ", ".")):
        raise ValueError(f"file_name must not end with a space or dot: {file_name!r}.")
    if file_name.split(".", 1)[0].rstrip(" ").upper() in _WINDOWS_RESERVED_NAMES:
        raise ValueError(f"file_name uses a Windows reserved device name: {file_name!r}.")
    if _TEMP_FILE_RE.fullmatch(file_name):
        raise ValueError(f"file_name collides with internal staging naming: {file_name!r}.")
    return file_name


def _is_canonical_uuid(segment: str) -> bool:
    try:
        return str(uuid.UUID(segment)) == segment
    except ValueError:
        return False


def _is_redirect(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


class LocalRawStorage:
    """Manages immutable versioned raw document copies on the local filesystem.

    Layout: ``{raw_path}/{document_id}/v{version_number}/{file_name}``.
    All returned paths are canonical resolved absolute ``Path`` objects strictly
    contained in ``self.raw_path``. Finalized files are never overwritten.
    """

    def __init__(self, raw_path: Path, *, block_size: int = DEFAULT_HASH_BLOCK_SIZE) -> None:
        if isinstance(block_size, bool) or not isinstance(block_size, int) or block_size <= 0:
            raise ValueError("block_size must be a positive integer.")

        raw_str = os.fspath(raw_path)
        if not isinstance(raw_str, str) or not raw_str.strip() or "\x00" in raw_str:
            raise ValueError("raw_path must be a non-empty filesystem path.")

        resolved_root = Path(raw_path).resolve()
        if resolved_root.exists() and not resolved_root.is_dir():
            raise ValueError(f"raw_path must be a directory, got file: {resolved_root}")

        self.raw_path = resolved_root
        self.block_size = block_size

    def build_version_path(
        self,
        document_id: uuid.UUID,
        version_number: int,
        file_name: str,
    ) -> Path:
        """Build the deterministic resolved versioned path for a managed raw copy."""
        if not isinstance(document_id, uuid.UUID):
            raise ValueError("document_id must be a uuid.UUID.")
        if (
            isinstance(version_number, bool)
            or not isinstance(version_number, int)
            or version_number <= 0
        ):
            raise ValueError("version_number must be a positive integer.")

        safe_name = _validate_file_name(file_name)
        return self._validate_managed_path(
            Path(str(document_id)) / f"v{version_number}" / safe_name
        )

    def save_document(
        self,
        source_path: Path,
        document_id: uuid.UUID,
        version_number: int,
        file_name: str,
        *,
        expected_hash: str | None = None,
    ) -> Path:
        """Copy a raw source file into immutable versioned storage and verify integrity."""
        target_path = self.build_version_path(document_id, version_number, file_name)
        normalized_expected = (
            _normalize_sha256_hash(expected_hash) if expected_hash is not None else None
        )

        source = Path(source_path)
        source_stat = source.stat()
        if stat.S_ISDIR(source_stat.st_mode):
            raise IsADirectoryError(f"Source path is a directory, expected regular file: {source}")
        if not stat.S_ISREG(source_stat.st_mode):
            raise ValueError(f"Source path is not a regular file: {source}")

        if target_path.exists():
            source_hash = calculate_file_hash(source, block_size=self.block_size)
            if normalized_expected is not None and not hmac.compare_digest(
                source_hash, normalized_expected
            ):
                raise ValueError(
                    f"Source content hash mismatch for {source.name!r}: "
                    f"expected {normalized_expected}, got {source_hash}."
                )
            return self._reuse_or_reject_existing(target_path, source_hash)

        target_path.parent.mkdir(parents=True, exist_ok=True)
        self._validate_managed_path(target_path)

        temp_path = target_path.parent / f".rag-tmp-{uuid.uuid4().hex}"
        published = False
        try:
            streamed_hash = self._copy_to_temp(
                source, temp_path, compute_hash=normalized_expected is None
            )
            stored_hash = calculate_file_hash(temp_path, block_size=self.block_size)
            if normalized_expected is not None:
                if not hmac.compare_digest(stored_hash, normalized_expected):
                    raise ValueError(
                        f"Stored content hash mismatch for {target_path.name!r}: "
                        f"expected {normalized_expected}, got {stored_hash}."
                    )
            elif streamed_hash is None or not hmac.compare_digest(stored_hash, streamed_hash):
                raise OSError(
                    f"Temporary copy integrity check failed for {target_path.name!r}: "
                    f"expected {streamed_hash}, got {stored_hash}."
                )

            try:
                self._publish_without_overwrite(temp_path, target_path)
            except FileExistsError:
                target_path = self._reuse_or_reject_existing(target_path, stored_hash)

            published = True
            return target_path
        finally:
            with contextlib.suppress(OSError):
                temp_path.unlink(missing_ok=True)
            if not published:
                self._prune_empty_dirs(target_path.parent)

    def get_document_path(self, storage_path: str | Path) -> Path:
        """Resolve and verify an existing managed raw document path for reading."""
        resolved = self._validate_managed_path(storage_path)
        try:
            info = resolved.lstat()
        except FileNotFoundError:
            raise FileNotFoundError(f"Managed raw document not found: {resolved}") from None
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"Managed storage path is not a regular file: {resolved}")
        return resolved

    def verify_stored_hash(self, storage_path: str | Path, expected_hash: str) -> bool:
        """Verify that a stored raw file matches its expected SHA-256 content hash."""
        normalized_expected = _normalize_sha256_hash(expected_hash)
        resolved = self.get_document_path(storage_path)
        actual_hash = calculate_file_hash(resolved, block_size=self.block_size)
        return hmac.compare_digest(actual_hash, normalized_expected)

    def cleanup_incomplete_write(self, target_path: str | Path) -> None:
        """Remove staging files in the target version directory; never deletes finalized files."""
        resolved = self._validate_managed_path(target_path, allow_staging=True)

        if _TEMP_FILE_RE.fullmatch(resolved.name):
            if resolved.exists() and stat.S_ISREG(resolved.lstat().st_mode):
                resolved.unlink(missing_ok=True)
            self._prune_empty_dirs(resolved.parent)
            return

        version_dir = resolved.parent
        if version_dir.exists() and version_dir.is_dir():
            for entry in version_dir.iterdir():
                if not _TEMP_FILE_RE.fullmatch(entry.name) or _is_redirect(entry):
                    continue
                with contextlib.suppress(FileNotFoundError):
                    if stat.S_ISREG(entry.lstat().st_mode):
                        entry.unlink(missing_ok=True)
            self._prune_empty_dirs(version_dir)

    def remove_unreferenced_document(self, storage_path: str | Path) -> bool:
        """Remove a finalized managed document after the caller confirms no DB reference exists."""
        resolved = self._validate_managed_path(storage_path)
        removed = False
        try:
            info = resolved.lstat()
        except FileNotFoundError:
            info = None

        if info is not None:
            if not stat.S_ISREG(info.st_mode):
                raise ValueError(f"Managed storage path is not a regular file: {resolved}")
            resolved.unlink()
            removed = True

        self.cleanup_incomplete_write(resolved)
        return removed

    def _copy_to_temp(
        self,
        source: Path,
        temp_path: Path,
        *,
        compute_hash: bool,
    ) -> str | None:
        hasher = hashlib.sha256() if compute_hash else None
        with source.open("rb") as src, temp_path.open("xb") as dst:
            while chunk := src.read(self.block_size):
                if hasher is not None:
                    hasher.update(chunk)
                dst.write(chunk)
            dst.flush()
            os.fsync(dst.fileno())
        return hasher.hexdigest() if hasher is not None else None

    def _publish_without_overwrite(self, temp_path: Path, target_path: Path) -> None:
        try:
            os.link(temp_path, target_path)
        except FileExistsError:
            raise
        except OSError as exc:
            if os.name == "nt" and (
                getattr(exc, "winerror", None) in _WINDOWS_LINK_UNSUPPORTED
                or exc.errno in {errno.EPERM, errno.EOPNOTSUPP, errno.EXDEV}
            ):
                os.rename(temp_path, target_path)
                return
            raise

    def _reuse_or_reject_existing(self, target_path: Path, expected_hash: str) -> Path:
        if _is_redirect(target_path):
            raise ValueError(f"Managed path must not be a symlink or junction: {target_path}")
        if not stat.S_ISREG(target_path.lstat().st_mode):
            raise FileExistsError(
                f"Target raw storage path already exists and is not a regular file: {target_path}"
            )
        existing_hash = calculate_file_hash(target_path, block_size=self.block_size)
        if hmac.compare_digest(existing_hash, expected_hash):
            return target_path
        raise FileExistsError(
            f"Immutable raw document already exists at {target_path} with different content."
        )

    def _validate_managed_path(self, path: str | Path, *, allow_staging: bool = False) -> Path:
        """Validate canonical raw-root containment, layout, and absence of symlinks/junctions."""
        try:
            raw_str = os.fspath(path)
        except TypeError as exc:
            raise ValueError("Storage path must be a str or Path.") from exc
        if not isinstance(raw_str, str) or not raw_str.strip() or "\x00" in raw_str:
            raise ValueError("Storage path must be a non-empty path without NUL bytes.")

        win_path = PureWindowsPath(raw_str)
        posix_path = PurePosixPath(raw_str)
        if ".." in win_path.parts or ".." in posix_path.parts:
            raise ValueError(f"Path traversal is not allowed in managed storage path: {raw_str!r}")

        candidate = Path(raw_str)
        if candidate.is_absolute():
            if not candidate.is_relative_to(self.raw_path):
                raise ValueError(
                    f"Absolute path must reside under canonical raw root '{self.raw_path}': "
                    f"{raw_str!r}"
                )
            relative = candidate.relative_to(self.raw_path)
        else:
            if win_path.drive or win_path.root or posix_path.root:
                raise ValueError(
                    f"Relative storage path must not contain a drive or root: {raw_str!r}"
                )
            if os.sep != "\\" and "\\" in raw_str:
                raise ValueError(
                    f"Backslashes are not allowed in relative storage paths: {raw_str!r}"
                )
            relative = Path(*candidate.parts)

        parts = relative.parts
        if (
            len(parts) != 3
            or not _is_canonical_uuid(parts[0])
            or not _VERSION_DIR_RE.fullmatch(parts[1])
        ):
            raise ValueError(
                f"Path does not match managed layout '{{document_id}}/v{{n}}/{{file}}': {raw_str!r}"
            )
        if not (allow_staging and _TEMP_FILE_RE.fullmatch(parts[2])):
            _validate_file_name(parts[2])

        if self.raw_path.exists():
            if _is_redirect(self.raw_path):
                raise ValueError(f"raw_path must not be a symlink or junction: {self.raw_path}")
            if not self.raw_path.is_dir():
                raise ValueError(f"raw_path must be a directory: {self.raw_path}")

        current = self.raw_path
        for index, part in enumerate(parts):
            current = current / part
            if _is_redirect(current):
                raise ValueError(
                    f"Managed storage path must not use symlinks or junctions: {current}"
                )
            if index < 2 and current.exists() and not current.is_dir():
                raise ValueError(f"Expected directory in managed storage layout, got: {current}")

        resolved = (self.raw_path / relative).resolve()
        if resolved == self.raw_path or not resolved.is_relative_to(self.raw_path):
            raise ValueError(
                f"Path escapes managed raw storage root '{self.raw_path}': {raw_str!r}"
            )
        return resolved

    def _prune_empty_dirs(self, start_dir: Path) -> None:
        current = start_dir
        while current != self.raw_path and current.is_relative_to(self.raw_path):
            if _is_redirect(current):
                break
            try:
                current.rmdir()
            except OSError:
                break
            current = current.parent
