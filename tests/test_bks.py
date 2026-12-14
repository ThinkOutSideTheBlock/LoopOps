from __future__ import annotations

from pathlib import Path

import pytest

from loopops.routing.bks import (
    load_bks_workbook,
    map_bks_routes_to_source_ids,
)
from loopops.routing.vrpb import parse_vrpb_csv

openpyxl = pytest.importorskip("openpyxl")


def test_bks_reader_skips_average_and_preserves_malformed_route(
    tmp_path: Path,
) -> None:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "TV_in_paper(hpcc)"
    sheet.append(["Instance", "BKS", "Best", "DEV(%)", "t(s)", "BEST_Results"])
    sheet.append(["sample", 6, 6, 0, 1.5, "[[0, 1, 2, 0]]"])
    sheet.append(["broken", 371, 371, 0, 6.0, "[[0, 1"])
    sheet.append(["Average", 10, 10, None, 2.0, None])
    path = tmp_path / "bks.xlsx"
    workbook.save(path)
    workbook.close()

    records = load_bks_workbook(path)

    assert set(records) == {"sample", "broken"}
    assert records["sample"].best_routes == ((0, 1, 2, 0),)
    assert records["broken"].best_routes is None
    assert records["broken"].route_parse_error is not None


def test_bks_routes_map_to_source_csv_ids(tmp_path: Path) -> None:
    csv_path = tmp_path / "sample.csv"
    csv_path.write_text(
        "node_id,type,x,y,demand,Q,k,L,B\n"
        "1,-1,0,0,0,8,2,2,1\n"
        "2,0,1,0,4,,,,\n"
        "3,0,2,0,3,,,,\n"
        "4,1,3,0,5,,,,\n",
        encoding="utf-8",
    )
    instance = parse_vrpb_csv(csv_path)

    mapped = map_bks_routes_to_source_ids(
        instance,
        ((0, 1, 2, 3, 0),),
    )

    assert mapped == ((1, 2, 3, 4, 1),)
