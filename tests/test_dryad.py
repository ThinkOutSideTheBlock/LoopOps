from __future__ import annotations

import csv
import zipfile
from pathlib import Path

import pytest

from loopops.data.dryad import (
    DryadAcquisitionError,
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
        extracted[0].relative_to(tmp_path / "out").as_posix()
        == "dataset/instance.csv"
    )
    assert extracted[0].read_text(
        encoding="utf-8"
    ).startswith("id,type")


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
        writer.writerow(
            {"node_id": 0, "type": -1, "demand": 0}
        )
        writer.writerow(
            {"node_id": 1, "type": 0, "demand": 5}
        )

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


class _FakeResponse:
    def __init__(
        self,
        body: bytes,
        content_type: str,
    ) -> None:
        self._body = body
        self.headers = {"Content-Type": content_type}

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self) -> bytes:
        return self._body


def test_acquire_dryad_dataset_writes_archive_and_manifest(
    tmp_path: Path,
) -> None:
    import io
    import json

    from loopops.data.dryad import acquire_dryad_dataset

    metadata_bytes = json.dumps(
        {
            "identifier": "10.5061/dryad.6hdr7srbv",
            "license": "metadata-example",
        }
    ).encode("utf-8")

    zip_buffer = io.BytesIO()

    with zipfile.ZipFile(zip_buffer, "w") as archive:
        archive.writestr(
            "TV_33_instances/example.csv",
            "node_id,type,demand\n0,-1,0\n",
        )

    archive_bytes = zip_buffer.getvalue()

    responses = [
        _FakeResponse(
            metadata_bytes,
            "application/json",
        ),
        _FakeResponse(
            archive_bytes,
            "application/zip",
        ),
    ]

    requested_urls: list[str] = []

    def fake_opener(
        request: object,
        timeout: int,
    ) -> _FakeResponse:
        requested_urls.append(
            request.full_url  # type: ignore[attr-defined]
        )
        assert timeout == 60
        return responses.pop(0)

    result = acquire_dryad_dataset(
        tmp_path / "raw",
        opener=fake_opener,
    )

    assert result.archive_path.name == "dryad_6hdr7srbv.zip"
    assert (
        result.extracted_path
        / "TV_33_instances"
        / "example.csv"
    ).is_file()

    manifest = json.loads(
        result.manifest_path.read_text(encoding="utf-8")
    )

    assert manifest["dataset_doi"] == "10.5061/dryad.6hdr7srbv"
    assert len(manifest["archive"]["sha256"]) == 64
    assert (
        manifest["extracted_files"][0]["path"]
        == "TV_33_instances/example.csv"
    )
    assert len(requested_urls) == 2


def test_acquire_dryad_dataset_refuses_to_overwrite_by_default(
    tmp_path: Path,
) -> None:
    from loopops.data.dryad import (
        DryadAcquisitionError,
        acquire_dryad_dataset,
    )

    output_dir = tmp_path / "raw"
    output_dir.mkdir()

    (output_dir / "dryad_6hdr7srbv.zip").write_bytes(
        b"existing"
    )

    def should_not_be_called(
        request: object,
        timeout: int,
    ) -> _FakeResponse:
        raise AssertionError(
            "network must not be called when existing output is detected"
        )

    with pytest.raises(
        DryadAcquisitionError,
        match="already exists",
    ):
        acquire_dryad_dataset(
            output_dir,
            opener=should_not_be_called,
        )
