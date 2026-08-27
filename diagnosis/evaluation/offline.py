"""Runtime boundary that makes offline evaluation fail closed."""

from __future__ import annotations

import builtins
import importlib
import importlib.abc
import socket
import sys
from collections.abc import Iterable
from types import TracebackType
from unittest.mock import patch


DEFAULT_PROVIDER_ROOTS = frozenset(
    {
        "anthropic",
        "dashscope",
        "google.generativeai",
        "openai",
        "zhipuai",
    }
)


class OfflineBoundaryViolation(RuntimeError):
    """Raised on a network call or forbidden model-provider import."""

    def __init__(self, message: str, *, external_call_attempts: int) -> None:
        super().__init__(message)
        self.external_call_attempts = external_call_attempts


class _ProviderImportBlocker(importlib.abc.MetaPathFinder):
    def __init__(self, boundary: "OfflineBoundary") -> None:
        self.boundary = boundary

    def find_spec(self, fullname: str, path=None, target=None):  # noqa: ANN001
        if self.boundary.is_blocked_provider(fullname):
            self.boundary.provider_import_attempts += 1
            raise self.boundary.violation(f"offline evaluation blocked provider import: {fullname}")
        return None


class OfflineBoundary:
    """Block provider imports and socket activity while counting attempts."""

    def __init__(self, blocked_provider_roots: Iterable[str] = DEFAULT_PROVIDER_ROOTS) -> None:
        self.blocked_provider_roots = frozenset(blocked_provider_roots)
        self.network_attempts = 0
        self.provider_import_attempts = 0
        self._finder = _ProviderImportBlocker(self)
        self._patchers = []
        self._active = False
        self._original_import = builtins.__import__
        self._original_import_module = importlib.import_module

    @property
    def external_call_attempts(self) -> int:
        return self.network_attempts + self.provider_import_attempts

    def is_blocked_provider(self, fullname: str) -> bool:
        return any(
            fullname == root or fullname.startswith(f"{root}.")
            for root in self.blocked_provider_roots
        )

    def violation(self, message: str) -> OfflineBoundaryViolation:
        return OfflineBoundaryViolation(
            message,
            external_call_attempts=self.external_call_attempts,
        )

    def _block_network(self, *args, **kwargs):  # noqa: ANN002,ANN003
        self.network_attempts += 1
        raise self.violation("offline evaluation blocked a network call")

    def _block_provider_import(self, fullname: str) -> None:
        if self.is_blocked_provider(fullname):
            self.provider_import_attempts += 1
            raise self.violation(f"offline evaluation blocked provider import: {fullname}")

    def _guarded_import(
        self,
        name: str,
        globals=None,  # noqa: A002,ANN001
        locals=None,  # noqa: A002,ANN001
        fromlist=(),  # noqa: ANN001
        level: int = 0,
    ):
        # Absolute provider imports must be rejected even when the module is
        # already present in sys.modules (which bypasses meta_path finders).
        if level == 0:
            candidates = [name]
            candidates.extend(
                f"{name}.{member}"
                for member in fromlist or ()
                if isinstance(member, str) and member != "*"
            )
            for candidate in candidates:
                self._block_provider_import(candidate)
        return self._original_import(name, globals, locals, fromlist, level)

    def _guarded_import_module(self, name: str, package: str | None = None):
        absolute_name = importlib.util.resolve_name(name, package) if name.startswith(".") else name
        self._block_provider_import(absolute_name)
        return self._original_import_module(name, package)

    def __enter__(self) -> "OfflineBoundary":
        if self._active:
            raise RuntimeError("offline boundary cannot be entered twice")
        self._active = True
        self._patchers = [
            patch.object(builtins, "__import__", self._guarded_import),
            patch.object(importlib, "import_module", self._guarded_import_module),
            patch.object(socket, "create_connection", self._block_network),
            patch.object(socket, "getaddrinfo", self._block_network),
            patch.object(socket.socket, "connect", self._block_network),
            patch.object(socket.socket, "connect_ex", self._block_network),
            patch.object(socket.socket, "send", self._block_network),
            patch.object(socket.socket, "sendall", self._block_network),
            patch.object(socket.socket, "sendto", self._block_network),
        ]
        for patcher in self._patchers:
            patcher.start()
        sys.meta_path.insert(0, self._finder)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> bool:
        if self._finder in sys.meta_path:
            sys.meta_path.remove(self._finder)
        for patcher in reversed(self._patchers):
            patcher.stop()
        self._patchers = []
        self._active = False
        return False
