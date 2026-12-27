from __future__ import annotations

import csv
import hashlib
import json
import zipfile
from pathlib import Path

import pytest

from loopops.data.dryad import (
    DryadAcquisitionError,
    extract_dryad_archives,
    inspect_csv_files,
    safe_extract_zip,
)


def test_safe_extract_zip_extracts_nested_files(tmp_path: Path) -> None:
    archive_path = tmp_path / "sample.zip"

    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr(
            "dataset/instance.csv",
            "id,type\n0,depot\n1,linehaul\n",
        )

    extracted = safe_extract_zip(
        archive_path,
        tmp_path / "out",
    )

    assert len(extracted) == 1
    assert (
        extracted[0].relative_to(tmp_path / "out").as_posix() == "dataset/instance.csv"
    )
    assert extracted[0].read_text(encoding="utf-8").startswith("id,type")


def test_safe_extract_zip_rejects_parent_traversal_before_writing(
    tmp_path: Path,
) -> None:
    archive_path = tmp_path / "malicious.zip"

    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("safe/file.txt", "safe")
        archive.writestr("../outside.txt", "unsafe")

    destination = tmp_path / "out"

    with pytest.raises(
        DryadAcquisitionError,
        match="path traversal",
    ):
        safe_extract_zip(archive_path, destination)

    assert not (tmp_path / "outside.txt").exists()
    assert not (destination / "safe" / "file.txt").exists()


def test_safe_extract_zip_rejects_absolute_paths(
    tmp_path: Path,
) -> None:
    archive_path = tmp_path / "absolute.zip"

    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("/tmp/outside.txt", "unsafe")

    with pytest.raises(
        DryadAcquisitionError,
        match="absolute/empty",
    ):
        safe_extract_zip(
            archive_path,
            tmp_path / "out",
        )


def test_inspect_csv_files_reports_headers_and_rows(
    tmp_path: Path,
) -> None:
    csv_path = tmp_path / "sample.csv"

    with csv_path.open(
        "w",
        newline="",
        encoding="utf-8",
    ) as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=["node_id", "type", "demand"],
        )
        writer.writeheader()
        writer.writerow({"node_id": 0, "type": -1, "demand": 0})
        writer.writerow({"node_id": 1, "type": 0, "demand": 5})

    result = inspect_csv_files(tmp_path)

    assert result == [
        {
            "path": "sample.csv",
            "rows": 2,
            "columns": ["node_id", "type", "demand"],
            "sample": [
                {"node_id": "0", "type": "-1", "demand": "0"},
                {"node_id": "1", "type": "0", "demand": "5"},
            ],
        }
    ]


def test_inspect_csv_files_rejects_negative_sample_count(
    tmp_path: Path,
) -> None:
    with pytest.raises(
        ValueError,
        match="non-negative",
    ):
        inspect_csv_files(
            tmp_path,
            sample_rows=-1,
        )


_ARCHIVE_NAMES = (
    "Section_3_1_BKS_dataset_and_results.zip",
    "Section_3_2_EVRPBTW_benchmark.zip",
    "Section_3_3_Real_case_dataset_and_results.zip",
)


def _build_verified_archive_set(input_dir: Path) -> None:
    input_dir.mkdir(parents=True, exist_ok=True)
    members = (
        "Section_3_1_BKS_dataset_and_results/TV_33_instances/sample.csv",
        "Section_3_2_EVRPBTW_benchmark/sample.csv",
        "Section_3_3_Real_case_dataset_and_results/sample.csv",
    )
    file_records = []

    for archive_name, member_name in zip(_ARCHIVE_NAMES, members, strict=True):
        archive_path = input_dir / archive_name
        payload = f"archive={archive_name}\n".encode()
        with zipfile.ZipFile(
            archive_path, "w", compression=zipfile.ZIP_DEFLATED
        ) as archive:
            archive.writestr(member_name, payload)
        file_records.append(
            {
                "path": archive_name,
                "bytes": archive_path.stat().st_size,
                "sha256": hashlib.sha256(archive_path.read_bytes()).hexdigest(),
                "sha256_verified": True,
            }
        )

    manifest = {
        "dataset_doi": "10.5061/dryad.6hdr7srbv",
        "version": {"version_status": "submitted"},
        "files": file_records,
    }
    (input_dir / "download_manifest.json").write_text(
        json.dumps(manifest),
        encoding="utf-8",
    )


def test_extract_dryad_archives_verifies_sources_and_writes_manifest(
    tmp_path: Path,
) -> None:
    input_dir = tmp_path / "raw"
    output_dir = tmp_path / "processed" / "dryad"
    _build_verified_archive_set(input_dir)

    result = extract_dryad_archives(input_dir, output_dir)

    assert result.output_path == output_dir.resolve()
    assert result.extracted_file_count == 3
    assert result.manifest_path.is_file()
    assert (
        output_dir
        / "vrpb"
        / "Section_3_1_BKS_dataset_and_results"
        / "TV_33_instances"
        / "sample.csv"
    ).is_file()
    assert (
        output_dir / "evrpbtw" / "Section_3_2_EVRPBTW_benchmark" / "sample.csv"
    ).is_file()
    assert (
        output_dir
        / "real_case"
        / "Section_3_3_Real_case_dataset_and_results"
        / "sample.csv"
    ).is_file()

    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    assert len(manifest["archives"]) == 3
    assert len(manifest["files"]) == 3
    assert manifest["dataset_doi"] == "10.5061/dryad.6hdr7srbv"


def test_extract_dryad_archives_rejects_modified_source_archive(
    tmp_path: Path,
) -> None:
    input_dir = tmp_path / "raw"
    output_dir = tmp_path / "processed"
    _build_verified_archive_set(input_dir)
    with (input_dir / _ARCHIVE_NAMES[0]).open("ab") as stream:
        stream.write(b"tampered")

    with pytest.raises(DryadAcquisitionError, match="failed manifest verification"):
        extract_dryad_archives(input_dir, output_dir)

    assert not output_dir.exists()


def test_extract_dryad_archives_refuses_existing_destination(
    tmp_path: Path,
) -> None:
    input_dir = tmp_path / "raw"
    output_dir = tmp_path / "processed"
    _build_verified_archive_set(input_dir)
    output_dir.mkdir()
    sentinel = output_dir / "keep.txt"
    sentinel.write_text("preserve", encoding="utf-8")

    with pytest.raises(DryadAcquisitionError, match="already exists"):
        extract_dryad_archives(input_dir, output_dir)

    assert sentinel.read_text(encoding="utf-8") == "preserve"


def test_extract_dryad_archives_rejects_unsafe_zip_without_publishing_output(
    tmp_path: Path,
) -> None:
    input_dir = tmp_path / "raw"
    output_dir = tmp_path / "processed"
    _build_verified_archive_set(input_dir)

    # Replace the first archive with a traversal payload and update its manifest
    # hash, so this test reaches ZIP path validation rather than hash validation.
    archive_path = input_dir / _ARCHIVE_NAMES[0]
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("../outside.txt", "unsafe")

    manifest_path = input_dir / "download_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    record = next(
        item for item in manifest["files"] if item["path"] == _ARCHIVE_NAMES[0]
    )
    record["bytes"] = archive_path.stat().st_size
    record["sha256"] = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(DryadAcquisitionError, match="path traversal"):
        extract_dryad_archives(input_dir, output_dir)

    assert not output_dir.exists()

def test_safe_extract_zip_rejects_duplicate_normalized_paths(tmp_path: Path) -> None:
    archive_path = tmp_path / "duplicate.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("folder/file.txt", "first")
        archive.writestr("folder/file.txt", "second")
    destination = tmp_path / "out"
    with pytest.raises(DryadAcquisitionError, match="Duplicate"):
        safe_extract_zip(archive_path, destination)
    assert not destination.exists()


def test_safe_extract_rejects_file_dir_prefix_collision(tmp_path: Path) -> None:
    archive_path = tmp_path / "prefix-collision.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("a", "file")
        archive.writestr("a/b.txt", "child")
    destination = tmp_path / "out"
    with pytest.raises(DryadAcquisitionError, match="parent directory|child path"):
        safe_extract_zip(archive_path, destination)
    assert not destination.exists()


def test_safe_extract_zip_enforces_uncompressed_size_limit(tmp_path: Path) -> None:
    archive_path = tmp_path / "too-large.zip"
    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_STORED) as archive:
        archive.writestr("large.txt", "0123456789")
    destination = tmp_path / "out"
    with pytest.raises(DryadAcquisitionError, match="size limit"):
        safe_extract_zip(archive_path, destination, max_member_bytes=4)
    assert not destination.exists()


def test_safe_extract_zip_rejects_symlink_destination(tmp_path: Path) -> None:
    archive_path = tmp_path / "safe.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("safe.txt", "safe")
    outside = tmp_path / "outside"
    outside.mkdir()
    destination = tmp_path / "out-link"
    destination.symlink_to(outside, target_is_directory=True)
    with pytest.raises(DryadAcquisitionError, match="must not be a symlink"):
        safe_extract_zip(archive_path, destination)
    assert list(outside.iterdir()) == []
