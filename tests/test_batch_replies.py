"""What a batch does with answers that are out of order, missing or malformed."""

from __future__ import annotations

from typing import Any

import pytest

import jrpcx
from tests.test_reply_checks import AsyncReplies, Replies, ok


def answers(*indexes: int) -> Any:
    """Answer the calls at these places, in this order, with their method."""
    return lambda batch: [ok(batch[i], result=batch[i]["method"]) for i in indexes]


def run(reply: Any, **options: Any) -> jrpcx.BatchResult:
    client = jrpcx.Client("http://test", transport=Replies(reply), **options)
    with client.batch() as batch:
        batch.first()
        batch.second()
        batch.third()
    return batch.results


async def run_async(reply: Any, **options: Any) -> jrpcx.BatchResult:
    client = jrpcx.AsyncClient("http://test", transport=AsyncReplies(reply), **options)
    async with client.batch() as batch:
        batch.first()
        batch.second()
        batch.third()
    return batch.results


def test_values_are_in_the_order_of_the_calls() -> None:
    assert run(answers(2, 0, 1)).values() == ["first", "second", "third"]


@pytest.mark.asyncio
async def test_values_are_in_the_order_of_the_calls_async() -> None:
    results = await run_async(answers(2, 0, 1))
    assert results.values() == ["first", "second", "third"]


def test_missing_answer_is_named_and_values_raises() -> None:
    results = run(answers(2, 0))
    assert results.missing == [2]
    assert results.has_errors
    assert [r.result for r in results.successes] == ["first", "third"]
    with pytest.raises(jrpcx.InvalidResponseError, match="2"):
        results.values()


@pytest.mark.parametrize("reply", [b"[]", b"", b" "])
def test_empty_reply_to_calls_is_not_an_empty_batch(reply: bytes) -> None:
    class Empty(jrpcx.BaseTransport):
        def handle_request(self, request: bytes) -> bytes:
            return reply

    client = jrpcx.Client("http://test", transport=Empty())
    with client.batch() as batch:
        batch.first()
    assert batch.results.missing == [1]
    with pytest.raises(jrpcx.InvalidResponseError):
        batch.results.values()


@pytest.mark.parametrize(
    "bad",
    [{"jsonrpc": "2.0", "id": 2}, {"jsonrpc": "2.0", "id": 2, "error": {}}, "no", None],
)
def test_malformed_answer_keeps_the_good_ones(bad: Any) -> None:
    results = run(lambda batch: [ok(batch[0], result=1), bad, ok(batch[2], result=3)])
    assert [r.result for r in results.successes] == [1, 3]
    assert results.missing == [2]


def test_answer_that_nobody_asked_for_is_left_out() -> None:
    extra = {"jsonrpc": "2.0", "id": 99, "result": "not yours"}
    results = run(lambda batch: [extra, *answers(0, 1, 2)(batch)])
    assert results.values() == ["first", "second", "third"]


def test_error_without_an_id_in_a_batch_is_kept() -> None:
    error = {"code": -32600, "message": "cannot read it"}
    lost = {"jsonrpc": "2.0", "id": None, "error": error}
    results = run(lambda batch: [lost, *answers(0, 1)(batch)])
    assert len(results.errors) == 1
    with pytest.raises(jrpcx.InvalidRequestError, match="cannot read it"):
        results.values()


def test_batch_refused_as_a_whole_raises_the_error_of_the_server() -> None:
    error = {"code": -32600, "message": "batches are not allowed"}
    with pytest.raises(jrpcx.InvalidRequestError, match="batches are not allowed"):
        run(lambda batch: {"jsonrpc": "2.0", "id": None, "error": error})


@pytest.mark.asyncio
async def test_batch_refused_as_a_whole_async() -> None:
    error = {"code": -32600, "message": "batches are not allowed"}
    with pytest.raises(jrpcx.InvalidRequestError, match="batches are not allowed"):
        await run_async(lambda batch: {"jsonrpc": "2.0", "id": None, "error": error})
