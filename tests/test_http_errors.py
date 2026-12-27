"""Trouble with the network or with HTTP, tried against a real server."""

from __future__ import annotations

import socket

import pytest

import jrpcx
from jrpcx.middleware import FixedBackoff, retry

REFUSED = {
    "status": 400,
    "error": {"code": -32602, "message": "name is missing", "data": {"field": "name"}},
}


def test_error_of_the_server_behind_an_http_status(rpc_url: str) -> None:
    with (
        jrpcx.Client(rpc_url) as client,
        pytest.raises(jrpcx.InvalidParamsError, match="name is missing") as caught,
    ):
        client.call("http_error", REFUSED)
    assert caught.value.code == -32602
    assert caught.value.data == {"field": "name"}


@pytest.mark.asyncio
async def test_error_of_the_server_behind_an_http_status_async(rpc_url: str) -> None:
    async with jrpcx.AsyncClient(rpc_url) as client:
        with pytest.raises(jrpcx.InvalidParamsError, match="name is missing"):
            await client.call("http_error", REFUSED)


def test_retry_sees_the_code_behind_an_http_status(rpc_url: str) -> None:
    busy = {"status": 503, "error": {"code": -32000, "message": "busy"}}
    tries: list[jrpcx.Response] = []

    def watch(request: jrpcx.Request, call_next: jrpcx.MiddlewareHandler) -> object:
        tries.append(call_next(request))
        return tries[-1]

    again = retry(max_retries=2, backoff=FixedBackoff(0.0), retry_codes={-32000})
    with (
        jrpcx.Client(rpc_url, middleware=[again, watch]) as client,
        pytest.raises(jrpcx.ServerError, match="busy"),
    ):
        client.call("http_error", busy)
    assert len(tries) == 3


def test_batch_refused_with_an_http_status(rpc_url: str) -> None:
    with (
        jrpcx.Client(rpc_url) as client,
        pytest.raises(jrpcx.InvalidParamsError, match="name is missing"),
        client.batch() as batch,
    ):
        batch.call("http_error", REFUSED)


@pytest.mark.asyncio
async def test_batch_refused_with_an_http_status_async(rpc_url: str) -> None:
    async with jrpcx.AsyncClient(rpc_url) as client:
        with pytest.raises(jrpcx.InvalidParamsError, match="name is missing"):
            async with client.batch() as batch:
                batch.call("http_error", REFUSED)


def test_http_status_without_a_json_rpc_error(rpc_url: str) -> None:
    with (
        jrpcx.Client(rpc_url) as client,
        pytest.raises(jrpcx.HTTPStatusError) as caught,
    ):
        client.call("http_error", {"status": 502})
    assert caught.value.status_code == 502
    assert caught.value.body == b"<h1>sorry</h1>"


@pytest.mark.asyncio
async def test_http_status_without_a_json_rpc_error_async(rpc_url: str) -> None:
    async with jrpcx.AsyncClient(rpc_url) as client:
        with pytest.raises(jrpcx.HTTPStatusError) as caught:
            await client.call("http_error", {"status": 502})
    assert caught.value.status_code == 502


def test_notification_that_is_refused_still_raises(rpc_url: str) -> None:
    with jrpcx.Client(rpc_url) as client, pytest.raises(jrpcx.HTTPStatusError):
        client.notify.http_error(**REFUSED)


def closed_url() -> str:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{s.getsockname()[1]}"


def test_no_server_there() -> None:
    with (
        jrpcx.Client(closed_url()) as client,
        pytest.raises(jrpcx.ConnectionError),
    ):
        client.echo("hi")


@pytest.mark.asyncio
async def test_no_server_there_async() -> None:
    async with jrpcx.AsyncClient(closed_url()) as client:
        with pytest.raises(jrpcx.ConnectionError):
            await client.echo("hi")
