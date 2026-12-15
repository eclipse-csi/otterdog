#  *******************************************************************************
#  Copyright (c) 2026 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

import asyncio
import socket
from unittest.mock import Mock

import pytest
from redis import exceptions as redis_exceptions
from redis.asyncio import from_url

from otterdog import webapp
from otterdog.webapp import redis_connection_options

# how the server handles a PING
_ANSWER = "answer"
_DROP = "drop"
_IGNORE = "ignore"
_GO_DOWN = "go down"


class _RedisServer:
    """
    Answers the handshake of the client, and the n-th PING as given by its n-th action, the last one repeated:
    answers it, closes the connection without answering it, never answers it, or closes the connection and
    stops listening, as Redis going down.
    """

    def __init__(self, port: int, actions: list[str]) -> None:
        self.port = port
        self.connections = 0
        self.pings = 0
        self._actions = actions
        self._servers: list[asyncio.Server] = []
        self._writers: list[asyncio.StreamWriter] = []

    async def start(self) -> None:
        self._servers.append(await asyncio.start_server(self._handle, "127.0.0.1", self.port, reuse_address=True))

    async def stop(self) -> None:
        for writer in self._writers:
            writer.close()
        for server in self._servers:
            server.close()
            await server.wait_closed()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        self._writers.append(writer)
        try:
            while (command := await _read_command(reader)) is not None:
                if command[0].upper() != b"PING":
                    writer.write(b"+OK\r\n")
                else:
                    action = self._actions[min(self.pings, len(self._actions) - 1)]
                    self.pings += 1
                    if action == _GO_DOWN:
                        self._servers[-1].close()
                    if action in (_DROP, _GO_DOWN):
                        return
                    if action == _ANSWER:
                        writer.write(b"+PONG\r\n")

                await writer.drain()
        except ConnectionError:
            pass
        finally:
            writer.close()


async def _read_command(reader: asyncio.StreamReader) -> list[bytes] | None:
    """Reads a command sent by the client, an array of bulk strings, None once the connection is closed."""
    line = await reader.readline()
    if not line:
        return None

    arguments = []
    for _ in range(int(line[1:])):
        length = int((await reader.readline())[1:])
        arguments.append((await reader.readexactly(length + 2))[:-2])
    return arguments


def _free_port() -> int:
    """A port nothing listens on, a connection to it is refused."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def backoffs(monkeypatch) -> list[float]:
    """The delays the client waits before retrying, without waiting for them."""
    delays: list[float] = []

    async def sleep(delay: float) -> None:
        delays.append(delay)
        await asyncio.sleep(0)

    monkeypatch.setattr("redis.asyncio.retry.sleep", sleep)
    return delays


@pytest.fixture
async def server():
    servers: list[_RedisServer] = []

    async def create(actions: list[str], started: bool = True) -> _RedisServer:
        redis_server = _RedisServer(_free_port(), actions)
        if started:
            await redis_server.start()
        servers.append(redis_server)
        return redis_server

    yield create

    for redis_server in servers:
        await redis_server.stop()


async def _ping(redis_server: _RedisServer, times: int = 1) -> None:
    client = from_url(f"redis://127.0.0.1:{redis_server.port}", **redis_connection_options())
    try:
        # a client that waits for an answer forever fails the test instead of blocking it
        async with asyncio.timeout(10):
            for _ in range(times):
                assert await client.ping()
    finally:
        await client.aclose()


def test_the_app_connects_to_redis_with_the_options(monkeypatch):
    from otterdog.webapp.config import TestingConfig

    init_app = Mock()
    monkeypatch.setattr(webapp.redis_handler, "init_app", init_app)

    app = webapp.create_app(TestingConfig)

    init_app.assert_called_once()
    assert init_app.call_args.args == (app,)
    assert init_app.call_args.kwargs.keys() == redis_connection_options().keys()


def test_a_connection_is_given_as_long_as_a_command():
    """
    The event loop measures the timeouts, and the evaluation of a large configuration blocks it for seconds: a
    connection given less time than a command would fail although Redis answers.
    """
    options = redis_connection_options()

    assert options["socket_connect_timeout"] >= options["socket_timeout"]


async def test_command_is_retried_once_its_connection_dropped(server, backoffs):
    # the connection the client keeps is dropped, e.g. the node of Redis went down
    redis_server = await server([_ANSWER, _DROP, _ANSWER])

    await _ping(redis_server, times=2)

    assert redis_server.connections == 2
    assert backoffs == [0.5]


async def test_command_is_retried_until_redis_is_back(server, backoffs, monkeypatch):
    # Redis goes down while the command runs, and is back before the second retry
    redis_server = await server([_ANSWER, _GO_DOWN, _ANSWER])

    async def restart_before_second_retry(delay: float) -> None:
        backoffs.append(delay)
        if len(backoffs) == 2:
            await redis_server.start()

    monkeypatch.setattr("redis.asyncio.retry.sleep", restart_before_second_retry)
    await _ping(redis_server, times=2)

    assert redis_server.connections == 2
    assert backoffs == [0.5, 1.0]


async def test_connecting_to_an_unreachable_redis_fails_at_once(server, backoffs):
    """The pool connects while holding its lock, the commands would otherwise queue behind each other's retries."""
    redis_server = await server([_ANSWER], started=False)

    with pytest.raises(redis_exceptions.ConnectionError):
        await _ping(redis_server)

    assert backoffs == []


async def test_connecting_to_a_redis_that_does_not_answer_times_out(server, backoffs, monkeypatch):
    """A node that went away without refusing connections: the command does not wait until TCP gives up."""
    monkeypatch.setattr(webapp, "_REDIS_CONNECT_TIMEOUT_IN_SECONDS", 0.05)
    redis_server = await server([_ANSWER], started=False)

    async def never_connected(*args, **kwargs):
        await asyncio.Event().wait()

    monkeypatch.setattr(asyncio, "open_connection", never_connected)

    # well before a command would time out
    async with asyncio.timeout(1):
        with pytest.raises(redis_exceptions.TimeoutError, match="Timeout connecting to server"):
            await _ping(redis_server)

    assert backoffs == []


async def test_command_without_answer_times_out_once_retried(server, backoffs, monkeypatch):
    monkeypatch.setattr(webapp, "_REDIS_COMMAND_TIMEOUT_IN_SECONDS", 0.05)
    redis_server = await server([_IGNORE])

    with pytest.raises(redis_exceptions.TimeoutError):
        await _ping(redis_server)

    assert redis_server.pings == 4
    assert backoffs == [0.5, 1.0, 2.0]
