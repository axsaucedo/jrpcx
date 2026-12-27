"""What is set on the client holds in a batch too."""

from __future__ import annotations

import decimal
import json
import logging
from typing import Any

import pytest

import jrpcx
from tests.test_reply_checks import AsyncReplies, Replies, ok


class Encoder(json.JSONEncoder):
    def default(self, o: Any) -> Any:
        return str(o) if isinstance(o, decimal.Decimal) else super().default(o)


class Decoder(json.JSONDecoder):
    def __init__(self) -> None:
        super().__init__(parse_float=decimal.Decimal)


def echo(batch: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [ok(r, result=r.get("params")) for r in batch if "id" in r]


def test_encoder() -> None:
    client = jrpcx.Client("http://test", transport=Replies(echo), json_encoder=Encoder)
    with client.batch() as batch:
        batch.pay(decimal.Decimal("1.50"))
    assert batch.results.values() == [["1.50"]]


def test_decoder() -> None:
    client = jrpcx.Client("http://test", transport=Replies(echo), json_decoder=Decoder)
    with client.batch() as batch:
        batch.pay(1.5)
    assert batch.results.values() == [[decimal.Decimal("1.5")]]
    assert isinstance(batch.results.values()[0][0], decimal.Decimal)


@pytest.mark.asyncio
async def test_encoder_and_decoder_async() -> None:
    client = jrpcx.AsyncClient(
        "http://test",
        transport=AsyncReplies(echo),
        json_encoder=Encoder,
        json_decoder=Decoder,
    )
    async with client.batch() as batch:
        batch.pay(decimal.Decimal("1.50"), 2.5)
    assert batch.results.values() == [["1.50", decimal.Decimal("2.5")]]


def hooks(seen: list[Any]) -> dict[str, Any]:
    return {
        "request": [lambda method, params: seen.append((method, params))],
        "response": [lambda response: seen.append(response.result)],
        "error": [lambda error: seen.append(type(error))],
    }


def test_hooks_see_each_call_and_each_answer() -> None:
    seen: list[Any] = []
    client = jrpcx.Client(
        "http://test", transport=Replies(echo), event_hooks=hooks(seen)
    )
    with client.batch() as batch:
        batch.first(1)
        batch.notify.log("x")
        batch.second(2)
    assert seen == [("first", [1]), ("log", ["x"]), ("second", [2]), [1], [2]]


@pytest.mark.asyncio
async def test_hooks_async() -> None:
    seen: list[Any] = []
    client = jrpcx.AsyncClient(
        "http://test", transport=AsyncReplies(echo), event_hooks=hooks(seen)
    )
    async with client.batch() as batch:
        batch.first(1)
    assert seen == [("first", [1]), [1]]


def test_error_hook_sees_a_batch_that_fails() -> None:
    seen: list[Any] = []

    class Down(jrpcx.BaseTransport):
        def handle_request(self, request: bytes) -> bytes:
            raise jrpcx.ConnectionError("down")

    client = jrpcx.Client("http://test", transport=Down(), event_hooks=hooks(seen))
    with pytest.raises(jrpcx.ConnectionError), client.batch() as batch:
        batch.first()
    assert seen == [("first", None), jrpcx.ConnectionError]


def test_logging_helpers_see_a_batch(caplog: pytest.LogCaptureFixture) -> None:
    logger = logging.getLogger("test.jrpcx.batch")
    client = jrpcx.Client(
        "http://test",
        transport=Replies(echo),
        event_hooks={
            "request": [jrpcx.log_request(logger)],
            "response": [jrpcx.log_response(logger)],
        },
    )
    with caplog.at_level(logging.DEBUG, logger=logger.name), client.batch() as batch:
        batch.first(1)
    assert len(caplog.records) == 2
