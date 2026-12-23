"""產生銷售報表的 Excel。只處理內容，不存取資料庫。

三個工作表的數字都由同一批訂單累加，因此一定互相吻合。訂單逐批加入，記憶體用量不隨訂單數增加。
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import NamedTuple
from zoneinfo import ZoneInfo

import xlsxwriter

from app.modules.orders.models import OrderStatus

SUMMARY_SHEET = "摘要"
ZONES_SHEET = "區域彙總"
ORDERS_SHEET = "訂單明細"
# Excel 單一工作表的上限，包含標題列
MAX_SHEET_ROWS = 1_048_576

ORDER_STATUS_LABELS: dict[OrderStatus, str] = {
    "paid": "已付款",
    "pending_payment": "等待付款",
    "payment_processing": "付款處理中",
    "cancelled": "已取消",
    "expired": "已逾時",
}
PAYMENT_STATUS_LABELS = {
    "processing": "處理中",
    "succeeded": "付款成功",
    "failed": "付款失敗",
    "refund_pending": "退款中",
    "refunded": "已退款",
}

# XlsxWriter 會處理控制字元，但不處理這兩個 XML 不允許的字元，Excel 會將檔案視為損壞
_INVALID_CHARACTERS = str.maketrans({"\ufffe": "\ufffd", "\uffff": "\ufffd"})


@dataclass(frozen=True, slots=True)
class ReportZone:
    id: int
    zone_code: str
    price: int
    seat_count: int


@dataclass(frozen=True, slots=True)
class ReportEvent:
    id: int
    title: str
    venue: str
    sale_starts_at: datetime
    sale_ends_at: datetime
    zones: Sequence[ReportZone]


class ReportSeat(NamedTuple):
    zone_id: int
    row_label: str
    seat_number: int
    price: int


class ReportOrder(NamedTuple):
    id: int
    user_id: int
    email: str
    status: OrderStatus
    seats: Sequence[ReportSeat]
    subtotal: int
    service_fee: int
    total: int
    created_at: datetime
    # 最近一次付款的狀態，從未付款時為 None
    payment_status: str | None


@dataclass(slots=True)
class _Totals:
    orders: int = 0
    seats: int = 0
    subtotal: int = 0
    service_fee: int = 0
    total: int = 0


@dataclass(slots=True)
class _ZoneSales:
    seats: int = 0
    subtotal: int = 0


@dataclass(slots=True)
class _Statistics:
    by_status: dict[OrderStatus, _Totals] = field(
        default_factory=lambda: {status: _Totals() for status in ORDER_STATUS_LABELS}
    )
    # 只計算已付款的訂單（P3）
    by_zone: dict[int, _ZoneSales] = field(default_factory=dict)

    def add(self, order: ReportOrder) -> None:
        totals = self.by_status[order.status]
        totals.orders += 1
        totals.seats += len(order.seats)
        totals.subtotal += order.subtotal
        totals.service_fee += order.service_fee
        totals.total += order.total
        if order.status == "paid":
            for seat in order.seats:
                sales = self.by_zone.setdefault(seat.zone_id, _ZoneSales())
                sales.seats += 1
                sales.subtotal += seat.price


class ReportWorkbook:
    """依序呼叫 `add_orders` 任意次，最後呼叫一次 `finish`。

    全部是同步的運算與檔案存取，必須在 thread 內執行。`directory` 用於暫存，須預留數百 MB。
    """

    def __init__(self, directory: Path, event: ReportEvent, timezone: str) -> None:
        self.path = directory / "report.xlsx"
        self._event = event
        self._timezone = timezone
        self._zone_info = ZoneInfo(timezone)
        self._zone_codes = {zone.id: zone.zone_code for zone in event.zones}
        self._statistics = _Statistics()
        self._workbook = xlsxwriter.Workbook(
            str(self.path), {"constant_memory": True, "tmpdir": str(directory)}
        )
        self._bold = self._workbook.add_format({"bold": True})
        self._money = self._workbook.add_format({"num_format": "#,##0"})
        self._time = self._workbook.add_format({"num_format": "yyyy-mm-dd hh:mm:ss"})
        # 摘要與區域彙總放在前面，但要等所有訂單加入後才能寫入。每個工作表各有暫存檔，順序不受限
        self._summary = self._workbook.add_worksheet(SUMMARY_SHEET)
        self._zones = self._workbook.add_worksheet(ZONES_SHEET)
        self._order_sheet_count = 0
        self._start_order_sheet()

    def add_orders(self, orders: Sequence[ReportOrder]) -> None:
        for order in orders:
            if self._next_row == MAX_SHEET_ROWS:
                self._start_order_sheet()
            self._write_order(order)
            self._statistics.add(order)

    def finish(self, *, read_from: datetime, read_until: datetime) -> Path:
        """寫入摘要與區域彙總並壓縮，回傳完成的檔案。參數為讀取訂單的期間。"""
        self._write_summary(read_from, read_until)
        self._write_zones()
        self._workbook.close()
        return self.path

    def _start_order_sheet(self) -> None:
        """超過單一工作表的上限時，接續到下一個。超出的列會被 XlsxWriter 默默捨棄。"""
        self._order_sheet_count += 1
        suffix = f"（{self._order_sheet_count}）" if self._order_sheet_count > 1 else ""
        self._orders = self._workbook.add_worksheet(ORDERS_SHEET + suffix)
        self._orders.freeze_panes(1, 0)
        for column, (title, width) in enumerate(
            (
                ("訂單編號", 12),
                ("買家編號", 12),
                ("買家 Email", 30),
                ("訂單狀態", 12),
                ("張數", 8),
                ("座位", 40),
                ("票價小計", 12),
                ("服務費", 12),
                ("總額", 12),
                (self._with_timezone("建立時間"), 28),
                ("最近一次付款", 14),
            )
        ):
            self._orders.set_column(column, column, width)
            self._orders.write_string(0, column, title, self._bold)
        self._next_row = 1

    def _write_order(self, order: ReportOrder) -> None:
        sheet, row = self._orders, self._next_row
        seats = "、".join(
            f"{self._zone_codes[seat.zone_id]} 區 {seat.row_label} 排 {seat.seat_number} 號"
            for seat in order.seats
        )
        sheet.write_number(row, 0, order.id)
        sheet.write_number(row, 1, order.user_id)
        # 使用者可輸入的文字一律使用 write_string，以 = 開頭時才不會被當成公式
        sheet.write_string(row, 2, _clean(order.email))
        sheet.write_string(row, 3, ORDER_STATUS_LABELS[order.status])
        sheet.write_number(row, 4, len(order.seats))
        sheet.write_string(row, 5, _clean(seats))
        sheet.write_number(row, 6, order.subtotal, self._money)
        sheet.write_number(row, 7, order.service_fee, self._money)
        sheet.write_number(row, 8, order.total, self._money)
        sheet.write_datetime(row, 9, self._local_time(order.created_at), self._time)
        if order.payment_status is not None:
            sheet.write_string(row, 10, PAYMENT_STATUS_LABELS[order.payment_status])
        self._next_row += 1

    def _write_summary(self, read_from: datetime, read_until: datetime) -> None:
        sheet, event = self._summary, self._event
        sheet.set_column(0, 0, 34)
        sheet.set_column(1, 3, 22)
        paid = self._statistics.by_status["paid"]
        row = 0
        for label, value in (
            ("活動編號", event.id),
            ("活動標題", event.title),
            ("場地", event.venue),
            ("時區", self._timezone),
            (self._with_timezone("開賣時間"), event.sale_starts_at),
            (self._with_timezone("售票結束時間"), event.sale_ends_at),
            (self._with_timezone("訂單讀取開始"), read_from),
            (self._with_timezone("訂單讀取結束"), read_until),
        ):
            sheet.write_string(row, 0, label, self._bold)
            if isinstance(value, datetime):
                sheet.write_datetime(row, 1, self._local_time(value), self._time)
            elif isinstance(value, int):
                sheet.write_number(row, 1, value)
            else:
                sheet.write_string(row, 1, _clean(value))
            row += 1

        row += 1
        for label, value in (
            ("已售張數", paid.seats),
            ("票價小計", paid.subtotal),
            ("服務費", paid.service_fee),
            ("銷售總額", paid.total),
        ):
            sheet.write_string(row, 0, label, self._bold)
            sheet.write_number(row, 1, value, self._money)
            row += 1

        row += 1
        self._write_header(self._summary, row, ("訂單狀態", "訂單數", "張數", "總額"))
        for status, totals in self._statistics.by_status.items():
            row += 1
            sheet.write_string(row, 0, ORDER_STATUS_LABELS[status])
            sheet.write_number(row, 1, totals.orders, self._money)
            sheet.write_number(row, 2, totals.seats, self._money)
            sheet.write_number(row, 3, totals.total, self._money)
        sheet.write_string(row + 2, 0, "銷售金額只計算已付款的訂單")

    def _write_zones(self) -> None:
        sheet = self._zones
        sheet.set_column(0, 4, 16)
        self._write_header(sheet, 0, ("區域", "票價", "座位數", "已售張數", "票價小計"))
        for row, zone in enumerate(self._event.zones, start=1):
            sales = self._statistics.by_zone.get(zone.id, _ZoneSales())
            sheet.write_string(row, 0, _clean(zone.zone_code))
            for column, value in enumerate(
                (zone.price, zone.seat_count, sales.seats, sales.subtotal), start=1
            ):
                sheet.write_number(row, column, value, self._money)

    def _write_header(self, sheet, row: int, titles: Sequence[str]) -> None:
        for column, title in enumerate(titles):
            sheet.write_string(row, column, title, self._bold)

    def _with_timezone(self, label: str) -> str:
        return f"{label}（{self._timezone}）"

    def _local_time(self, value: datetime) -> datetime:
        """Excel 的時間沒有時區，因此轉換後移除，時區只註明於標題。"""
        return value.astimezone(self._zone_info).replace(tzinfo=None, microsecond=0)


def _clean(value: str) -> str:
    return value.translate(_INVALID_CHARACTERS)
