"""將座位事件推送給這個 API 副本的即時連線。

每個副本各自讀取資料庫，不需要互相通知。順序由資料庫中的序號決定，因此連線到哪個副本結果都相同。
"""

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager

from app.api.websocket import CloseCode
from app.core.config import ApiSettings
from app.core.database import Database, query_deadline
from app.modules.auth.service import find_valid_token_hashes
from app.modules.realtime.channel import Channel, Subscription
from app.modules.realtime.source import READ_LIMIT, SeatEventSource
from app.runtime import Runtime
from app.worker.runner import WorkerTask

# 資料庫沒有回應時，不可讓其他工作一直等待唯一的一條連線
QUERY_TIMEOUT_SECONDS = 2.0


class TooManyStreamsError(Exception):
    """這個 API 副本的即時連線已達上限。"""


class SeatEventHub:
    def __init__(self, db: Database, settings: ApiSettings) -> None:
        """`db` 必須是專用的連線，避免搶票的尖峰時排不到連線。"""
        self._db = db
        self._source = SeatEventSource(db)
        self._settings = settings
        # 只包含有人觀看的活動
        self._channels: dict[int, Channel] = {}
        self._is_push_failing = False

    @property
    def connection_count(self) -> int:
        return sum(len(channel.subscriptions) for channel in self._channels.values())

    def tasks(self) -> Sequence[WorkerTask]:
        settings = self._settings
        return (
            WorkerTask("push_seat_events", settings.seat_push_interval_seconds, self._push),
            WorkerTask(
                "send_seat_heartbeats", settings.seat_heartbeat_interval_seconds, self._heartbeat
            ),
            WorkerTask(
                "check_stream_sessions",
                settings.session_check_interval_seconds,
                self._check_sessions,
            ),
        )

    @asynccontextmanager
    async def subscribe(self, event_id: int, token_hash: bytes) -> AsyncIterator[Subscription]:
        """進入區塊後的所有事件都會收到。連線數已達上限時丟出 TooManyStreamsError。

        必須在接受連線之前訂閱：客戶端於連線建立後取得座位狀態，因此狀態的序號一定不小於訂閱時
        的位置，兩者之間沒有空隙。
        """
        if self.connection_count >= self._settings.stream_max_connections:
            raise TooManyStreamsError
        if event_id not in self._channels:
            async with query_deadline(QUERY_TIMEOUT_SECONDS):
                position = await self._source.latest_seq(event_id)
            # 等待期間可能已由其他連線建立
            if event_id not in self._channels:
                self._channels[event_id] = Channel(
                    event_id, position, backlog=self._settings.seat_backlog_messages
                )
        channel = self._channels[event_id]
        subscription = channel.subscribe(token_hash)
        try:
            yield subscription
        finally:
            channel.subscriptions.discard(subscription)
            # 沒有人觀看時不再讀取
            if not channel.subscriptions and self._channels.get(event_id) is channel:
                del self._channels[event_id]

    async def _push(self, _: Runtime) -> bool:
        positions = {channel.event_id: channel.position for channel in self._channels.values()}
        if not positions:
            return False
        try:
            async with query_deadline(QUERY_TIMEOUT_SECONDS):
                new_events = await self._source.read_new_events(positions)
        except Exception:
            self._is_push_failing = True
            raise
        self._is_push_failing = False
        for event_id, events in new_events.items():
            channel = self._channels.get(event_id)
            # 讀取期間所有人都離開後又有人加入時，是新的 channel，位置可能不同
            if channel is not None and channel.position == positions[event_id]:
                channel.publish_events(events)
        return any(len(events) == READ_LIMIT for events in new_events.values())

    async def _heartbeat(self, _: Runtime) -> bool:
        channels = list(self._channels.values())
        if not channels:
            return False
        try:
            async with query_deadline(QUERY_TIMEOUT_SECONDS):
                delayed = await self._source.find_delayed(
                    [channel.event_id for channel in channels],
                    threshold_seconds=self._settings.seat_delay_threshold_seconds,
                )
        except Exception:
            # 讀不到資料庫時座位也不會更新，仍要告知客戶端，不可停止送出
            for channel in channels:
                channel.publish_heartbeat(delayed=True)
            raise
        for channel in channels:
            is_delayed = delayed.get(channel.event_id)
            if is_delayed is None:
                # 活動已被刪除
                channel.close(CloseCode.NOT_FOUND)
            else:
                channel.publish_heartbeat(delayed=is_delayed or self._is_push_failing)
        return False

    async def _check_sessions(self, _: Runtime) -> bool:
        """中斷憑證已失效的連線（A4）。一個查詢檢查所有連線。"""
        subscriptions = [
            subscription
            for channel in self._channels.values()
            for subscription in channel.subscriptions
        ]
        if not subscriptions:
            return False
        token_hashes = {subscription.token_hash for subscription in subscriptions}
        async with query_deadline(QUERY_TIMEOUT_SECONDS):
            valid = await find_valid_token_hashes(self._db, token_hashes)
        for subscription in subscriptions:
            if subscription.token_hash not in valid:
                subscription.close(CloseCode.UNAUTHENTICATED)
        return False
