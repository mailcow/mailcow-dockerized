"""Limits per mailbox, so that no user of mcp-mailcow can keep it from the others.

All agents of a mailbox share them. Calls wait here, in the event loop: they hold no worker thread while they do.
"""

from __future__ import annotations

import contextlib
import logging
import time
from typing import AsyncIterator, Callable

import anyio

from .message import MailboxError

log = logging.getLogger(__name__)

# Of the whole server: connections at the same time, and the size of a request (the longest email that can be sent)
MAX_CONNECTIONS = 100
MAX_REQUEST_BYTES = 1048576
# Tool calls of one mailbox: per minute, at the same time, and how many more may wait for their turn
MAX_CALLS_PER_MINUTE = 120
MAX_PARALLEL_CALLS = 4
MAX_WAITING_CALLS = 16
# Full messages parsed at the same time: one can take 220 MB, the container has 768 MB. One per mailbox, so that a
# mailbox never holds all of them.
MAX_FULL_MESSAGES = 2
# Seconds a call waits for its turn
MAX_WAIT = 60


class _Usage:
    def __init__(self, now: float) -> None:
        self.window_start = now
        self.calls_in_window = 0
        self.active = 0
        self.calls = anyio.Semaphore(MAX_PARALLEL_CALLS)
        self.full_message = anyio.Semaphore(1)


@contextlib.asynccontextmanager
async def _turn(semaphore: anyio.Semaphore) -> AsyncIterator[None]:
    with anyio.move_on_after(MAX_WAIT) as scope:
        await semaphore.acquire()
    if scope.cancelled_caught:
        raise MailboxError("The server is busy with other calls, try again")
    try:
        yield
    finally:
        semaphore.release()


class Limits:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._mailboxes: dict[str, _Usage] = {}
        self._full_messages = anyio.Semaphore(MAX_FULL_MESSAGES)

    @contextlib.asynccontextmanager
    async def call(self, mailbox: str) -> AsyncIterator[None]:
        """One tool call. MailboxError if the mailbox had too many in this minute or its other calls take too long."""
        usage = self._count(mailbox)
        if usage.active >= MAX_PARALLEL_CALLS + MAX_WAITING_CALLS:
            raise MailboxError("Too many calls at the same time for this mailbox, wait for the others")
        usage.active += 1
        try:
            async with _turn(usage.calls):
                yield
        finally:
            usage.active -= 1

    @contextlib.asynccontextmanager
    async def full_message(self, mailbox: str) -> AsyncIterator[None]:
        """Within call(): reads a full message into memory"""
        async with _turn(self._mailboxes[mailbox].full_message), _turn(self._full_messages):
            yield

    def _count(self, mailbox: str) -> _Usage:
        now = self._clock()
        usage = self._mailboxes.get(mailbox)
        if usage is None:
            # Forget the mailboxes that are idle for a minute
            self._mailboxes = {name: other for name, other in self._mailboxes.items()
                               if other.active or now - other.window_start < 60}
            usage = self._mailboxes[mailbox] = _Usage(now)
        elif now - usage.window_start >= 60:
            usage.window_start, usage.calls_in_window = now, 0
        usage.calls_in_window += 1
        if usage.calls_in_window > MAX_CALLS_PER_MINUTE:
            if usage.calls_in_window == MAX_CALLS_PER_MINUTE + 1:  # once a minute
                log.warning("More than %d tool calls a minute for %s, refusing more", MAX_CALLS_PER_MINUTE, mailbox)
            raise MailboxError(f"More than {MAX_CALLS_PER_MINUTE} calls a minute for this mailbox, wait a minute")
        return usage
