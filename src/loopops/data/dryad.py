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
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

DATASET_DOI = "10.5061/dryad.6hdr7srbv"
DATASET_TITLE = (
    "Routing short-haul trucks under the uncertainties of "
    "travel time and service time"
)
DATASET_CITATION = (
    "Peng, Dongbo; Boriboonsomsin, Kanok; Barth, Matthew (2025). "
    "Routing short-haul trucks under the uncertainties of travel time and "
    "service time [Dataset]. Dryad. https://doi.org/10.5061/dryad.6hdr7srbv"
)
DRYAD_API_BASE = "https://datadryad.org/api/v2"
USER_AGENT = (
    "LoopOps-Research-Prototype/0.1 "
    "(+https://doi.org/10.5061/dryad.6hdr7srbv)"
)

UrlOpener = Callable[..., Any]


class DryadAcquisitionError(RuntimeError):
    """Raised when Dryad data cannot be acquired or validated."""


@dataclass(frozen=True, slots=True)
class AcquisitionResult:
    archive_path: Path
    extracted_path: Path
    manifest_path: Path


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_url(
    url: str,
    accept: str,
    opener: UrlOpener,
) -> tuple[bytes, str]:
    request = urllib.request.Request(
        url,
        headers={"Accept": accept, "User-Agent": USER_AGENT},
        method="GET",
    )
    try:
        response = opener(request, timeout=60)
        with response:
            content_type = response.headers.get("Content-Type", "")
            body = response.read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise DryadAcquisitionError(
            f"Request failed for {url}: {exc}"
        ) from exc

    return body, content_type


def _safe_member_path(member_name: str) -> PurePosixPath:
    """Validate a ZIP member path before writing it beneath the extraction root."""
    if "\\" in member_name:
        raise DryadAcquisitionError(
            f"Unsafe ZIP path (backslash): {member_name!r}"
        )

    member_path = PurePosixPath(member_name)
    if member_path.is_absolute() or not member_path.parts:
        raise DryadAcquisitionError(
            f"Unsafe absolute/empty ZIP path: {member_name!r}"
        )
    if any(part in {"..", ""} for part in member_path.parts):
        raise DryadAcquisitionError(
            f"Unsafe ZIP path traversal: {member_name!r}"
        )
    if member_path.parts and ":" in member_path.parts[0]:
        raise DryadAcquisitionError(
            f"Unsafe drive-qualified ZIP path: {member_name!r}"
        )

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


def _file_records(root: Path, files: list[Path]) -> list[dict[str, object]]:
    records: list[dict[str, object]] = []

    for path in sorted(files):
        records.append(
            {
                "path": path.relative_to(root).as_posix(),
                "bytes": path.stat().st_size,
                "sha256": _sha256_file(path),
            }
        )

    return records


def acquire_dryad_dataset(
    output_dir: Path,
    *,
    overwrite: bool = False,
    opener: UrlOpener = urllib.request.urlopen,
) -> AcquisitionResult:
    """Download, validate, safely extract, and manifest the latest Dryad version."""
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    doi_encoded = urllib.parse.quote(f"doi:{DATASET_DOI}", safe="")
    metadata_url = f"{DRYAD_API_BASE}/datasets/{doi_encoded}"
    download_url = f"{DRYAD_API_BASE}/datasets/{doi_encoded}/download"

    archive_path = output_dir / "dryad_6hdr7srbv.zip"
    extracted_path = output_dir / "dryad_6hdr7srbv"
    metadata_path = output_dir / "dryad_6hdr7srbv_metadata.json"
    manifest_path = output_dir / "dryad_6hdr7srbv_manifest.json"

    existing = [
        path
        for path in (
            archive_path,
            extracted_path,
            metadata_path,
            manifest_path,
        )
        if path.exists()
    ]

    if existing and not overwrite:
        found = ", ".join(str(path) for path in existing)
        raise DryadAcquisitionError(
            f"Acquisition output already exists ({found}); "
            "pass overwrite=True to replace it."
        )

    if overwrite:
        for path in existing:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()

    metadata_bytes, metadata_content_type = _read_url(
        metadata_url,
        "application/json",
        opener,
    )

    try:
        metadata = json.loads(metadata_bytes)
    except json.JSONDecodeError as exc:
        raise DryadAcquisitionError(
            "Dryad metadata endpoint did not return JSON "
            f"(Content-Type: {metadata_content_type})"
        ) from exc

    archive_bytes, download_content_type = _read_url(
        download_url,
        "application/zip, application/octet-stream",
        opener,
    )

    # The API may redirect to a stored archive. Do not accept an HTML or JSON
    # error page saved with a .zip suffix.
    with tempfile.NamedTemporaryFile(
        mode="wb",
        prefix="loopops-dryad-",
        suffix=".zip.tmp",
        dir=output_dir,
        delete=False,
    ) as temporary:
        temporary_path = Path(temporary.name)
        temporary.write(archive_bytes)

    try:
        if not zipfile.is_zipfile(temporary_path):
            preview = archive_bytes[:240].decode(
                "utf-8",
                errors="replace",
            )
            raise DryadAcquisitionError(
                "Dryad download endpoint did not return a ZIP archive "
                f"(Content-Type: {download_content_type}; "
                f"response preview: {preview!r})"
            )

        temporary_path.replace(archive_path)

    finally:
        temporary_path.unlink(missing_ok=True)

    try:
        extracted_files = safe_extract_zip(
            archive_path,
            extracted_path,
        )
    except Exception:
        archive_path.unlink(missing_ok=True)
        shutil.rmtree(extracted_path, ignore_errors=True)
        raise

    metadata_path.write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    manifest: dict[str, object] = {
        "manifest_schema_version": "1.0",
        "dataset_doi": DATASET_DOI,
        "dataset_title": DATASET_TITLE,
        "citation": DATASET_CITATION,
        "source_landing_page": (
            f"https://datadryad.org/dataset/doi:{DATASET_DOI}"
        ),
        "source_metadata_api": metadata_url,
        "source_download_api": download_url,
        "retrieved_at_utc": datetime.now(UTC).isoformat(),
        "archive": {
            "path": archive_path.name,
            "bytes": archive_path.stat().st_size,
            "sha256": _sha256_file(archive_path),
            "content_type": download_content_type,
        },
        "metadata": {
            "path": metadata_path.name,
            "bytes": metadata_path.stat().st_size,
            "sha256": _sha256_file(metadata_path),
            "content_type": metadata_content_type,
        },
        "extracted_directory": extracted_path.name,
        "extracted_files": _file_records(
            extracted_path,
            extracted_files,
        ),
        "license_review": {
            "status": "review_required",
            "note": (
                "Keep attribution and do not redistribute raw files "
                "until the item-level "
                "license/rights metadata has been reconciled with the "
                "source records."
            ),
        },
    }

    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    return AcquisitionResult(
        archive_path=archive_path,
        extracted_path=extracted_path,
        manifest_path=manifest_path,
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
        raise FileNotFoundError(
            f"CSV root directory does not exist: {root}"
        )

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
