"""一場活動的訊息緩衝：合併、慢速客戶端與關閉。"""

import asyncio
import json
from datetime import UTC, datetime, timedelta

import pytest

from app.api.websocket import CloseCode
from app.modules.realtime.channel import Channel, SeatEvent, SubscriptionClosedError

NOW = datetime(2026, 12, 24, 4, tzinfo=UTC)


def seat_event(seq: int, seat_id: int = 1, status: str = "held", version: int = 2) -> SeatEvent:
    return SeatEvent(seq, seat_id, status, version, NOW + timedelta(seconds=seq))


@pytest.fixture
def channel() -> Channel:
    return Channel(event_id=7, position=100, backlog=3)


async def read(subscription) -> dict:
    async with asyncio.timeout(1):
        return json.loads(await subscription.next_message())


async def test_events_are_merged_and_each_seat_keeps_only_the_latest_state(channel):
    subscription = channel.subscribe(b"token")
    channel.publish_events(
        [seat_event(101, 1, "held", 2), seat_event(102, 2), seat_event(103, 1, "available", 3)]
    )
    assert await read(subscription) == {
        "type": "seats",
        "from_seq": 101,
        "to_seq": 103,
        "oldest_change_at": "2026-12-24T04:01:41+00:00",
        "changes": [
            {"seat_id": 1, "status": "available", "version": 3},
            {"seat_id": 2, "status": "held", "version": 2},
        ],
    }
    channel.publish_events([seat_event(104)])
    message = await read(subscription)
    assert (message["from_seq"], message["to_seq"]) == (104, 104)


async def test_subscription_receives_only_later_messages(channel):
    channel.publish_events([seat_event(101)])
    subscription = channel.subscribe(b"token")
    channel.publish_heartbeat(delayed=False)
    message = await read(subscription)
    assert datetime.fromisoformat(message.pop("sent_at")).tzinfo is not None
    assert message == {"type": "heartbeat", "seq": 101, "delayed": False}


async def test_waiting_subscriptions_are_woken_up(channel):
    readers = [asyncio.create_task(read(channel.subscribe(b"token"))) for _ in range(3)]
    await asyncio.sleep(0)
    channel.publish_events([seat_event(101)])
    assert [message["to_seq"] for message in await asyncio.gather(*readers)] == [101] * 3


async def test_slow_subscription_skips_to_the_end_and_resynchronizes(channel):
    """落後不超過上限時仍收到每一則；超過時捨棄積壓的訊息，並從最新的位置繼續。"""
    subscription = channel.subscribe(b"token")
    for seq in range(101, 104):
        channel.publish_events([seat_event(seq)])
    assert (await read(subscription))["to_seq"] == 101
    for seq in range(104, 107):
        channel.publish_events([seat_event(seq)])
    assert await read(subscription) == {"type": "resync"}
    channel.publish_events([seat_event(107)])
    message = await read(subscription)
    assert (message["from_seq"], message["to_seq"]) == (107, 107)


async def test_backlog_is_shared_and_bounded(channel):
    """沒有人讀取時，訊息數也不超過上限，且不隨訂閱者增加。"""
    for _ in range(100):
        channel.subscribe(b"token")
    for seq in range(101, 200):
        channel.publish_events([seat_event(seq)])
    assert len(channel._messages) == 3


async def test_closing_discards_pending_messages(channel):
    subscription, other = channel.subscribe(b"a"), channel.subscribe(b"b")
    channel.publish_events([seat_event(101)])
    subscription.close(CloseCode.UNAUTHENTICATED)
    with pytest.raises(SubscriptionClosedError) as closed:
        await subscription.next_message()
    assert closed.value.code == 4401
    assert (await read(other))["to_seq"] == 101


async def test_closing_wakes_up_a_waiting_subscription(channel):
    waiting = asyncio.create_task(channel.subscribe(b"token").next_message())
    await asyncio.sleep(0)
    channel.close(CloseCode.NOT_FOUND)
    with pytest.raises(SubscriptionClosedError):
        async with asyncio.timeout(1):
            await waiting
