"""sample-data 的範例檔必須符合 README.md 的說明。"""

from pathlib import Path

import pytest

from app.modules.seat_import.parser import ParsedFile, ParsingProgress, parse_file

SAMPLES = Path(__file__).parents[3] / "sample-data"
ZONES = ("A", "B", "C", "D")


def parse(name: str) -> ParsedFile:
    file_format = "json" if name.endswith(".json") else "csv"
    return parse_file((SAMPLES / name).read_bytes(), file_format, ZONES, ParsingProgress())


@pytest.mark.parametrize(
    ("name", "count"), [("seats.csv", 200), ("seats.json", 200), ("seats-100000.csv", 100_000)]
)
def test_valid_samples(name, count):
    parsed = parse(name)
    assert (len(parsed.seats), parsed.errors) == (count, [])


def test_csv_and_json_can_be_imported_into_the_same_event():
    positions = [
        seat.position for name in ("seats.csv", "seats.json") for seat in parse(name).seats
    ]
    assert len(set(positions)) == 400


def test_sample_with_errors_covers_every_reason():
    parsed = parse("seats-with-errors.csv")
    assert [(error.row, error.reason) for error in parsed.errors] == [
        (4, "unknown_zone"),
        (5, "missing_field"),
        (6, "invalid_value"),
        (7, "invalid_value"),
        (8, "duplicate_in_file"),
        (9, "duplicate_in_file"),
    ]
    # 第 10 列在先匯入 seats.csv 後，會成為 existing_seat
    existing = {seat.position for seat in parse("seats.csv").seats}
    assert [seat.row for seat in parsed.seats if seat.position in existing] == [10]
