"""Tests for logging helpers."""

from __future__ import annotations

import contextlib
import logging
from typing import Any

import pytest

import jrpcx
from jrpcx._logging import log_request, log_response
from jrpcx._models import ErrorData, Request, Response
from jrpcx._transports._mock import MockTransport


def _echo_handler(req: Request) -> Response:
    return Response(id=req.id, result=req.params)


class TestLogRequest:
    def test_logs_method_and_params(self, caplog: logging.LogRecord) -> None:  # type: ignore[override]
        transport = MockTransport(_echo_handler)
        logger = logging.getLogger("test.jrpcx.request")
        with caplog.at_level(logging.DEBUG, logger="test.jrpcx.request"):
            client = jrpcx.Client(
                "http://test",
                transport=transport,
                event_hooks={"request": [log_request(logger)]},
            )
            client.echo("hello")
            client.close()
        assert any("echo" in r.message for r in caplog.records)

    def test_custom_level(self, caplog: logging.LogRecord) -> None:  # type: ignore[override]
        transport = MockTransport(_echo_handler)
        logger = logging.getLogger("test.jrpcx.level")
        with caplog.at_level(logging.INFO, logger="test.jrpcx.level"):
            client = jrpcx.Client(
                "http://test",
                transport=transport,
                event_hooks={"request": [log_request(logger, level=logging.INFO)]},
            )
            client.echo("test")
            client.close()
        assert any(r.levelno == logging.INFO for r in caplog.records)


class TestLogResponse:
    def test_logs_success(self, caplog: logging.LogRecord) -> None:  # type: ignore[override]
        transport = MockTransport(_echo_handler)
        logger = logging.getLogger("test.jrpcx.response")
        with caplog.at_level(logging.DEBUG, logger="test.jrpcx.response"):
            client = jrpcx.Client(
                "http://test",
                transport=transport,
                event_hooks={"response": [log_response(logger)]},
            )
            client.echo("hello")
            client.close()
        assert any("result" in r.message for r in caplog.records)

    def test_logs_error(self, caplog: logging.LogRecord) -> None:  # type: ignore[override]
        def error_handler(req: Request) -> Response:
            return Response(
                id=req.id,
                error=ErrorData(code=-32601, message="Not found"),
            )

        transport = MockTransport(error_handler)
        logger = logging.getLogger("test.jrpcx.error")
        with caplog.at_level(logging.DEBUG, logger="test.jrpcx.error"):
            client = jrpcx.Client(
                "http://test",
                transport=transport,
                event_hooks={"response": [log_response(logger)]},
            )
            with contextlib.suppress(jrpcx.MethodNotFoundError):
                client.echo("test")
            client.close()
        assert any("error" in r.message.lower() for r in caplog.records)


class TestLogIntegration:
    def test_both_hooks_with_real_server(
        self, rpc_url: str, caplog: logging.LogRecord  # type: ignore[override]
    ) -> None:
        logger = logging.getLogger("test.jrpcx.integration")
        with (
            caplog.at_level(logging.DEBUG, logger="test.jrpcx.integration"),
            jrpcx.Client(
                rpc_url,
                event_hooks={
                    "request": [log_request(logger)],
                    "response": [log_response(logger)],
                },
            ) as client,
        ):
            client.add(1, 2)
        request_logs = [r for r in caplog.records if "request" in r.message.lower()]
        response_logs = [r for r in caplog.records if "result" in r.message.lower()]
        assert len(request_logs) >= 1
        assert len(response_logs) >= 1


class TestWhatStaysOutOfTheLog:
    def _log(
        self, caplog: pytest.LogCaptureFixture, result: Any, params: Any = None
    ) -> list[str]:
        logger = logging.getLogger("test.jrpcx.safe")

        def handler(req: Request) -> Response:
            if isinstance(result, ErrorData):
                return Response(id=req.id, error=result)
            return Response(id=req.id, result=result)

        client = jrpcx.Client(
            "http://test",
            transport=MockTransport(handler),
            event_hooks={
                "request": [log_request(logger)],
                "response": [log_response(logger)],
            },
        )
        with (
            caplog.at_level(logging.DEBUG, logger=logger.name),
            contextlib.suppress(jrpcx.ServerError),
        ):
            client.call("login", params)
        return [r.getMessage() for r in caplog.records]

    def test_error_message_stays_on_one_short_line(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        message = "no\nINFO a line of the server's own\r\x1b[31m" + "x" * 500
        line = self._log(caplog, ErrorData(code=-32000, message=message))[-1]
        assert line.startswith("← JSON-RPC error [-32000]: no\\nINFO a line")
        assert line.isprintable()
        assert len(line) < 120

    def test_plain_error_message_is_not_changed(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        line = self._log(caplog, ErrorData(code=-32000, message="Straße 'x' fehlt"))[-1]
        assert line == "← JSON-RPC error [-32000]: Straße 'x' fehlt"

    @pytest.mark.parametrize(
        "name",
        ["password", "Password", "api_key", "apiKey", "access_token", "client-secret"],
    )
    def test_secrets_are_hidden(
        self, caplog: pytest.LogCaptureFixture, name: str
    ) -> None:
        params = {"user": "ann", "auth": [{name: "hunter2"}]}
        request, response = self._log(caplog, {name: "hunter2"}, params)
        assert "hunter2" not in request + response
        assert "ann" in request
        assert params == {"user": "ann", "auth": [{name: "hunter2"}]}

    def test_other_names_are_shown(self, caplog: pytest.LogCaptureFixture) -> None:
        request, _ = self._log(caplog, None, {"max_tokens": 5, "query": "secret"})
        assert "'max_tokens': 5" in request
        assert "'query': 'secret'" in request
