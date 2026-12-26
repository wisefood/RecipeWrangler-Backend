"""Serve one search over Server-Sent Events, without cancelling it for being quiet.

Ported from FoodScholar (``services/qa_pipeline/streaming.py:sse_frames`` and
``events.py:sse_format``), which learned this the hard way: reading the work
with ``asyncio.wait_for(...)`` cancels what it waits on when the wait times out,
so a quiet stretch longer than the heartbeat (a slow model call) killed the
answer mid-call, ended the stream with no terminal event, and left the model
call running and billed in a worker thread.

Here the work runs as its own task and feeds a queue. Only the read of the
queue is timed: a timeout there sends a keep-alive and waits again, and the
work never notices. The stream always ends with exactly one terminal event:
the work's own ``done``, or an ``error`` when it failed, ended without one, or
ran past the overall deadline. When the client goes away (Starlette cancels the
response) or the deadline passes, the work task is cancelled.

Every frame's data carries ``seq`` (1, 2, 3 ... in wire order) and whatever
``stamp`` holds (the search id), so a client can tell frames of one stream from
another's and notice a gap.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, Mapping, Optional

logger = logging.getLogger(__name__)

SSE_HEARTBEAT_FRAME = ": keep-alive\n\n"

#: Headers every SSE response needs: no caching anywhere, and no buffering in
#: nginx (``X-Accel-Buffering``) even if someone turns proxy buffering back on.
SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}

TERMINAL_EVENTS = frozenset({"done", "error"})


@dataclass
class StreamEvent:
    """One frame: ``name`` is the SSE event name, ``data`` must be JSON-serialisable."""

    name: str
    data: Dict[str, Any] = field(default_factory=dict)

    @property
    def is_terminal(self) -> bool:
        return self.name in TERMINAL_EVENTS


def sse_format(event: StreamEvent) -> str:
    """One SSE frame: ``event: <name>\\ndata: <json>\\n\\n`` (UTF-8, ``\\n`` line ends)."""
    payload = json.dumps(event.data, ensure_ascii=False, default=str)
    return f"event: {event.name}\ndata: {payload}\n\n"


Emit = Callable[[StreamEvent], None]

_END = object()


class _Failure:
    __slots__ = ("exc",)

    def __init__(self, exc: BaseException):
        self.exc = exc


async def sse_frames(
    run: Callable[[Emit], Awaitable[None]],
    *,
    heartbeat_seconds: float,
    deadline_seconds: Optional[float],
    on_error: Callable[[BaseException], StreamEvent],
    on_timeout: Callable[[], StreamEvent],
    on_incomplete: Callable[[], StreamEvent],
    stamp: Optional[Mapping[str, Any]] = None,
    name: str = "sse-stream",
) -> AsyncIterator[str]:
    """SSE frames for one run: its events, keep-alives, exactly one terminal event.

    ``run(emit)`` does the work and calls ``emit`` (never blocks, never raises)
    for each event, ending with a terminal one. An exception it raises becomes
    ``on_error(exc)``; ending without a terminal event becomes
    ``on_incomplete()``; running past ``deadline_seconds`` becomes
    ``on_timeout()`` and the run is cancelled.
    """
    queue: "asyncio.Queue[Any]" = asyncio.Queue()
    base = dict(stamp or {})
    seq = 0

    def frame(event: StreamEvent) -> str:
        nonlocal seq
        seq += 1
        return sse_format(StreamEvent(event.name, {"seq": seq, **base, **event.data}))

    async def produce() -> None:
        try:
            await run(queue.put_nowait)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - reported as an event
            queue.put_nowait(_Failure(exc))
        finally:
            # The queue is unbounded: nothing here waits on the reader.
            queue.put_nowait(_END)

    producer = asyncio.ensure_future(produce())
    started = time.monotonic()
    heartbeat = max(float(heartbeat_seconds), 0.01)

    try:
        while True:
            wait = heartbeat
            if deadline_seconds:
                remaining = deadline_seconds - (time.monotonic() - started)
                if remaining <= 0:
                    logger.warning(
                        "%s deadline of %.0fs passed; cancelling the run", name, deadline_seconds
                    )
                    event = on_timeout()
                    producer.cancel()
                    yield frame(event)
                    return
                wait = min(wait, remaining)
            try:
                # Cancelling a Queue.get on timeout is safe: it is only the read
                # that is abandoned, never the run.
                item = await asyncio.wait_for(queue.get(), timeout=wait)
            except asyncio.TimeoutError:
                if deadline_seconds and time.monotonic() - started >= deadline_seconds:
                    continue  # the deadline branch above reports it
                yield SSE_HEARTBEAT_FRAME
                continue

            if item is _END:
                logger.error("%s ended without a terminal event", name)
                yield frame(on_incomplete())
                return
            if isinstance(item, _Failure):
                yield frame(on_error(item.exc))
                return
            yield frame(item)
            if item.is_terminal:
                return
    finally:
        # Client disconnect (this generator cancelled or closed), deadline, or
        # a normal end: a run still going has nobody to answer.
        if not producer.done():
            producer.cancel()
            logger.info("%s cancelled its run (client gone or stream over)", name)
