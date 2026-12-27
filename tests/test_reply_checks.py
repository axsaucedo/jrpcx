"""A reply that is wrong or incomplete is an error, and never a result."""

from __future__ import annotations

import json
from typing import Any

import pytest

import jrpcx


class Replies(jrpcx.BaseTransport):
    """Answers each request with what `reply` makes of it."""

    def __init__(self, reply: Any) -> None:
        self._reply = reply

    def handle_request(self, request: bytes) -> bytes:
        return json.dumps(self._reply(json.loads(request))).encode()


class AsyncReplies(jrpcx.AsyncBaseTransport):
    def __init__(self, reply: Any) -> None:
        self._reply = reply

    async def handle_async_request(self, request: bytes) -> bytes:
        return json.dumps(self._reply(json.loads(request))).encode()


def ok(request: dict[str, Any], **fields: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request["id"], **fields}


WRONG = {
    "another call's id": lambda r: {"jsonrpc": "2.0", "id": 99, "result": 1},
    "no id": lambda r: {"jsonrpc": "2.0", "result": 1},
    "neither result nor error": lambda r: ok(r),
    "error without a code": lambda r: ok(r, error={"message": "no"}),
    "error without a message": lambda r: ok(r, error={"code": -32000}),
    "error with a code that is text": lambda r: ok(
        r, error={"code": "x", "message": "no"}
    ),
    "error that is text": lambda r: ok(r, error="no"),
    "error that is null, and no result": lambda r: ok(r, error=None),
}


@pytest.mark.parametrize("reply", WRONG.values(), ids=WRONG.keys())
def test_wrong_reply_raises(reply: Any) -> None:
    client = jrpcx.Client("http://test", transport=Replies(reply))
    with pytest.raises(jrpcx.InvalidResponseError):
        client.call("anything")


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", WRONG.values(), ids=WRONG.keys())
async def test_wrong_reply_raises_async(reply: Any) -> None:
    client = jrpcx.AsyncClient("http://test", transport=AsyncReplies(reply))
    with pytest.raises(jrpcx.InvalidResponseError):
        await client.call("anything")


def test_null_error_beside_a_result_is_a_result() -> None:
    # The specification forbids it, some servers send it, and it says nothing wrong.
    transport = Replies(lambda r: ok(r, result=5, error=None))
    client = jrpcx.Client("http://test", transport=transport)
    assert client.call("anything") == 5


def test_error_without_an_id_is_raised_as_that_error() -> None:
    # A server that could not read the request cannot know its id.
    error = {"code": -32700, "message": "cannot read it"}
    reply = {"jsonrpc": "2.0", "id": None, "error": error}
    client = jrpcx.Client("http://test", transport=Replies(lambda r: reply))
    with pytest.raises(jrpcx.ParseError, match="cannot read it"):
        client.call("anything")
