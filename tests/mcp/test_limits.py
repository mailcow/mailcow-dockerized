"""Limits per mailbox: one user must not keep mcp-mailcow from the others."""

from __future__ import annotations

import anyio
import pytest

from mailcow_mcp import limits as limits_mod
from mailcow_mcp.limits import MAX_CALLS_PER_MINUTE, MAX_FULL_MESSAGES, MAX_PARALLEL_CALLS, MAX_WAITING_CALLS, Limits
from mailcow_mcp.message import MailboxError


async def busy(limits: Limits, mailbox: str, running: list[str], full: bool = False) -> None:
    async with limits.call(mailbox):
        if full:
            async with limits.full_message(mailbox):
                running.append(mailbox)
                await anyio.sleep_forever()
        running.append(mailbox)
        await anyio.sleep_forever()


def test_calls_per_minute():
    now = [0.0]
    limits = Limits(lambda: now[0])

    async def main() -> None:
        async def call(mailbox: str) -> None:
            async with limits.call(mailbox):
                pass
        for _ in range(MAX_CALLS_PER_MINUTE):
            await call("alice@example.org")
        with pytest.raises(MailboxError, match="calls a minute"):
            await call("alice@example.org")
        await call("bob@example.org")
        now[0] = 60.0
        await call("alice@example.org")
        now[0] = 120.0
        await call("carol@example.org")
        assert list(limits._mailboxes) == ["carol@example.org"]  # idle ones are forgotten
    anyio.run(main)


def test_parallel_calls_of_a_mailbox_wait_and_others_run():
    async def main() -> None:
        limits, running = Limits(), []
        async with anyio.create_task_group() as tasks:
            for _ in range(MAX_PARALLEL_CALLS + 3):
                tasks.start_soon(busy, limits, "alice@example.org", running)
            tasks.start_soon(busy, limits, "bob@example.org", running)
            await anyio.wait_all_tasks_blocked()
            assert sorted(running) == ["alice@example.org"] * MAX_PARALLEL_CALLS + ["bob@example.org"]
            tasks.cancel_scope.cancel()
        with anyio.fail_after(1):  # everything was given back
            async with limits.call("alice@example.org"), limits.full_message("alice@example.org"):
                pass
    anyio.run(main)


def test_a_mailbox_never_holds_all_full_messages():
    async def main() -> None:
        limits, running = Limits(), []
        async with anyio.create_task_group() as tasks:
            for mailbox in ("alice", "alice", "alice", "bob", "carol"):
                tasks.start_soon(busy, limits, mailbox, running, True)
                await anyio.wait_all_tasks_blocked()
            assert running == ["alice", "bob"] and len(running) == MAX_FULL_MESSAGES
            tasks.cancel_scope.cancel()
    anyio.run(main)


def test_only_some_calls_may_wait():
    async def main() -> None:
        limits, running = Limits(), []
        async with anyio.create_task_group() as tasks:
            for _ in range(MAX_PARALLEL_CALLS + MAX_WAITING_CALLS):
                tasks.start_soon(busy, limits, "alice", running)
            await anyio.wait_all_tasks_blocked()
            with pytest.raises(MailboxError, match="same time"):
                async with limits.call("alice"):
                    pass
            async with limits.call("bob"):
                pass
            tasks.cancel_scope.cancel()
        async with limits.call("alice"):
            pass
    anyio.run(main)


def test_waiting_ends(monkeypatch):
    monkeypatch.setattr(limits_mod, "MAX_WAIT", 0.05)

    async def main() -> None:
        limits, running = Limits(), []
        async with anyio.create_task_group() as tasks:
            for _ in range(MAX_PARALLEL_CALLS):
                tasks.start_soon(busy, limits, "alice", running)
            await anyio.wait_all_tasks_blocked()
            with pytest.raises(MailboxError, match="busy"):
                async with limits.call("alice"):
                    pass
            tasks.cancel_scope.cancel()
    anyio.run(main)
