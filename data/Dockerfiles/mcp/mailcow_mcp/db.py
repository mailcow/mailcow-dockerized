"""MySQL access of mcp-mailcow (unix socket, mailcow DB user). Blocking: call through anyio.to_thread."""

from __future__ import annotations

import contextlib
from typing import Any, Iterator

import pymysql
import pymysql.cursors

from .config import Config


class Database:
    def __init__(self, config: Config):
        self._config = config

    @contextlib.contextmanager
    def connect(self) -> Iterator[pymysql.connections.Connection]:
        conn = pymysql.connect(
            unix_socket=self._config.db_socket,
            user=self._config.db_user,
            password=self._config.db_pass,
            database=self._config.db_name,
            charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor,
            autocommit=True,
            connect_timeout=5,
            read_timeout=15,
            write_timeout=15,
        )
        try:
            yield conn
        finally:
            conn.close()

    def fetch_one(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        with self.connect() as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchone()

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        with self.connect() as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall())

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> int:
        with self.connect() as conn, conn.cursor() as cur:
            return cur.execute(sql, params)
