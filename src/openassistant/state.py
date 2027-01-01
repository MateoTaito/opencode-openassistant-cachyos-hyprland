from __future__ import annotations

import asyncio
import time
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(slots=True)
class State:
    online: bool = True
    opencode_online: bool = False
    screen_enabled: bool = True
    mic_enabled: bool = False
    voice_online: bool = False
    voice_reply_enabled: bool = True
    stt_preference: str = "whisper"
    stt_backend: str = ""
    stt_loading: str = ""
    stt_error: str = ""
    ptt_enabled: bool = False
    busy: bool = False
    working: bool = False
    tts_active: bool = False
    session_id: str = ""
    model: str = ""
    model_name: str = ""
    learning_mode: str = "off"
    learning_model: str = ""
    supervisor_model: str = ""
    supervisor_mode: str = "resolve"
    executor: str = "primary"
    task_permissions: bool = True
    max_actions: int = 160
    task_timeout_s: int = 1200
    progress: str = ""
    permission_count: int = 0
    learning_active: bool = False
    learning_error: str = ""
    stall: dict[str, Any] | None = None
    silent: bool = False
    answer: str = ""
    full_answer: str = ""
    truncated: bool = False
    streaming: str = ""
    error: str = ""
    last_query: str = ""
    last_transcript: str = ""
    queue_length: int = 0
    permission: dict[str, Any] | None = None
    question: dict[str, Any] | None = None
    updated_at: float = field(default_factory=time.time)

    def touch(self) -> None:
        self.updated_at = time.time()

    def snapshot(self) -> dict[str, Any]:
        return asdict(self)


class EventBus:
    """Fan-out of JSON events to local SSE subscribers (the Noctalia plugin)."""

    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._lock = asyncio.Lock()

    async def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=200)
        async with self._lock:
            self._subscribers.add(queue)
        return queue

    async def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        async with self._lock:
            self._subscribers.discard(queue)

    async def publish(self, event_type: str, data: dict[str, Any] | None = None) -> None:
        event = {"type": event_type, "data": data or {}}
        async with self._lock:
            subscribers = list(self._subscribers)
        for queue in subscribers:
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
                try:
                    queue.put_nowait(event)
                except asyncio.QueueFull:
                    pass
