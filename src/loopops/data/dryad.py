"""Reproducible acquisition of the public LoopOps routing source dataset.

The downloader deliberately records source metadata and hashes rather than
committing raw third-party data to the repository. It also avoids trusting ZIP
member paths during extraction.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import stat
import tempfile
import zipfile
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
    """Validate a ZIP member path before writing it beneath the extraction root."""
    if "\\" in member_name:
        raise DryadAcquisitionError(f"Unsafe ZIP path (backslash): {member_name!r}")

    member_path = PurePosixPath(member_name)
    if member_path.is_absolute() or not member_path.parts:
        raise DryadAcquisitionError(f"Unsafe absolute/empty ZIP path: {member_name!r}")
    if any(part in {"..", ""} for part in member_path.parts):
        raise DryadAcquisitionError(f"Unsafe ZIP path traversal: {member_name!r}")
    if member_path.parts and ":" in member_path.parts[0]:
        raise DryadAcquisitionError(f"Unsafe drive-qualified ZIP path: {member_name!r}")

    return member_path


def safe_extract_zip(archive_path: Path, destination: Path) -> list[Path]:
    """Extract a ZIP after validating all members; return extracted file paths."""
    destination.mkdir(parents=True, exist_ok=True)
    extracted_files: list[Path] = []

    try:
        with zipfile.ZipFile(archive_path) as archive:
            members = archive.infolist()
            validated: list[tuple[zipfile.ZipInfo, PurePosixPath]] = []

            for info in members:
                relative_path = _safe_member_path(info.filename)
                mode = info.external_attr >> 16

                if stat.S_ISLNK(mode):
                    raise DryadAcquisitionError(
                        "Symbolic links are not allowed in source ZIPs: "
                        f"{info.filename!r}"
                    )

                validated.append((info, relative_path))

            # Validate every member before writing any file, avoiding partial
            # extraction if a later archive entry contains an unsafe path.
            for info, relative_path in validated:
                target = destination.joinpath(*relative_path.parts)

                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue

                target.parent.mkdir(parents=True, exist_ok=True)
                with (
                    archive.open(info, "r") as source,
                    target.open("wb") as sink,
                ):
                    shutil.copyfileobj(source, sink)

                extracted_files.append(target)

    except zipfile.BadZipFile as exc:
        raise DryadAcquisitionError(
            f"Downloaded file is not a valid ZIP: {archive_path}"
        ) from exc

    return sorted(extracted_files)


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
