"""Transport interface for jrpcx.

Defines abstract base classes for sync and async transports.
Transport operates on bytes — keeping the interface minimal and transport-agnostic.
"""

from __future__ import annotations

from typing import Any

from jrpcx._config import TimeoutTypes


class BaseTransport:
    """Synchronous transport interface."""

    def handle_request(self, request: bytes) -> bytes:
        raise NotImplementedError

    def handle_request_within(self, request: bytes, timeout: TimeoutTypes) -> bytes:
        """Handle a request that has a time limit of its own.

        Override this if the transport can keep to one. A limit that would be
        ignored is an error.
        """
        raise TypeError(f"{type(self).__name__} takes no timeout for a single call")

    def close(self) -> None:
        pass

    def __enter__(self) -> BaseTransport:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()


class AsyncBaseTransport:
    """Asynchronous transport interface."""

    async def handle_async_request(self, request: bytes) -> bytes:
        raise NotImplementedError

    async def handle_async_request_within(
        self, request: bytes, timeout: TimeoutTypes
    ) -> bytes:
        """Handle a request that has a time limit of its own.

        Override this if the transport can keep to one. A limit that would be
        ignored is an error.
        """
        raise TypeError(f"{type(self).__name__} takes no timeout for a single call")

    async def aclose(self) -> None:
        pass

    async def __aenter__(self) -> AsyncBaseTransport:
        return self

    async def __aexit__(self, *args: Any) -> None:
        await self.aclose()
