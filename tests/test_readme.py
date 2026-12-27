"""Runs every Python example of the README against a server that answers them."""

from __future__ import annotations

import ast
import asyncio
import inspect
import json
import pathlib
import re
from collections.abc import Callable
from typing import Any

import httpx
import pytest

import jrpcx

README = (pathlib.Path(__file__).parent.parent / "README.md").read_text()
EXAMPLES = re.findall(r"^### (.*?)$|^```python\n(.*?)^```", README, re.M | re.S)

RESULTS: dict[str, Callable[..., Any]] = {
    "add": lambda a, b: a + b,
    "subtract": lambda a, b: a - b,
    "tools/call": lambda **params: {"content": params["name"], "is_error": False},
}


def answer(request: dict[str, Any]) -> dict[str, Any]:
    method, params = request["method"], request.get("params") or []
    reply: dict[str, Any] = {"jsonrpc": "2.0", "id": request["id"]}
    if method == "nonexistent_method":
        return reply | {"error": {"code": -32601, "message": "no such method"}}
    if method == "withdraw":
        return reply | {"error": {"code": -32001, "message": "no", "data": "too much"}}
    result = RESULTS.get(method, lambda *a, **k: "ok")
    if isinstance(params, dict):
        return reply | {"result": result(**params)}
    return reply | {"result": result(*params)}


def serve(request: httpx.Request) -> httpx.Response:
    got = json.loads(request.content)
    if isinstance(got, list):
        return httpx.Response(200, json=[answer(r) for r in got if "id" in r])
    return httpx.Response(200, json=answer(got)) if "id" in got else httpx.Response(204)


def named_examples() -> list[Any]:
    found, heading = [], "Quick Start"
    for title, code in EXAMPLES:
        heading = title or heading
        if code:
            found.append(pytest.param(code, id=f"{heading} {len(found)}"))
    return found


def run(code: str, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Run an example, with the names that it takes for granted."""
    for name in ("Client", "AsyncClient"):
        real = getattr(httpx, name)
        monkeypatch.setattr(
            httpx,
            name,
            lambda real=real, **options: real(
                transport=httpx.MockTransport(serve), **options
            ),
        )

    def middleware(request: Any, call_next: Any) -> Any:
        return call_next(request)

    names: dict[str, Any] = {
        "jrpcx": jrpcx,
        "client": jrpcx.Client("http://test"),
        "auth_middleware": middleware,
        "timing_middleware": middleware,
        "cache_middleware": middleware,
    }
    flags = ast.PyCF_ALLOW_TOP_LEVEL_AWAIT
    done = eval(compile(code, "README.md", "exec", flags=flags), names)
    if inspect.isawaitable(done):

        async def wait() -> None:
            await done

        asyncio.run(wait())
    return names


@pytest.mark.parametrize("code", named_examples())
def test_example_runs(code: str, monkeypatch: pytest.MonkeyPatch) -> None:
    run(code, monkeypatch)


def example(part: str) -> str:
    return next(code for _, code in EXAMPLES if part in code)


def test_batch_example_prints_what_it_says(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(example("batch.results.successes"), monkeypatch)
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "[3, 5]"
    assert "result=3" in lines[-1]


def test_typed_result_example_prints_text(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(example("class ToolResult"), monkeypatch)
    assert capsys.readouterr().out == "search\n"


def test_configuration_example_sends_its_token(monkeypatch: pytest.MonkeyPatch) -> None:
    client = run(example("Bearer token"), monkeypatch)["client"]
    http = client._sync_transport._client
    request = http.build_request("POST", "http://test")
    sent = next(http.auth.auth_flow(request)) if http.auth else request
    assert sent.headers["Authorization"] == "Bearer token"


def test_names_in_the_tables_exist() -> None:
    import jrpcx.middleware
    for name in re.findall(r"^\| `jrpcx\.([\w.]+)", README, re.M):
        found: Any = jrpcx
        for part in name.split("."):
            assert hasattr(found, part), f"jrpcx.{name} does not exist"
            found = getattr(found, part)
