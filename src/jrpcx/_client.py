"""JSON-RPC 2.0 client implementations."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from dataclasses import is_dataclass
from functools import partial
from typing import Any

import httpx

from jrpcx._batch import AsyncBatchCollector, BatchCollector
from jrpcx._config import Timeout, TimeoutTypes
from jrpcx._exceptions import HTTPStatusError, InvalidResponseError, ProtocolError
from jrpcx._id_generators import sequential
from jrpcx._middleware import (
    AsyncMiddleware,
    Middleware,
    build_async_middleware_chain,
    build_middleware_chain,
)
from jrpcx._models import Request, Response, error_reply
from jrpcx._transports import AsyncBaseTransport, BaseTransport
from jrpcx._transports._http import AsyncHTTPTransport, HTTPTransport
from jrpcx._types import (
    USE_CLIENT_DEFAULT,
    JSONParams,
    RequestID,
    _UseClientDefault,
)


class BaseJSONRPCClient:
    """Shared business logic for sync and async JSON-RPC clients."""

    _RESERVED_NAMES: frozenset[str] = frozenset(
        {"call", "close", "aclose", "send", "send_request", "notify", "batch"}
    )

    def __init__(
        self,
        url: str,
        *,
        transport: BaseTransport | AsyncBaseTransport | None = None,
        timeout: TimeoutTypes = None,
        headers: dict[str, str] | None = None,
        auth: httpx.Auth | tuple[str, str] | None = None,
        id_generator: Iterator[RequestID] | None = None,
        event_hooks: dict[
            str, list[Callable[..., Any]]
        ]
        | None = None,
        middleware: list[Any] | None = None,
        json_encoder: type[json.JSONEncoder] | None = None,
        json_decoder: type[json.JSONDecoder] | None = None,
    ) -> None:
        self._url = url
        self._transport = transport
        self._timeout = (
            Timeout(timeout)
            if isinstance(timeout, (int, float))
            else timeout
        )
        self._headers = headers
        self._auth = auth
        self._id_generator = id_generator or sequential()
        self._closed = False
        self._middleware_list = list(middleware) if middleware else []
        self._json_encoder = json_encoder
        self._json_decoder = json_decoder
        self._event_hooks: dict[str, list[Callable[..., Any]]] = {
            "request": [],
            "response": [],
            "error": [],
        }
        if event_hooks:
            for key, hooks in event_hooks.items():
                if key not in self._event_hooks:
                    raise ValueError(
                        f"Unknown event hook: {key!r}. "
                        f"Valid: {list(self._event_hooks)}"
                    )
                self._event_hooks[key] = list(hooks)

    def _fire_hooks(
        self, event: str, *args: Any
    ) -> None:
        for hook in self._event_hooks.get(event, []):
            hook(*args)

    @property
    def is_closed(self) -> bool:
        return self._closed

    def _next_id(self) -> RequestID:
        return next(self._id_generator)

    def _build_request_bytes(
        self,
        method: str,
        params: JSONParams = None,
    ) -> tuple[bytes, RequestID]:
        """Build a JSON-RPC request and return (bytes, id)."""
        request_id = self._next_id()
        payload: dict[str, Any] = {
            "jsonrpc": "2.0",
            "method": method,
            "id": request_id,
        }
        if params is not None:
            payload["params"] = params
        return json.dumps(payload, cls=self._json_encoder).encode(), request_id

    def _build_notification_bytes(
        self,
        method: str,
        params: JSONParams = None,
    ) -> bytes:
        """Build a JSON-RPC notification (no id, no response expected)."""
        payload: dict[str, Any] = {
            "jsonrpc": "2.0",
            "method": method,
        }
        if params is not None:
            payload["params"] = params
        return json.dumps(payload, cls=self._json_encoder).encode()

    def _parse_response(
        self, data: bytes, request_id: RequestID | None = None
    ) -> Response:
        """Parse the bytes of a response, which has to be for `request_id`."""
        try:
            parsed = json.loads(data, cls=self._json_decoder)
        except (json.JSONDecodeError, ValueError) as exc:
            raise ProtocolError(
                f"Invalid JSON in response: {exc}"
            ) from exc

        response = Response.from_dict(parsed)
        # A server that could not read the request reports that without an id.
        unread = response.is_error and response.id is None
        if request_id is not None and response.id != request_id and not unread:
            raise InvalidResponseError(
                f"The response is for {response.id!r}, not for {request_id!r}"
            )
        return response

    def _resolve_timeout(
        self,
        timeout: TimeoutTypes | _UseClientDefault,
    ) -> TimeoutTypes:
        """Resolve per-request timeout, falling back to client default."""
        if isinstance(timeout, _UseClientDefault):
            return self._timeout
        return timeout

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("Client has been closed")


# --- Proxy helpers ---


class _MethodProxy:
    """Proxy for `client.method_name(...)` calls."""

    def __init__(
        self,
        client: JSONRPCClient,
        name: str,
    ) -> None:
        self._client = client
        self._name = name

    def __getattr__(self, name: str) -> _MethodProxy:
        return _MethodProxy(
            self._client, f"{self._name}.{name}"
        )

    def __call__(
        self,
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        params = _resolve_params(args, kwargs)
        return self._client.call(self._name, params)


class _AsyncMethodProxy:
    """Proxy for `await client.method_name(...)` calls."""

    def __init__(
        self,
        client: AsyncJSONRPCClient,
        name: str,
    ) -> None:
        self._client = client
        self._name = name

    def __getattr__(self, name: str) -> _AsyncMethodProxy:
        return _AsyncMethodProxy(
            self._client, f"{self._name}.{name}"
        )

    def __call__(
        self,
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        params = _resolve_params(args, kwargs)
        return self._client.call(self._name, params)


def _resolve_params(
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
) -> JSONParams:
    """Convert positional/keyword arguments to JSON-RPC params."""
    if args and kwargs:
        raise TypeError(
            "Cannot mix positional and keyword arguments "
            "in JSON-RPC calls"
        )
    if kwargs:
        return kwargs
    if args:
        return list(args)
    return None


def _convert(result: Any, result_type: Callable[..., Any]) -> Any:
    """Turn a result into the type that the caller asked for."""
    validate = getattr(result_type, "model_validate", None)  # a Pydantic model
    if validate is not None:
        return validate(result)
    if is_dataclass(result_type) and isinstance(result, dict):
        return result_type(**result)
    return result_type(result)


# --- Notify proxies ---


class _NotifyProxy:
    """Proxy for `client.notify.method(...)` — sends notifications (no response)."""

    def __init__(
        self,
        client: JSONRPCClient,
        name: str | None = None,
    ) -> None:
        self._client = client
        self._name = name

    def __getattr__(self, name: str) -> _NotifyProxy:
        full_name = f"{self._name}.{name}" if self._name else name
        return _NotifyProxy(self._client, full_name)

    def __call__(
        self,
        *args: Any,
        **kwargs: Any,
    ) -> None:
        if self._name is None:
            raise TypeError(
                "Cannot call notify directly. "
                "Use client.notify.method_name(...)"
            )
        params = _resolve_params(args, kwargs)
        self._client._send_notification(self._name, params)


class _AsyncNotifyProxy:
    """Proxy for `await client.notify.method(...)` — sends async notifications."""

    def __init__(
        self,
        client: AsyncJSONRPCClient,
        name: str | None = None,
    ) -> None:
        self._client = client
        self._name = name

    def __getattr__(self, name: str) -> _AsyncNotifyProxy:
        full_name = f"{self._name}.{name}" if self._name else name
        return _AsyncNotifyProxy(self._client, full_name)

    def __call__(
        self,
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        if self._name is None:
            raise TypeError(
                "Cannot call notify directly. "
                "Use client.notify.method_name(...)"
            )
        params = _resolve_params(args, kwargs)
        return self._client._send_notification(self._name, params)


# --- Sync client ---


class JSONRPCClient(BaseJSONRPCClient):
    """Synchronous JSON-RPC 2.0 client with proxy-first API."""

    def __init__(
        self,
        url: str,
        *,
        transport: BaseTransport | None = None,
        timeout: TimeoutTypes = None,
        headers: dict[str, str] | None = None,
        auth: httpx.Auth | tuple[str, str] | None = None,
        id_generator: Iterator[RequestID] | None = None,
        event_hooks: dict[
            str, list[Callable[..., Any]]
        ]
        | None = None,
        middleware: list[Middleware] | None = None,
        json_encoder: type[json.JSONEncoder] | None = None,
        json_decoder: type[json.JSONDecoder] | None = None,
    ) -> None:
        super().__init__(
            url,
            transport=transport,
            timeout=timeout,
            headers=headers,
            auth=auth,
            id_generator=id_generator,
            event_hooks=event_hooks,
            middleware=middleware,
            json_encoder=json_encoder,
            json_decoder=json_decoder,
        )
        if transport is not None:
            self._sync_transport: BaseTransport = transport
        else:
            self._sync_transport = HTTPTransport(
                url,
                headers=headers,
                auth=auth,
                timeout=self._timeout,
            )

    def _get_transport(self) -> BaseTransport:
        return self._sync_transport

    def _inner_send(
        self, request: Request, timeout: TimeoutTypes | _UseClientDefault
    ) -> Response:
        """Innermost handler: serialize request, call transport, parse response."""
        request_bytes = json.dumps(
            request.to_dict(), cls=self._json_encoder
        ).encode()
        try:
            if isinstance(timeout, _UseClientDefault):
                response_bytes = self._sync_transport.handle_request(request_bytes)
            else:
                response_bytes = self._sync_transport.handle_request_within(
                    request_bytes, timeout
                )
        except HTTPStatusError as exc:
            response_bytes = error_reply(exc)
        return self._parse_response(response_bytes, request.id)

    def call(
        self,
        method: str,
        params: JSONParams = None,
        *,
        timeout: TimeoutTypes | _UseClientDefault = USE_CLIENT_DEFAULT,
        result_type: Callable[..., Any] | None = None,
    ) -> Any:
        """Make a JSON-RPC call and return the result.

        `timeout` replaces the limit of the client for this call. With a retry
        middleware it holds for each attempt.
        """
        self._ensure_open()
        request_id = self._next_id()
        request = Request(method=method, params=params, id=request_id)
        self._fire_hooks("request", method, params)
        try:
            handler = build_middleware_chain(
                self._middleware_list, partial(self._inner_send, timeout=timeout)
            )
            response = handler(request)
        except Exception as exc:
            self._fire_hooks("error", exc)
            raise
        self._fire_hooks("response", response)
        response.raise_for_error()
        if result_type is not None:
            return _convert(response.result, result_type)
        return response.result

    def _send_notification(
        self,
        method: str,
        params: JSONParams = None,
    ) -> None:
        """Send a JSON-RPC notification (no response expected)."""
        self._ensure_open()
        request_bytes = self._build_notification_bytes(method, params)
        self._fire_hooks("request", method, params)
        transport = self._get_transport()
        try:
            transport.handle_request(request_bytes)
        except Exception as exc:
            self._fire_hooks("error", exc)
            raise

    @property
    def notify(self) -> _NotifyProxy:
        """Proxy namespace for sending notifications.

        Usage: ``client.notify.method_name(params)``
        """
        return _NotifyProxy(self)

    def batch(self) -> BatchCollector:
        """Create a batch request collector.

        Usage::

            with client.batch() as batch:
                batch.add(1, 2)
                batch.echo("hello")
            results = batch.results
        """
        self._ensure_open()
        return BatchCollector(
            self._sync_transport,
            self._id_generator,
            self._fire_hooks,
            self._json_encoder,
            self._json_decoder,
        )

    def __getattr__(self, name: str) -> _MethodProxy:
        if name.startswith("_") or name in self._RESERVED_NAMES:
            raise AttributeError(
                f"'{type(self).__name__}' has no attribute '{name}'"
            )
        return _MethodProxy(self, name)

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            if self._sync_transport is not None:
                self._sync_transport.close()

    def __enter__(self) -> JSONRPCClient:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()


# --- Async client ---


class AsyncJSONRPCClient(BaseJSONRPCClient):
    """Asynchronous JSON-RPC 2.0 client with proxy-first API."""

    def __init__(
        self,
        url: str,
        *,
        transport: AsyncBaseTransport | None = None,
        timeout: TimeoutTypes = None,
        headers: dict[str, str] | None = None,
        auth: httpx.Auth | tuple[str, str] | None = None,
        id_generator: Iterator[RequestID] | None = None,
        event_hooks: dict[
            str, list[Callable[..., Any]]
        ]
        | None = None,
        middleware: list[AsyncMiddleware] | None = None,
        json_encoder: type[json.JSONEncoder] | None = None,
        json_decoder: type[json.JSONDecoder] | None = None,
    ) -> None:
        super().__init__(
            url,
            transport=transport,
            timeout=timeout,
            headers=headers,
            auth=auth,
            id_generator=id_generator,
            event_hooks=event_hooks,
            middleware=middleware,
            json_encoder=json_encoder,
            json_decoder=json_decoder,
        )
        if transport is not None:
            self._async_transport: AsyncBaseTransport = transport
        else:
            self._async_transport = AsyncHTTPTransport(
                url,
                headers=headers,
                auth=auth,
                timeout=self._timeout,
            )

    def _get_transport(self) -> AsyncBaseTransport:
        return self._async_transport

    async def _inner_send(
        self, request: Request, timeout: TimeoutTypes | _UseClientDefault
    ) -> Response:
        """Innermost async handler: serialize, call transport, parse."""
        request_bytes = json.dumps(
            request.to_dict(), cls=self._json_encoder
        ).encode()
        transport = self._async_transport
        try:
            if isinstance(timeout, _UseClientDefault):
                response_bytes = await transport.handle_async_request(request_bytes)
            else:
                response_bytes = await transport.handle_async_request_within(
                    request_bytes, timeout
                )
        except HTTPStatusError as exc:
            response_bytes = error_reply(exc)
        return self._parse_response(response_bytes, request.id)

    async def call(
        self,
        method: str,
        params: JSONParams = None,
        *,
        timeout: TimeoutTypes | _UseClientDefault = USE_CLIENT_DEFAULT,
        result_type: Callable[..., Any] | None = None,
    ) -> Any:
        """Make an async JSON-RPC call and return the result.

        `timeout` replaces the limit of the client for this call. With a retry
        middleware it holds for each attempt.
        """
        self._ensure_open()
        request_id = self._next_id()
        request = Request(method=method, params=params, id=request_id)
        self._fire_hooks("request", method, params)
        try:
            handler = build_async_middleware_chain(
                self._middleware_list, partial(self._inner_send, timeout=timeout)
            )
            response = await handler(request)
        except Exception as exc:
            self._fire_hooks("error", exc)
            raise
        self._fire_hooks("response", response)
        response.raise_for_error()
        if result_type is not None:
            return _convert(response.result, result_type)
        return response.result

    async def _send_notification(
        self,
        method: str,
        params: JSONParams = None,
    ) -> None:
        """Send an async JSON-RPC notification (no response expected)."""
        self._ensure_open()
        request_bytes = self._build_notification_bytes(method, params)
        self._fire_hooks("request", method, params)
        transport = self._get_transport()
        try:
            await transport.handle_async_request(request_bytes)
        except Exception as exc:
            self._fire_hooks("error", exc)
            raise

    @property
    def notify(self) -> _AsyncNotifyProxy:
        """Proxy namespace for sending async notifications.

        Usage: ``await client.notify.method_name(params)``
        """
        return _AsyncNotifyProxy(self)

    def batch(self) -> AsyncBatchCollector:
        """Create an async batch request collector.

        Usage::

            async with client.batch() as batch:
                batch.add(1, 2)
                batch.echo("hello")
            results = batch.results
        """
        self._ensure_open()
        return AsyncBatchCollector(
            self._async_transport,
            self._id_generator,
            self._fire_hooks,
            self._json_encoder,
            self._json_decoder,
        )

    def __getattr__(self, name: str) -> _AsyncMethodProxy:
        if name.startswith("_") or name in self._RESERVED_NAMES:
            raise AttributeError(
                f"'{type(self).__name__}' has no attribute '{name}'"
            )
        return _AsyncMethodProxy(self, name)

    async def aclose(self) -> None:
        if not self._closed:
            self._closed = True
            if self._async_transport is not None:
                await self._async_transport.aclose()

    async def __aenter__(self) -> AsyncJSONRPCClient:
        return self

    async def __aexit__(self, *args: Any) -> None:
        await self.aclose()

