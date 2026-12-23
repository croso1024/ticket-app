"""解析匯入檔案，並檢查不需查詢座位即可判斷的錯誤。

不使用資料庫與 event loop，由 worker 在 thread 內執行。所有通過檢查的內容都必須能寫入資料庫，
否則 job 會一直失敗。
"""

import csv
import io
import json
import re
import unicodedata
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from app.api.schemas import INTEGER_MAX
from app.modules.seat_import.models import ErrorReason, FileFormat

COLUMNS = ("zone_code", "row_label", "seat_number")
MAX_ROWS = 100_000
MAX_TEXT_LENGTH = 20
# CSV 的一筆（引號內可換行，因此可能跨越多行）或 JSON 的一個元素。沒有上限時，20MB 的惡意內容
# 解析後會超過記憶體上限
MAX_RECORD_LENGTH = 10_000
# 每處理多少列，更新一次進度並檢查是否應停止
PROGRESS_INTERVAL = 1_000

_JSON_WHITESPACE = re.compile(r"[ \t\n\r]*")
_DIGITS = re.compile(r"[0-9]+")


class InvalidFileError(Exception):
    """無法解析整個檔案（I13）。訊息只供日誌使用。"""


class TooManyRowsError(Exception):
    """超過 100,000 列（I13）。"""


class ParsingStoppedError(Exception):
    """worker 正在停止。"""


class SeatRow(NamedTuple):
    row: int
    zone_code: str
    row_label: str
    seat_number: int

    @property
    def position(self) -> tuple[str, str, int]:
        return self.zone_code, self.row_label, self.seat_number


class RowError(NamedTuple):
    row: int
    reason: ErrorReason
    message: str


@dataclass(slots=True)
class ParsedFile:
    total_rows: int
    # 沒有錯誤的列。是否與既有的座位重複須另外查詢
    seats: list[SeatRow]
    errors: list[RowError]


@dataclass(slots=True)
class ParsingProgress:
    """解析的 thread 與 event loop 之間共用。各欄位都只有一方寫入。"""

    processed_rows: int = 0
    # thread 無法強制取消，因此由解析的一方定期檢查
    should_stop: bool = field(default=False)


class _RowProblem(Exception):
    def __init__(self, reason: ErrorReason, message: str) -> None:
        super().__init__(message)
        self.reason: ErrorReason = reason
        self.message = message


def parse_file(
    content: bytes,
    file_format: FileFormat,
    zone_codes: Iterable[str],
    progress: ParsingProgress,
) -> ParsedFile:
    """一列有多種錯誤時只記錄第一種，順序與 docs/API.md 的 `errors[].reason` 相同。"""
    known_zones = frozenset(zone_codes)
    records = _read_csv(content) if file_format == "csv" else _read_json(content)
    seats: list[SeatRow] = []
    errors: list[RowError] = []
    total_rows = 0
    for row, record in records:
        total_rows += 1
        if total_rows > MAX_ROWS:
            raise TooManyRowsError
        if total_rows % PROGRESS_INTERVAL == 0:
            progress.processed_rows = total_rows
            if progress.should_stop:
                raise ParsingStoppedError
        try:
            seats.append(_check_row(row, record, known_zones))
        except _RowProblem as problem:
            errors.append(RowError(row, problem.reason, problem.message))
    if total_rows == 0:
        raise InvalidFileError("沒有任何資料")
    seats, duplicates = _separate_duplicates(seats)
    errors = sorted([*errors, *duplicates])
    progress.processed_rows = total_rows
    return ParsedFile(total_rows, seats, errors)


def _check_row(row: int, record: Mapping[Any, Any], known_zones: frozenset[str]) -> SeatRow:
    missing = [name for name in COLUMNS if _is_missing(record.get(name))]
    if missing:
        raise _RowProblem("missing_field", f"缺少 {'、'.join(missing)}")
    if _EXTRA_CELLS in record:
        raise _RowProblem("invalid_value", "欄位數比標題列多")
    zone_code = _check_text("zone_code", record["zone_code"])
    row_label = _check_text("row_label", record["row_label"])
    seat_number = _check_seat_number(record["seat_number"])
    if zone_code not in known_zones:
        raise _RowProblem("unknown_zone", f"區域 {zone_code} 不屬於此活動")
    return SeatRow(row, zone_code, row_label, seat_number)


def _is_missing(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _check_text(name: str, value: Any) -> str:
    if not isinstance(value, str):
        raise _RowProblem("invalid_value", f"{name} 必須是文字")
    value = value.strip()
    if len(value) > MAX_TEXT_LENGTH:
        raise _RowProblem("invalid_value", f"{name} 最多 {MAX_TEXT_LENGTH} 個字元")
    # Cs 為不成對的 surrogate，JSON 可用 \ud800 表示，但無法以 UTF-8 保存
    if any(unicodedata.category(character) in ("Cc", "Cs") for character in value):
        raise _RowProblem("invalid_value", f"{name} 包含不允許的字元")
    return value


def _check_seat_number(value: Any) -> int:
    # CSV 的值一律為文字；JSON 只接受整數，不接受 "1"、1.0 與 true
    if isinstance(value, _CsvText):
        digits = value.strip()
        if _DIGITS.fullmatch(digits):
            digits = digits.lstrip("0")
            # 先檢查長度：Python 拒絕轉換太長的數字
            value = int(digits) if 0 < len(digits) <= len(str(INTEGER_MAX)) else 0
    if type(value) is not int or not 1 <= value <= INTEGER_MAX:
        raise _RowProblem("invalid_value", f"seat_number 必須是 1 到 {INTEGER_MAX} 的整數")
    return value


def _separate_duplicates(seats: list[SeatRow]) -> tuple[list[SeatRow], list[RowError]]:
    """重複的列全部視為錯誤，包含第一次出現的列（I9）。"""
    first_rows: dict[tuple[str, str, int], int] = {}
    # 重複的列與另一列的列號
    duplicated: dict[int, int] = {}
    for seat in seats:
        first_row = first_rows.setdefault(seat.position, seat.row)
        if first_row != seat.row:
            duplicated[seat.row] = first_row
            duplicated.setdefault(first_row, seat.row)
    if not duplicated:
        return seats, []
    errors = [
        RowError(row, "duplicate_in_file", f"座位與第 {other} 列重複")
        for row, other in duplicated.items()
    ]
    return [seat for seat in seats if seat.row not in duplicated], errors


# CSV


class _CsvText(str):
    """CSV 的值。數字也是文字，須與 JSON 的文字區分。"""


# 代表該列的欄位數比標題列多。不使用文字，否則可能與檔案中的欄位名稱相同
_EXTRA_CELLS = object()


def _read_csv(content: bytes) -> Iterator[tuple[int, Mapping[Any, Any]]]:
    """列號為檔案中的行號，標題是第 1 行（I12）。引號內可以換行，此時為該列開始的行號。"""
    # strict：引號沒有結尾時視為錯誤，否則之後的所有內容會成為同一個欄位
    lines = _CsvLines(content)
    reader = csv.reader(lines, strict=True)
    try:
        header = [name.strip() for name in next(reader, [])]
        lines.start_record()
        if any(header.count(name) != 1 for name in COLUMNS):
            raise InvalidFileError("第一列必須是標題列，並包含所有欄位")
        previous_line = reader.line_num
        for cells in reader:
            lines.start_record()
            row, previous_line = previous_line + 1, reader.line_num
            # 空白行
            if not cells or (len(cells) == 1 and not cells[0].strip()):
                continue
            record: dict[Any, Any] = dict(zip(header, map(_CsvText, cells), strict=False))
            if len(cells) > len(header):
                record[_EXTRA_CELLS] = True
            yield row, record
    except csv.Error as error:
        raise InvalidFileError(f"CSV 格式錯誤：{error}") from None


class _CsvLines:
    """逐行讀取，並限制目前這一筆的總長度。csv 只在需要時才讀取下一行。"""

    def __init__(self, content: bytes) -> None:
        # newline=""：保留原本的換行字元，由 csv 處理
        self._lines = io.TextIOWrapper(io.BytesIO(content), encoding="utf-8-sig", newline="")
        self._record_length = 0

    def start_record(self) -> None:
        self._record_length = 0

    def __iter__(self) -> Iterator[str]:
        return self

    def __next__(self) -> str:
        try:
            line = self._lines.readline(MAX_RECORD_LENGTH + 1)
        except UnicodeDecodeError:
            raise InvalidFileError("不是 UTF-8") from None
        if not line:
            raise StopIteration
        self._record_length += len(line)
        if self._record_length > MAX_RECORD_LENGTH:
            raise InvalidFileError(f"一筆資料超過 {MAX_RECORD_LENGTH} 個字元")
        return line


# JSON


def _parse_json_integer(digits: str) -> int:
    # Python 拒絕轉換太長的數字。超出範圍的值只需視為該列的錯誤
    return int(digits) if len(digits) <= 20 else 0


_JSON_DECODER = json.JSONDecoder(parse_int=_parse_json_integer)


def _read_json(content: bytes) -> Iterator[tuple[int, Mapping[str, Any]]]:
    """列號為元素的順序，從 1 起算（I12）。逐一解析元素，不會將整個檔案轉為物件。"""
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise InvalidFileError("不是 UTF-8") from None
    position = _skip_whitespace(text, 0)
    if not text.startswith("[", position):
        raise InvalidFileError("必須是陣列")
    position = _skip_whitespace(text, position + 1)
    row = 0
    if not text.startswith("]", position):
        while True:
            row += 1
            element, position = _read_element(text, position)
            yield row, element
            position = _skip_whitespace(text, position)
            if not text.startswith(",", position):
                break
            position = _skip_whitespace(text, position + 1)
        if not text.startswith("]", position):
            raise InvalidFileError(f"第 {row} 個元素之後缺少 , 或 ]")
    if _skip_whitespace(text, position + 1) != len(text):
        raise InvalidFileError("陣列之後還有其他內容")


def _read_element(text: str, position: int) -> tuple[Mapping[str, Any], int]:
    # 只交給解析器有限的長度，太長的元素因此會解析失敗
    window = text[position : position + MAX_RECORD_LENGTH]
    if not window.startswith("{"):
        raise InvalidFileError("元素必須是物件")
    try:
        element, length = _JSON_DECODER.raw_decode(window)
    except (ValueError, RecursionError):
        raise InvalidFileError("JSON 格式錯誤，或單一元素太長") from None
    return element, position + length


def _skip_whitespace(text: str, position: int) -> int:
    matched = _JSON_WHITESPACE.match(text, position)
    assert matched is not None
    return matched.end()
