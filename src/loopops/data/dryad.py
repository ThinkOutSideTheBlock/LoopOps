"""Reproducible acquisition of the public LoopOps routing source dataset.

The downloader deliberately records source metadata and hashes rather than
committing raw third-party data to the repository. It also avoids trusting ZIP
member paths during extraction.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import stat
import tempfile
import unicodedata
import zipfile
import zlib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

DATASET_DOI = "10.5061/dryad.6hdr7srbv"
DATASET_TITLE = (
    "Routing short-haul trucks under the uncertainties of travel time and service time"
)
DATASET_CITATION = (
    "Peng, Dongbo; Boriboonsomsin, Kanok; Barth, Matthew (2025). "
    "Routing short-haul trucks under the uncertainties of travel time and "
    "service time [Dataset]. Dryad. https://doi.org/10.5061/dryad.6hdr7srbv"
)


class DryadAcquisitionError(RuntimeError):
    """Raised when Dryad archives cannot be safely extracted or verified."""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_member_path(member_name: str) -> PurePosixPath:
    """Validate and normalize a ZIP member path before extraction."""
    if not isinstance(member_name, str) or not member_name or "\x00" in member_name:
        raise DryadAcquisitionError("Unsafe empty or NUL-containing ZIP member path")
    if "\\" in member_name:
        raise DryadAcquisitionError(f"Unsafe ZIP path (backslash): {member_name!r}")

    member_path = PurePosixPath(member_name)
    if member_path.is_absolute() or not member_path.parts:
        raise DryadAcquisitionError(f"Unsafe absolute/empty ZIP path: {member_name!r}")
    raw_parts = member_name.split("/")
    if any(part in {"", "."} for part in raw_parts[:-1]) or raw_parts[-1] == ".":
        raise DryadAcquisitionError(f"Unsafe ZIP path component: {member_name!r}")
    if any(part in {"..", ""} for part in member_path.parts):
        raise DryadAcquisitionError(f"Unsafe ZIP path traversal: {member_name!r}")
    if len(member_name.encode("utf-8")) > 4096 or len(member_path.parts) > 64:
        raise DryadAcquisitionError(
            f"ZIP member path is too long or deeply nested: {member_name!r}"
        )
    if any(":" in part for part in member_path.parts):
        raise DryadAcquisitionError(
            f"Unsafe drive-qualified/alternate-stream ZIP path: {member_name!r}"
        )
    reserved_windows_names = {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{number}" for number in range(1, 10)),
        *(f"LPT{number}" for number in range(1, 10)),
    }
    for component in member_path.parts:
        if component.endswith((".", " ")):
            raise DryadAcquisitionError(
                f"Unsafe trailing-dot/space ZIP component: {member_name!r}"
            )
        if component.split(".", 1)[0].upper() in reserved_windows_names:
            raise DryadAcquisitionError(
                f"Reserved device name in ZIP path: {member_name!r}"
            )
    return member_path


def safe_extract_zip(
    archive_path: Path,
    destination: Path,
    *,
    max_members: int = 100_000,
    max_total_uncompressed_bytes: int = 2 * 1024**3,
    max_member_bytes: int = 1024**3,
    max_compression_ratio: float = 1_000.0,
) -> list[Path]:
    """Safely and atomically extract a bounded ZIP archive.

    Existing non-empty destinations are never overwritten. The extraction is
    staged in a fresh sibling directory, so malformed data or CRC failures do
    not publish a partial tree.
    """
    for name, value in (
        ("max_members", max_members),
        ("max_total_uncompressed_bytes", max_total_uncompressed_bytes),
        ("max_member_bytes", max_member_bytes),
    ):
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{name} must be a positive integer")
    if (
        isinstance(max_compression_ratio, bool)
        or not isinstance(max_compression_ratio, (int, float))
        or not math.isfinite(max_compression_ratio)
        or max_compression_ratio < 1
    ):
        raise ValueError("max_compression_ratio must be finite and at least one")

    archive_file = Path(archive_path).expanduser()
    requested_destination = Path(destination).expanduser()
    if archive_file.is_symlink() or not archive_file.is_file():
        raise DryadAcquisitionError(f"Source ZIP is missing or unsafe: {archive_file}")
    if requested_destination.is_symlink():
        raise DryadAcquisitionError(
            f"Extraction destination must not be a symlink: {requested_destination}"
        )

    requested_destination.parent.mkdir(parents=True, exist_ok=True)
    parent = requested_destination.parent.resolve()
    final_destination = parent / requested_destination.name
    if final_destination.exists():
        if (
            final_destination.is_symlink()
            or not final_destination.is_dir()
            or any(final_destination.iterdir())
        ):
            raise DryadAcquisitionError(
                f"Extraction destination already exists and is not empty: "
                f"{final_destination}"
            )

    staging = Path(
        tempfile.mkdtemp(prefix=".loopops-zip-stage-", dir=parent)
    )
    extracted_relative: list[PurePosixPath] = []
    try:
        try:
            with zipfile.ZipFile(archive_file) as archive:
                members = archive.infolist()
                if len(members) > max_members:
                    raise DryadAcquisitionError(
                        f"ZIP contains {len(members)} members; limit is {max_members}"
                    )

                validated: list[tuple[zipfile.ZipInfo, PurePosixPath, bool]] = []
                normalized_names: dict[str, bool] = {}
                declared_total = 0

                for info in members:
                    relative_path = _safe_member_path(info.filename)
                    is_directory = info.is_dir()
                    mode = info.external_attr >> 16
                    file_type = stat.S_IFMT(mode)
                    if stat.S_ISLNK(mode):
                        raise DryadAcquisitionError(
                            "Symbolic links are not allowed in source ZIPs: "
                            f"{info.filename!r}"
                        )
                    if file_type not in (0, stat.S_IFREG, stat.S_IFDIR):
                        raise DryadAcquisitionError(
                            f"Special ZIP entries are not allowed: {info.filename!r}"
                        )
                    if is_directory and info.file_size != 0:
                        raise DryadAcquisitionError(
                            f"ZIP directory entry contains data: {info.filename!r}"
                        )
                    if not is_directory:
                        if info.file_size < 0 or info.file_size > max_member_bytes:
                            raise DryadAcquisitionError(
                                f"ZIP member exceeds uncompressed size limit: "
                                f"{info.filename!r}"
                            )
                        declared_total += info.file_size
                        if declared_total > max_total_uncompressed_bytes:
                            raise DryadAcquisitionError(
                                "ZIP exceeds total uncompressed size limit"
                            )
                        ratio = (
                            float("inf")
                            if info.compress_size == 0 and info.file_size > 0
                            else info.file_size / max(1, info.compress_size)
                        )
                        if ratio > max_compression_ratio:
                            raise DryadAcquisitionError(
                                f"ZIP member compression ratio exceeds limit: "
                                f"{info.filename!r}"
                            )

                    normalized = unicodedata.normalize(
                        "NFC", relative_path.as_posix().rstrip("/")
                    ).casefold()
                    if normalized in normalized_names:
                        raise DryadAcquisitionError(
                            f"Duplicate or case-colliding ZIP path: {info.filename!r}"
                        )
                    normalized_names[normalized] = is_directory
                    validated.append((info, relative_path, is_directory))

                # Reject file/directory prefix conflicts in O(total path components),
                # before writing anything. This avoids quadratic work for large ZIPs.
                normalized_prefixes: set[str] = set()
                for normalized in normalized_names:
                    parts = normalized.split("/")
                    normalized_prefixes.update(
                        "/".join(parts[:index])
                        for index in range(1, len(parts))
                    )
                for prefix in normalized_prefixes:
                    if prefix in normalized_names and not normalized_names[prefix]:
                        raise DryadAcquisitionError(
                            "ZIP file path is also used as a parent directory: "
                            f"{prefix!r}"
                        )

                actual_total = 0
                for info, relative_path, is_directory in validated:
                    target = staging.joinpath(*relative_path.parts)
                    if is_directory:
                        target.mkdir(parents=True, exist_ok=True)
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    written = 0
                    with archive.open(info, "r") as source, target.open("xb") as sink:
                        while True:
                            chunk = source.read(1024 * 1024)
                            if not chunk:
                                break
                            written += len(chunk)
                            actual_total += len(chunk)
                            if written > max_member_bytes:
                                raise DryadAcquisitionError(
                                    f"ZIP member exceeded size limit while extracting: "
                                    f"{info.filename!r}"
                                )
                            if actual_total > max_total_uncompressed_bytes:
                                raise DryadAcquisitionError(
                                    "ZIP exceeded total size limit while extracting"
                                )
                            sink.write(chunk)
                    if written != info.file_size:
                        raise DryadAcquisitionError(
                            f"ZIP member size mismatch: {info.filename!r}"
                        )
                    extracted_relative.append(relative_path)
        except DryadAcquisitionError:
            raise
        except (zipfile.BadZipFile, RuntimeError, EOFError, OSError, zlib.error) as exc:
            raise DryadAcquisitionError(
                f"Could not safely extract ZIP {archive_file}: {exc}"
            ) from exc

        # Replace an existing empty directory only after every member passed CRC.
        if final_destination.exists():
            final_destination.rmdir()
        if final_destination.exists() or final_destination.is_symlink():
            raise DryadAcquisitionError(
                "Extraction destination appeared during extraction: "
                f"{final_destination}"
            )
        os.replace(staging, final_destination)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    return sorted(
        final_destination.joinpath(*path.parts) for path in extracted_relative
    )


@dataclass(frozen=True, slots=True)
class ExtractionResult:
    """Result of a verified, atomic extraction of the three Dryad archives."""

    output_path: Path
    manifest_path: Path
    extracted_file_count: int


_DRYAD_ARCHIVE_LAYOUT = {
    "Section_3_1_BKS_dataset_and_results.zip": "vrpb",
    "Section_3_2_EVRPBTW_benchmark.zip": "evrpbtw",
    "Section_3_3_Real_case_dataset_and_results.zip": "real_case",
}


def extract_dryad_archives(
    input_dir: Path,
    output_dir: Path,
) -> ExtractionResult:
    """Verify source ZIPs against the acquisition manifest, then extract atomically.

    The input directory must contain download_manifest.json and all three
    source archives. The destination must not already exist. Extraction is
    staged in a temporary sibling directory and published with one rename, so
    a failed archive cannot leave a partial processed dataset.
    """
    input_root = Path(input_dir).expanduser().resolve()
    output_root = Path(output_dir).expanduser().resolve()

    if not input_root.is_dir():
        raise DryadAcquisitionError(f"Dryad input directory not found: {input_root}")
    if output_root == input_root or output_root.is_relative_to(input_root):
        raise DryadAcquisitionError(
            "Extraction output must be outside the raw acquisition directory."
        )
    if output_root.exists() or output_root.is_symlink():
        raise DryadAcquisitionError(
            f"Extraction output already exists: {output_root}. "
            "Choose a new output directory; existing data is never overwritten."
        )

    source_manifest_path = input_root / "download_manifest.json"
    if not source_manifest_path.is_file():
        raise DryadAcquisitionError(
            f"Download manifest not found: {source_manifest_path}"
        )

    try:
        source_manifest_bytes = source_manifest_path.read_bytes()
        source_manifest = json.loads(source_manifest_bytes)
    except (OSError, json.JSONDecodeError) as exc:
        raise DryadAcquisitionError(
            f"Could not read the Dryad download manifest: {exc}"
        ) from exc

    if not isinstance(source_manifest, dict):
        raise DryadAcquisitionError("Download manifest must be a JSON object.")
    if source_manifest.get("dataset_doi") != DATASET_DOI:
        raise DryadAcquisitionError(
            "Download manifest DOI does not match the configured dataset."
        )
    version_info = source_manifest.get("version")
    if (
        not isinstance(version_info, dict)
        or version_info.get("version_status") != "submitted"
    ):
        raise DryadAcquisitionError(
            "Download manifest does not describe a submitted dataset version."
        )
    file_records = source_manifest.get("files")
    if not isinstance(file_records, list):
        raise DryadAcquisitionError("Download manifest has no valid files list.")

    verified_sources: list[tuple[str, str, int]] = []
    for archive_name in _DRYAD_ARCHIVE_LAYOUT:
        matches = [
            item
            for item in file_records
            if isinstance(item, dict) and item.get("path") == archive_name
        ]
        if len(matches) != 1:
            raise DryadAcquisitionError(
                f"Manifest must contain exactly one record for {archive_name}."
            )

        record = matches[0]
        expected_size = record.get("bytes")
        expected_hash = record.get("sha256")
        if (
            record.get("sha256_verified") is not True
            or type(expected_size) is not int
            or expected_size < 0
            or not isinstance(expected_hash, str)
            or len(expected_hash) != 64
            or any(ch not in "0123456789abcdefABCDEF" for ch in expected_hash)
        ):
            raise DryadAcquisitionError(
                f"Manifest does not contain a verified size/SHA-256 for {archive_name}."
            )

        archive_path = input_root / archive_name
        if not archive_path.is_file() or archive_path.is_symlink():
            raise DryadAcquisitionError(
                f"Source archive missing or unsafe: {archive_path}"
            )
        actual_size = archive_path.stat().st_size
        actual_hash = _sha256_file(archive_path)
        if actual_size != expected_size or actual_hash.lower() != expected_hash.lower():
            raise DryadAcquisitionError(
                f"Source archive failed manifest verification: {archive_name}"
            )
        verified_sources.append((archive_name, expected_hash.lower(), expected_size))

    output_root.parent.mkdir(parents=True, exist_ok=True)
    extracted_records: list[dict[str, object]] = []
    archive_records: list[dict[str, object]] = []

    try:
        with tempfile.TemporaryDirectory(
            prefix=".loopops-dryad-extract-",
            dir=output_root.parent,
        ) as temporary_dir:
            staging_root = Path(temporary_dir) / "result"
            staging_root.mkdir()

            for archive_name, archive_hash, archive_size in verified_sources:
                family = _DRYAD_ARCHIVE_LAYOUT[archive_name]
                extracted = safe_extract_zip(
                    input_root / archive_name,
                    staging_root / family,
                )
                archive_records.append(
                    {
                        "name": archive_name,
                        "family": family,
                        "bytes": archive_size,
                        "sha256": archive_hash,
                        "extracted_file_count": len(extracted),
                    }
                )
                extracted_records.extend(
                    {
                        "path": (
                            f"{family}/"
                            f"{path.relative_to(staging_root / family).as_posix()}"
                        ),
                        "bytes": path.stat().st_size,
                        "sha256": _sha256_file(path),
                    }
                    for path in extracted
                )

            extraction_manifest = {
                "manifest_schema_version": "1.0",
                "dataset_doi": DATASET_DOI,
                "source_manifest": "download_manifest.json",
                "source_manifest_sha256": hashlib.sha256(
                    source_manifest_bytes
                ).hexdigest(),
                "extracted_at_utc": datetime.now(UTC).isoformat(),
                "archives": archive_records,
                "files": extracted_records,
            }
            manifest_path = staging_root / "extraction_manifest.json"
            manifest_path.write_text(
                json.dumps(extraction_manifest, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

            # Same-filesystem directory rename publishes the completed tree.
            staging_root.rename(output_root)
    except DryadAcquisitionError:
        raise
    except (OSError, zipfile.BadZipFile) as exc:
        raise DryadAcquisitionError(f"Dryad extraction failed: {exc}") from exc

    return ExtractionResult(
        output_path=output_root,
        manifest_path=output_root / "extraction_manifest.json",
        extracted_file_count=len(extracted_records),
    )


def inspect_csv_files(
    root: Path,
    sample_rows: int = 2,
) -> list[dict[str, object]]:
    """Return CSV structure using the standard library, without editing source data."""
    import csv

    if sample_rows < 0:
        raise ValueError("sample_rows must be non-negative")

    if not root.exists() or not root.is_dir():
        raise FileNotFoundError(f"CSV root directory does not exist: {root}")

    reports: list[dict[str, object]] = []

    for csv_path in sorted(root.rglob("*.csv")):
        with csv_path.open(
            "r",
            encoding="utf-8-sig",
            newline="",
        ) as stream:
            reader = csv.DictReader(stream)
            headers = list(reader.fieldnames or [])
            sample: list[dict[str, str | None]] = []
            row_count = 0

            for row in reader:
                row_count += 1
                if len(sample) < sample_rows:
                    sample.append(dict(row))

            reports.append(
                {
                    "path": csv_path.relative_to(root).as_posix(),
                    "rows": row_count,
                    "columns": headers,
                    "sample": sample,
                }
            )

    return reports
