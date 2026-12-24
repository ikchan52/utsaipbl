import asyncio
import json
import threading
import time

from app.state import state, state_lock

ESP_ONLINE_TIMEOUT_SEC = 15.0
SHUTDOWN_SENTINEL = "__SHUTDOWN__"

_subscribers_lock = threading.Lock()
_subscribers: list[tuple[asyncio.AbstractEventLoop, asyncio.Queue[str]]] = []
_shutting_down = False


def is_shutting_down() -> bool:
    return _shutting_down


def reset_shutdown() -> None:
    global _shutting_down
    _shutting_down = False


def notify_shutdown() -> None:
    global _shutting_down
    _shutting_down = True
    with _subscribers_lock:
        targets = list(_subscribers)

    for loop, queue in targets:
        try:
            loop.call_soon_threadsafe(_enqueue, queue, SHUTDOWN_SENTINEL)
        except RuntimeError:
            unsubscribe(queue)


def subscribe(loop: asyncio.AbstractEventLoop) -> asyncio.Queue[str]:
    queue: asyncio.Queue[str] = asyncio.Queue(maxsize=32)
    with _subscribers_lock:
        _subscribers.append((loop, queue))
    return queue


def unsubscribe(queue: asyncio.Queue[str]) -> None:
    with _subscribers_lock:
        _subscribers[:] = [(lp, q) for (lp, q) in _subscribers if q is not queue]


def _enqueue(queue: asyncio.Queue[str], payload: str) -> None:
    if queue.full():
        try:
            queue.get_nowait()
        except asyncio.QueueEmpty:
            pass
    try:
        queue.put_nowait(payload)
    except asyncio.QueueFull:
        pass


def publish_event(event_type: str = "status") -> None:
    payload = json.dumps({"type": event_type, "ts": round(time.time(), 2)})
    with _subscribers_lock:
        targets = list(_subscribers)

    for loop, queue in targets:
        try:
            loop.call_soon_threadsafe(_enqueue, queue, payload)
        except RuntimeError:
            # Event loop already closed
            unsubscribe(queue)


def is_esp_online() -> bool:
    return bool(
        state.esp.last_seen_ts is not None
        and (time.time() - state.esp.last_seen_ts) <= ESP_ONLINE_TIMEOUT_SEC
    )


async def esp_presence_watcher() -> None:
    was_online = False
    while True:
        await asyncio.sleep(2.0)
        with state_lock:
            now_online = is_esp_online()
        if now_online != was_online:
            was_online = now_online
            publish_event("status")
