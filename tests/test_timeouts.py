"""Limits on time have to stop a call that takes longer."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

import jrpcx
from jrpcx.middleware import FixedBackoff, retry


def test_limit_of_the_client(rpc_url: str) -> None:
    with (
        jrpcx.Client(rpc_url, timeout=0.05) as client,
        pytest.raises(jrpcx.TimeoutError),
    ):
        client.slow(0.3)


def test_limit_of_one_call(rpc_url: str) -> None:
    with jrpcx.Client(rpc_url) as client, pytest.raises(jrpcx.TimeoutError):
        client.call("slow", [0.3], timeout=0.05)


@pytest.mark.asyncio
async def test_limit_of_one_call_async(rpc_url: str) -> None:
    async with jrpcx.AsyncClient(rpc_url) as client:
        with pytest.raises(jrpcx.TimeoutError):
            await client.call("slow", [0.3], timeout=0.05)


@pytest.mark.parametrize("longer", [5.0, jrpcx.Timeout(read=5.0), None])
def test_one_call_may_take_longer_than_the_client_allows(
    rpc_url: str, longer: Any
) -> None:
    with jrpcx.Client(rpc_url, timeout=0.05) as client:
        assert client.call("slow", [0.3], timeout=longer) == "ok"


def test_limit_of_one_call_holds_behind_middleware(rpc_url: str) -> None:
    tries: list[str] = []

    def count(request: Any, call_next: Any) -> Any:
        tries.append(request.method)
        return call_next(request)

    again = retry(max_retries=1, backoff=FixedBackoff(0.0))
    with (
        jrpcx.Client(rpc_url, middleware=[again, count]) as client,
        pytest.raises(jrpcx.TimeoutError),
    ):
        client.call("slow", [0.3], timeout=0.05)
    assert tries == ["slow", "slow"]


@pytest.mark.parametrize("client_class", [jrpcx.Client, jrpcx.AsyncClient])
def test_each_of_the_four_limits_reaches_http(client_class: Any) -> None:
    limits = jrpcx.Timeout(connect=1, read=60, write=3, pool=4)
    client = client_class("http://test", timeout=limits)
    http = client._get_transport()._client
    assert http.timeout == httpx.Timeout(connect=1, read=60, write=3, pool=4)


def test_transport_without_limits_says_so() -> None:
    class Plain(jrpcx.BaseTransport):
        def handle_request(self, request: bytes) -> bytes:
            raise AssertionError("the limit would be ignored")

    client = jrpcx.Client("http://test", transport=Plain())
    with pytest.raises(TypeError, match="Plain"):
        client.call("anything", timeout=1.0)


def test_mock_transport_takes_a_limit_and_never_waits() -> None:
    transport = jrpcx.MockTransport(lambda r: jrpcx.Response(id=r.id, result=1))
    client = jrpcx.Client("http://test", transport=transport)
    assert client.call("anything", timeout=1.0) == 1


CLIENTS = [jrpcx.Client, jrpcx.AsyncClient]
TRANSPORTS = [jrpcx.HTTPTransport, jrpcx.AsyncHTTPTransport]


@pytest.mark.parametrize("client_class", CLIENTS)
def test_client_without_a_limit_stops_after_30_seconds(client_class: Any) -> None:
    http = client_class("http://test")._get_transport()._client
    assert http.timeout == httpx.Timeout(30.0)


@pytest.mark.parametrize("transport_class", TRANSPORTS)
def test_transport_without_a_limit_stops_after_30_seconds(transport_class: Any) -> None:
    assert transport_class("http://test")._client.timeout == httpx.Timeout(30.0)


@pytest.mark.parametrize("client_class", CLIENTS)
def test_none_waits_without_limit(client_class: Any) -> None:
    http = client_class("http://test", timeout=None)._get_transport()._client
    assert http.timeout == httpx.Timeout(None)


def test_limit_that_is_left_out_of_timeout_is_no_limit() -> None:
    limits = jrpcx.Timeout(connect=5)
    http = jrpcx.HTTPTransport("http://test", timeout=limits)._client
    assert http.timeout == httpx.Timeout(connect=5, read=None, write=None, pool=None)


def test_http_client_of_ones_own_keeps_its_limit() -> None:
    own = httpx.Client(timeout=7.0)
    transport = jrpcx.HTTPTransport("http://test", client=own)
    assert transport._client.timeout == httpx.Timeout(7.0)
