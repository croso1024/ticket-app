"""一場活動的訊息與訂閱者。只在記憶體內運作，不讀取資料庫。

所有訂閱者共用同一份訊息，各自只記錄讀到哪裡，因此慢速的客戶端不會讓這裡的訊息增加：落後太多時
直接跳到最新的位置，並以 `resync` 要求重新取得座位狀態（R3）。
"""

import asyncio
import json
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from app.api.websocket import CloseCode

RESYNC = '{"type":"resync"}'


@dataclass(frozen=True, slots=True)
class SeatEvent:
    seq: int
    seat_id: int
    status: str
    seat_version: int
    created_at: datetime


class SubscriptionClosedError(Exception):
    """伺服器決定結束這個訂閱。"""

    def __init__(self, code: CloseCode) -> None:
        super().__init__(code.name)
        self.code = code


class Channel:
    def __init__(self, event_id: int, position: int, *, backlog: int) -> None:
        self.event_id = event_id
        # 已推送的最後一個序號
        self.position = position
        self.subscriptions: set[Subscription] = set()
        self._messages: deque[str] = deque(maxlen=backlog)
        # 累計發布的訊息數，包含已被移除的
        self._published = 0
        self._changed = asyncio.Event()
        self._is_delayed = False

    def subscribe(self, token_hash: bytes) -> "Subscription":
        subscription = Subscription(self, token_hash, self._published)
        self.subscriptions.add(subscription)
        return subscription

    def publish_events(self, events: Sequence[SeatEvent]) -> None:
        """`events` 為接續 `position` 的連續事件。合併為一則訊息，同一座位只保留最新的狀態。"""
        latest = {event.seat_id: event for event in events}
        message = {
            "type": "seats",
            "from_seq": self.position + 1,
            "to_seq": events[-1].seq,
            # 供量測推送的延遲，前端不使用
            "oldest_change_at": min(event.created_at for event in events).isoformat(),
            "changes": [
                {"seat_id": event.seat_id, "status": event.status, "version": event.seat_version}
                for event in latest.values()
            ],
        }
        self.position = events[-1].seq
        self._publish(message)

    def publish_heartbeat(self, *, delayed: bool) -> None:
        self._is_delayed = delayed
        self._publish(self.heartbeat())

    def heartbeat(self) -> dict[str, object]:
        """`sent_at` 讓前端得知訊息在途中等待了多久。

        這裡的上限只計算應用程式內的訊息。已交給作業系統的部分無法收回，網路緩慢時可能累積十多秒，
        而客戶端仍持續收到較舊的訊息，只有比較時間才能發現。
        """
        return {
            "type": "heartbeat",
            "seq": self.position,
            "delayed": self._is_delayed,
            "sent_at": datetime.now(UTC).isoformat(),
        }

    def close(self, code: CloseCode) -> None:
        for subscription in self.subscriptions:
            subscription.close(code)

    def read(self, cursor: int) -> tuple[int, str] | None:
        """回傳新的位置與 `cursor` 之後的一則訊息，沒有新訊息時為 None。"""
        if cursor == self._published:
            return None
        oldest = self._published - len(self._messages)
        if cursor < oldest:
            return self._published, RESYNC
        return cursor + 1, self._messages[cursor - oldest]

    async def wait_for_change(self) -> None:
        await self._changed.wait()

    def notify(self) -> None:
        self._changed.set()
        self._changed = asyncio.Event()

    def _publish(self, message: dict[str, object]) -> None:
        self._messages.append(encode(message))
        self._published += 1
        self.notify()


def encode(message: dict[str, object]) -> str:
    return json.dumps(message, separators=(",", ":"))


class Subscription:
    """一條即時連線的訂閱。只會收到訂閱之後的訊息。"""

    def __init__(self, channel: Channel, token_hash: bytes, cursor: int) -> None:
        self.channel = channel
        self.token_hash = token_hash
        self._cursor = cursor
        self._close_code: CloseCode | None = None

    def close(self, code: CloseCode) -> None:
        self._close_code = code
        self.channel.notify()

    async def next_message(self) -> str:
        """等待下一則訊息。訂閱被結束時丟出 SubscriptionClosedError，不再送出積壓的訊息。"""
        while True:
            if self._close_code is not None:
                raise SubscriptionClosedError(self._close_code)
            result = self.channel.read(self._cursor)
            if result is not None:
                self._cursor, message = result
                return message
            await self.channel.wait_for_change()
