"""報表的內容。以 openpyxl 重新讀取產生的檔案，確認 Excel 實際會看到的值。"""

from datetime import UTC, datetime
from typing import Any

import openpyxl
import pytest

from app.modules.reports import workbook
from app.modules.reports.workbook import (
    ReportEvent,
    ReportOrder,
    ReportSeat,
    ReportWorkbook,
    ReportZone,
)

ZONES = (ReportZone(1, "A", 4800, 100), ReportZone(2, "B", 3600, 50), ReportZone(3, "C", 1, 10))
NOON = datetime(2026, 12, 24, 4, 0, tzinfo=UTC)
LATE = datetime(2026, 12, 24, 16, 30, 5, 999_999, tzinfo=UTC)


def make_event(**changes: Any) -> ReportEvent:
    values = {
        "id": 12,
        "title": "冬日星光演唱會",
        "venue": "範例體育館",
        "sale_starts_at": NOON,
        "sale_ends_at": LATE,
        "zones": ZONES,
    }
    return ReportEvent(**(values | changes))


def make_order(order_id: int, status: str = "paid", *zone_ids: int, **changes: Any) -> ReportOrder:
    prices = {zone.id: zone.price for zone in ZONES}
    seats = [ReportSeat(zone, "26", 23 + n, prices[zone]) for n, zone in enumerate(zone_ids or [1])]
    subtotal = sum(seat.price for seat in seats)
    fee = (subtotal * 5 + 50) // 100
    order = ReportOrder(
        order_id, 7, "a@example.com", status, seats, subtotal, fee, subtotal + fee, LATE, None
    )
    return order._replace(**changes)


def generate(tmp_path, *batches, event=None, timezone="Asia/Taipei") -> dict[str, list[tuple]]:
    """每個工作表的所有列。"""
    report = ReportWorkbook(tmp_path, event or make_event(), timezone)
    for batch in batches:
        report.add_orders(batch)
    path = report.finish(read_from=NOON, read_until=LATE)
    book = openpyxl.load_workbook(path)
    # 以 = 開頭的文字若成為公式，類型會是 f
    kinds = {cell.data_type for sheet in book for row in sheet for cell in row}
    assert "f" not in kinds
    return {sheet.title: [tuple(row) for row in sheet.values] for sheet in book}


def summary_values(sheets: dict[str, list[tuple]]) -> dict[str, Any]:
    return {row[0]: row[1] for row in sheets["摘要"] if row[0] is not None}


def test_the_three_sheets(tmp_path):
    orders = [
        make_order(1, "paid", 1, 2, payment_status="succeeded"),
        make_order(2, "cancelled", 2, payment_status="refunded"),
        make_order(3, "paid", 1),
        make_order(4, "expired", 1, 1, 1, 1),
    ]
    sheets = generate(tmp_path, orders[:3], orders[3:])
    assert list(sheets) == ["摘要", "區域彙總", "訂單明細"]
    taipei = datetime(2026, 12, 25, 0, 30, 5)
    assert sheets["訂單明細"] == [
        (
            "訂單編號", "買家編號", "買家 Email", "訂單狀態", "張數", "座位", "票價小計", "服務費",
            "總額", "建立時間（Asia/Taipei）", "最近一次付款",
        ),
        (1, 7, "a@example.com", "已付款", 2, "A 區 26 排 23 號、B 區 26 排 24 號", 8400, 420, 8820,
         taipei, "付款成功"),
        (2, 7, "a@example.com", "已取消", 1, "B 區 26 排 23 號", 3600, 180, 3780, taipei, "已退款"),
        (3, 7, "a@example.com", "已付款", 1, "A 區 26 排 23 號", 4800, 240, 5040, taipei, None),
        (4, 7, "a@example.com", "已逾時", 4,
         "、".join(f"A 區 26 排 {number} 號" for number in range(23, 27)),
         19200, 960, 20160, taipei, None),
    ]  # fmt: skip
    # 沒有銷售的區域也列出；取消與逾時的訂單不計入
    assert sheets["區域彙總"] == [
        ("區域", "票價", "座位數", "已售張數", "票價小計"),
        ("A", 4800, 100, 2, 9600),
        ("B", 3600, 50, 1, 3600),
        ("C", 1, 10, 0, 0),
    ]
    summary = summary_values(sheets)
    assert (summary["活動編號"], summary["活動標題"], summary["場地"], summary["時區"]) == (
        12, "冬日星光演唱會", "範例體育館", "Asia/Taipei",
    )  # fmt: skip
    # P3：只計算已付款的訂單
    assert [summary[key] for key in ("已售張數", "票價小計", "服務費", "銷售總額")] == [
        3, 13200, 660, 13860,
    ]  # fmt: skip
    statuses = [row for row in sheets["摘要"] if row[2] is not None]
    assert statuses == [
        ("訂單狀態", "訂單數", "張數", "總額"),
        ("已付款", 2, 3, 13860),
        ("等待付款", 0, 0, 0),
        ("付款處理中", 0, 0, 0),
        ("已取消", 1, 1, 3780),
        ("已逾時", 1, 4, 20160),
    ]


@pytest.mark.parametrize(
    ("timezone", "expected"),
    [
        ("Asia/Taipei", datetime(2026, 12, 25, 0, 30, 5)),
        ("UTC", datetime(2026, 12, 24, 16, 30, 5)),
        ("America/New_York", datetime(2026, 12, 24, 11, 30, 5)),
    ],
)
def test_times_use_the_requested_timezone(tmp_path, timezone, expected):
    sheets = generate(tmp_path, [make_order(1)], timezone=timezone)
    header, order = sheets["訂單明細"]
    assert (header[9], order[9]) == (f"建立時間（{timezone}）", expected)
    summary = summary_values(sheets)
    assert summary["時區"] == timezone
    assert summary[f"售票結束時間（{timezone}）"] == expected
    assert summary[f"訂單讀取結束（{timezone}）"] == expected


def test_daylight_saving_follows_the_date_of_each_order(tmp_path):
    summer = make_order(1, created_at=datetime(2026, 7, 1, 12, tzinfo=UTC))
    winter = make_order(2, created_at=datetime(2026, 12, 1, 12, tzinfo=UTC))
    sheets = generate(tmp_path, [summer, winter], timezone="America/New_York")
    assert [row[9].hour for row in sheets["訂單明細"][1:]] == [8, 7]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('=HYPERLINK("http://example.com")', None),
        ("{=1+1}", None),
        ("+1", None),
        ("@SUM(1)", None),
        ("https://example.com", None),
        ("00123", None),
        ("<b>&\"'", None),
        ("a_x0041_b", None),
        # XML 不允許的字元，原樣寫入會讓檔案無法開啟
        ("a\ufffeb\uffffc", "a\ufffdb\ufffdc"),
    ],
)
def test_text_is_kept_as_text(tmp_path, text, expected):
    event = make_event(title=text, venue=text, zones=[ReportZone(1, text, 4800, 1)])
    order = make_order(1, email=text)
    order = order._replace(seats=[ReportSeat(1, text, 1, 4800)])
    sheets = generate(tmp_path, [order], event=event)
    expected = expected or text

    # Excel 以 _x0041_ 表示字元，因此 XlsxWriter 會先跳脫底線。openpyxl 不還原，Excel 會
    def read(value: str) -> str:
        return value.replace("_x005F_", "_")

    summary = summary_values(sheets)
    assert (read(summary["活動標題"]), read(summary["場地"])) == (expected, expected)
    assert read(sheets["區域彙總"][1][0]) == expected
    row = sheets["訂單明細"][1]
    assert (read(row[2]), read(row[5])) == (expected, f"{expected} 區 {expected} 排 1 號")


def test_no_orders(tmp_path):
    sheets = generate(tmp_path)
    assert len(sheets["訂單明細"]) == 1
    assert summary_values(sheets)["銷售總額"] == 0
    assert [row[3] for row in sheets["區域彙總"][1:]] == [0, 0, 0]


def test_orders_continue_on_another_sheet_when_one_is_full(tmp_path, monkeypatch):
    """XlsxWriter 會默默捨棄超出上限的列。"""
    monkeypatch.setattr(workbook, "MAX_SHEET_ROWS", 3)
    sheets = generate(tmp_path, [make_order(number) for number in range(1, 6)])
    assert list(sheets) == ["摘要", "區域彙總", "訂單明細", "訂單明細（2）", "訂單明細（3）"]
    names = list(sheets)[2:]
    assert [[row[0] for row in sheets[name][1:]] for name in names] == [[1, 2], [3, 4], [5]]
    assert all(sheets[name][0] == sheets["訂單明細"][0] for name in names)
    assert summary_values(sheets)["已售張數"] == 5


def test_only_the_report_is_left(tmp_path):
    generate(tmp_path, [make_order(1)])
    assert [path.name for path in tmp_path.iterdir()] == ["report.xlsx"]
