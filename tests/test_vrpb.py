from __future__ import annotations

from pathlib import Path

import pytest

from loopops.routing.vrpb import NodeType, VRPBDataError, parse_vrpb_csv


def _write_instance(path: Path) -> Path:
    path.write_text(
        "node_id,type,x,y,demand,Q,k,L,B\n"
        "1,-1,0,0,0,8,2,2,1\n"
        "2,0,1,0,4,,,,\n"
        "3,0,2,0,3,,,,\n"
        "4,1,3,0,5,,,,\n",
        encoding="utf-8",
    )
    return path


def test_parse_vrpb_csv_preserves_source_ids_and_depot_metadata(
    tmp_path: Path,
) -> None:
    instance = parse_vrpb_csv(_write_instance(tmp_path / "sample.csv"))

    assert instance.name == "sample"
    assert instance.depot.id == 1
    assert instance.depot.type is NodeType.DEPOT
    assert instance.capacity == 8
    assert instance.vehicle_limit == 2
    assert instance.linehaul_count == 2
    assert instance.backhaul_count == 1
    assert [node.id for node in instance.customers] == [2, 3, 4]


def test_parser_rejects_duplicate_node_ids(tmp_path: Path) -> None:
    path = _write_instance(tmp_path / "duplicate.csv")
    source = path.read_text(encoding="utf-8")
    source = source.replace("3,0,2,0,3,,,,", "2,0,2,0,3,,,,")
    path.write_text(source, encoding="utf-8")

    with pytest.raises(VRPBDataError, match="duplicate node ID"):
        parse_vrpb_csv(path)


def test_parser_rejects_non_depot_metadata(tmp_path: Path) -> None:
    path = _write_instance(tmp_path / "metadata.csv")
    source = path.read_text(encoding="utf-8")
    source = source.replace("2,0,1,0,4,,,,", "2,0,1,0,4,8,,,")
    path.write_text(source, encoding="utf-8")

    with pytest.raises(VRPBDataError, match="metadata fields must be blank"):
        parse_vrpb_csv(path)


def test_parser_rejects_duplicate_headers_after_whitespace_normalization(
    tmp_path: Path,
) -> None:
    path = _write_instance(tmp_path / "duplicate_header.csv")
    source = path.read_text(encoding="utf-8")
    source = source.replace(
        "node_id,type,x,y,demand,Q,k,L,B",
        "node_id,type, type,x,y,demand,Q,k,L,B",
        1,
    )
    path.write_text(source, encoding="utf-8")

    with pytest.raises(
        VRPBDataError,
        match="duplicate CSV column names after whitespace normalization",
    ):
        parse_vrpb_csv(path)


def test_parser_rejects_extra_csv_fields(tmp_path: Path) -> None:
    path = _write_instance(tmp_path / "extra_field.csv")
    source = path.read_text(encoding="utf-8")
    source = source.replace(
        "2,0,1,0,4,,,,",
        "2,0,1,0,4,,,,,EXTRA",
        1,
    )
    path.write_text(source, encoding="utf-8")

    with pytest.raises(VRPBDataError, match="unexpected extra CSV fields"):
        parse_vrpb_csv(path)


def test_parser_rejects_missing_csv_fields(tmp_path: Path) -> None:
    path = _write_instance(tmp_path / "missing_field.csv")
    source = path.read_text(encoding="utf-8")
    source = source.replace(
        "4,1,3,0,5,,,,",
        "4,1,3,0,5",
        1,
    )
    path.write_text(source, encoding="utf-8")

    with pytest.raises(VRPBDataError, match="missing CSV fields"):
        parse_vrpb_csv(path)
