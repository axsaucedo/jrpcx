"""HTTP transports using httpx."""

from __future__ import annotations

import httpx

from jrpcx._config import DEFAULT_TIMEOUT, Timeout, TimeoutTypes
from jrpcx._exceptions import ConnectionError as RPCConnectionError
from jrpcx._exceptions import HTTPStatusError, TimeoutError, TransportError
from jrpcx._transports import AsyncBaseTransport, BaseTransport

_JSON_RPC_CONTENT_TYPE = "application/json"
_JSON_RPC_HEADERS = {"Content-Type": _JSON_RPC_CONTENT_TYPE}


def _httpx_timeout(timeout: TimeoutTypes | httpx.Timeout) -> httpx.Timeout:
    if isinstance(timeout, Timeout):
        return httpx.Timeout(
            connect=timeout.connect,
            read=timeout.read,
            write=timeout.write,
            pool=timeout.pool,
        )
    return httpx.Timeout(timeout)


class HTTPTransport(BaseTransport):
    """Synchronous HTTP transport using httpx."""

    def __init__(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        auth: httpx.Auth | tuple[str, str] | None = None,
        timeout: TimeoutTypes | httpx.Timeout = DEFAULT_TIMEOUT,
        client: httpx.Client | None = None,
    ) -> None:
        self._url = url
        merged_headers = {**_JSON_RPC_HEADERS, **(headers or {})}
        if client is not None:
            self._client = client
            self._owns_client = False
        else:
            self._client = httpx.Client(
                headers=merged_headers,
                auth=auth,
                timeout=_httpx_timeout(timeout),
            )
            self._owns_client = True

    def handle_request(self, request: bytes) -> bytes:
        return self._post(request, self._client.timeout)

    def handle_request_within(self, request: bytes, timeout: TimeoutTypes) -> bytes:
        return self._post(request, _httpx_timeout(timeout))

    def _post(self, request: bytes, timeout: httpx.Timeout) -> bytes:
        try:
            response = self._client.post(
                self._url,
                content=request,
                headers=_JSON_RPC_HEADERS,
                timeout=timeout,
            )
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise TimeoutError(str(exc)) from exc
        except httpx.ConnectError as exc:
            raise RPCConnectionError(str(exc)) from exc
        except httpx.HTTPStatusError as exc:
            raise HTTPStatusError(
                f"HTTP {exc.response.status_code}: "
                f"{exc.response.reason_phrase}",
                status_code=exc.response.status_code,
                body=exc.response.content,
            ) from exc
        except httpx.HTTPError as exc:
            raise TransportError(str(exc)) from exc
        return response.content

    def close(self) -> None:
        if self._owns_client:
            self._client.close()


class AsyncHTTPTransport(AsyncBaseTransport):
    """Asynchronous HTTP transport using httpx."""

    def __init__(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        auth: httpx.Auth | tuple[str, str] | None = None,
        timeout: TimeoutTypes | httpx.Timeout = DEFAULT_TIMEOUT,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._url = url
        merged_headers = {**_JSON_RPC_HEADERS, **(headers or {})}
        if client is not None:
            self._client = client
            self._owns_client = False
        else:
            self._client = httpx.AsyncClient(
                headers=merged_headers,
                auth=auth,
                timeout=_httpx_timeout(timeout),
            )
            self._owns_client = True

    async def handle_async_request(self, request: bytes) -> bytes:
        return await self._post(request, self._client.timeout)

    async def handle_async_request_within(
        self, request: bytes, timeout: TimeoutTypes
    ) -> bytes:
        return await self._post(request, _httpx_timeout(timeout))

    async def _post(self, request: bytes, timeout: httpx.Timeout) -> bytes:
        try:
            response = await self._client.post(
                self._url,
                content=request,
                headers=_JSON_RPC_HEADERS,
                timeout=timeout,
            )
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise TimeoutError(str(exc)) from exc
        except httpx.ConnectError as exc:
            raise RPCConnectionError(str(exc)) from exc
        except httpx.HTTPStatusError as exc:
            raise HTTPStatusError(
                f"HTTP {exc.response.status_code}: "
                f"{exc.response.reason_phrase}",
                status_code=exc.response.status_code,
                body=exc.response.content,
            ) from exc
        except httpx.HTTPError as exc:
            raise TransportError(str(exc)) from exc
        return response.content

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()
