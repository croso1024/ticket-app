"""匯入檔案的解析與不需資料庫的檢查。"""

import json

import pytest

from app.modules.seat_import.parser import (
    MAX_RECORD_LENGTH,
    MAX_ROWS,
    InvalidFileError,
    ParsingProgress,
    ParsingStoppedError,
    SeatRow,
    TooManyRowsError,
    parse_file,
)
from tests.support.imports import HEADER, csv_file, json_file

ZONES = ("A", "搖滾區")


def parse(content: bytes | str, file_format="csv", progress=None):
    content = content.encode() if isinstance(content, str) else content
    return parse_file(content, file_format, ZONES, progress or ParsingProgress())


def errors(content, file_format="csv") -> list[tuple[int, str]]:
    return [(error.row, error.reason) for error in parse(content, file_format).errors]


def test_csv():
    parsed = parse(csv_file("A,R1,1", " 搖滾區 , 二排 ,007"))
    assert parsed.total_rows == 2
    assert parsed.errors == []
    assert parsed.seats == [SeatRow(2, "A", "R1", 1), SeatRow(3, "搖滾區", "二排", 7)]


def test_json():
    parsed = parse(json_file(("A", "R1", 1), ("搖滾區", "二排", 7)), "json")
    assert parsed.total_rows == 2
    assert parsed.errors == []
    assert parsed.seats == [SeatRow(1, "A", "R1", 1), SeatRow(2, "搖滾區", "二排", 7)]


@pytest.mark.parametrize("line_break", ["\n", "\r\n", "\r"])
def test_csv_from_other_programs(line_break):
    """Excel 會加上 BOM。欄位順序不限，多餘的欄位忽略。"""
    lines = ["seat_number,note,row_label,zone_code", '3,"a, b",R1,A', "4,,R1,A"]
    parsed = parse(b"\xef\xbb\xbf" + line_break.join(lines).encode())
    assert parsed.seats == [SeatRow(2, "A", "R1", 3), SeatRow(3, "A", "R1", 4)]


def test_csv_row_numbers_are_line_numbers():
    """空白行不計入列數，但仍占一行；引號內的換行也占一行（I12）。"""
    content = HEADER + 'A,R1,1\n\n   \n"A\n",R1,2\nA,R1,x\n'
    parsed = parse(content)
    assert parsed.total_rows == 3
    assert parsed.seats == [SeatRow(2, "A", "R1", 1), SeatRow(5, "A", "R1", 2)]
    assert [error.row for error in parsed.errors] == [7]


@pytest.mark.parametrize(
    ("row", "reason"),
    [
        (",R1,1", "missing_field"),
        ("A, ,1", "missing_field"),
        ("A,R1", "missing_field"),
        (",,", "missing_field"),
        ("A,R1,1,extra", "invalid_value"),
        ("A,R1,0", "invalid_value"),
        ("A,R1,-1", "invalid_value"),
        ("A,R1,1.0", "invalid_value"),
        ("A,R1,１", "invalid_value"),
        ("A,R1,2147483648", "invalid_value"),
        ("A,R1," + "9" * 5000, "invalid_value"),
        ("A," + "r" * 21 + ",1", "invalid_value"),
        ("A,R\x001,1", "invalid_value"),
        ("Z,R1,1", "unknown_zone"),
        ("a,R1,1", "unknown_zone"),
        # 只記錄第一種
        ("Z,,x", "missing_field"),
        ("Z,R1,x", "invalid_value"),
    ],
)
def test_invalid_csv_rows(row, reason):
    parsed = parse(csv_file("A,R9,1", row))
    assert [(error.row, error.reason) for error in parsed.errors] == [(3, reason)]
    assert parsed.errors[0].message
    assert (parsed.total_rows, len(parsed.seats)) == (2, 1)


@pytest.mark.parametrize(
    ("element", "reason"),
    [
        ("{}", "missing_field"),
        ('{"zone_code": null, "row_label": "R1", "seat_number": 1}', "missing_field"),
        ('{"zone_code": 1, "row_label": "R1", "seat_number": 1}', "invalid_value"),
        ('{"zone_code": "A", "row_label": 1, "seat_number": 1}', "invalid_value"),
        ('{"zone_code": "A", "row_label": "R1", "seat_number": "1"}', "invalid_value"),
        ('{"zone_code": "A", "row_label": "R1", "seat_number": 1.0}', "invalid_value"),
        ('{"zone_code": "A", "row_label": "R1", "seat_number": true}', "invalid_value"),
        ('{"zone_code": "A", "row_label": "R1", "seat_number": [1]}', "invalid_value"),
        (
            '{"zone_code": "A", "row_label": "R1", "seat_number": ' + "9" * 5000 + "}",
            "invalid_value",
        ),
        ('{"zone_code": "A", "row_label": "\\u0000", "seat_number": 1}', "invalid_value"),
        # 無法以 UTF-8 保存。沒有擋下時，寫入資料庫會一直失敗
        ('{"zone_code": "A", "row_label": "\\ud800", "seat_number": 1}', "invalid_value"),
        ('{"zone_code": "\\ud800", "row_label": "R1", "seat_number": 1}', "invalid_value"),
    ],
)
def test_invalid_json_elements(element, reason):
    assert errors(f"[{element}]", "json") == [(1, reason)]


def test_unknown_json_keys_are_ignored():
    element = '{"zone_code": "A", "row_label": "R1", "seat_number": 1, " ": "x", "note": [1]}'
    assert len(parse(f"[{element}]", "json").seats) == 1


def test_every_duplicated_row_is_an_error():
    """I9：包含第一次出現的列。01 與 1 是相同的座位。"""
    parsed = parse(csv_file("A,R1,1", "A,R1,2", "A,R1,01", "A,R1,1", "Z,R1,1", "Z,R1,1"))
    assert [(error.row, error.reason) for error in parsed.errors] == [
        (2, "duplicate_in_file"),
        (4, "duplicate_in_file"),
        (5, "duplicate_in_file"),
        # 不屬於活動的區域優先
        (6, "unknown_zone"),
        (7, "unknown_zone"),
    ]
    assert [seat.row for seat in parsed.seats] == [3]
    assert [error.message for error in parsed.errors[:3]] == [
        "座位與第 4 列重複",
        "座位與第 2 列重複",
        "座位與第 2 列重複",
    ]


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"\xef\xbb\xbf",
        HEADER.encode(),
        b"A,R1,1\n",
        b"zone_code,row_label\nA,R1\n",
        b"zone_code,zone_code,row_label,seat_number\nA,A,R1,1\n",
        HEADER.encode() + "區域,R1,1\n".encode("big5"),
        # 引號沒有結尾
        HEADER.encode() + b'A,"R1,1\nA,R1,2\n',
        HEADER.encode() + b"," * (MAX_RECORD_LENGTH + 1),
        json_file(("A", "R1", 1)),
        # 引號內可以換行，因此每一行都很短時，一筆仍可能很長
        b"zone_code,row_label,seat_number," + b'"\n",' * MAX_RECORD_LENGTH + b"x\nA,R1,1\n",
        HEADER.encode() + b"A,R1,1," + b'"\n",' * MAX_RECORD_LENGTH + b"x\n",
    ],
)
def test_unreadable_csv(content):
    with pytest.raises(InvalidFileError):
        parse(content)


@pytest.mark.parametrize(
    "content",
    [
        "",
        "[]",
        "{}",
        "null",
        "[1]",
        "[[]]",
        "[{}",
        "[{},]",
        "[{} {}]",
        "[{}] x",
        "[{]",
        b"\xff",
        # 單一元素過大或過深。直接解析整個檔案會超過記憶體上限
        '[{"a": [' + "[]," * MAX_RECORD_LENGTH + "[]]}]",
        '[{"a": ' + "[" * (MAX_RECORD_LENGTH - 100) + "]" * 50 + "}]",
        csv_file("A,R1,1"),
    ],
)
def test_unreadable_json(content):
    with pytest.raises(InvalidFileError):
        parse(content, "json")


def test_pretty_printed_json():
    content = json.dumps([{"zone_code": "A", "row_label": "R1", "seat_number": 1}] * 1, indent=4)
    assert len(parse(f"\n {content} \n", "json").seats) == 1


@pytest.mark.parametrize("file_format", ["csv", "json"])
def test_row_limit(file_format):
    def content(count: int) -> bytes:
        rows = [("A", f"R{n // 1000}", n % 1000 + 1) for n in range(count)]
        if file_format == "json":
            return json_file(*rows)
        return csv_file(*(",".join(map(str, row)) for row in rows))

    progress = ParsingProgress()
    parsed = parse(content(MAX_ROWS), file_format, progress)
    assert (parsed.total_rows, len(parsed.seats), progress.processed_rows) == (MAX_ROWS,) * 3
    with pytest.raises(TooManyRowsError):
        parse(content(MAX_ROWS + 1), file_format)


def test_too_many_rows_stop_early():
    """超過上限後不可繼續讀取：之後的內容錯誤也不影響結果。"""
    with pytest.raises(TooManyRowsError):
        parse("[" + "{}," * (MAX_ROWS + 1) + "invalid", "json")


def test_stops_when_the_worker_is_stopping():
    progress = ParsingProgress(should_stop=True)
    with pytest.raises(ParsingStoppedError):
        parse(csv_file(*(f"A,R1,{n}" for n in range(1, 5000))), progress=progress)
    assert progress.processed_rows < 5000
