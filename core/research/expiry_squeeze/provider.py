"""Provider-neutral event source contract for expiry-squeeze research.

Concrete live adapters are intentionally not included. Implementations must
normalize provider data into the versioned event contract before exposing it.
The offline journal source is the only implementation in this package.
"""
from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class NormalizedEventSource(Protocol):
    """Read-only source of normalized, timestamped research events."""

    def iter_events(self) -> Iterator[Mapping[str, Any]]:
        """Yield normalized events in source arrival order."""
        ...
