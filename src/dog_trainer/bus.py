"""A small, thread-safe, typed publish/subscribe event bus."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any, TypeVar

logger = logging.getLogger(__name__)

E = TypeVar("E")
Handler = Callable[[Any], None]


class EventBus:
    """Deliver events to subscribers of the event's exact concrete type.

    ``publish()`` invokes subscribers synchronously on the publishing thread.
    Subscriptions are read under a lock, but callbacks run without the lock
    held and against a snapshot, so subscribers may subscribe, unsubscribe, or
    publish further events without deadlocking or disrupting the current
    dispatch. Exceptions raised by subscribers are logged and isolated.

    Subscribers that perform slow work (I/O, OS calls) are responsible for
    offloading it to a worker thread.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._handlers: dict[type[Any], list[Handler]] = {}

    def subscribe(self, event_type: type[E], handler: Callable[[E], None]) -> Callable[[], None]:
        """Register ``handler`` for ``event_type`` and return an unsubscriber."""
        stored: Handler = handler
        with self._lock:
            self._handlers.setdefault(event_type, []).append(stored)

        active = True

        def unsubscribe() -> None:
            nonlocal active
            with self._lock:
                if not active:
                    return
                active = False
                handlers = self._handlers.get(event_type)
                if handlers is None:
                    return
                try:
                    handlers.remove(stored)
                except ValueError:
                    return
                if not handlers:
                    self._handlers.pop(event_type, None)

        return unsubscribe

    def publish(self, event: object) -> None:
        """Deliver ``event`` to subscribers registered for its concrete type."""
        with self._lock:
            handlers = tuple(self._handlers.get(type(event), ()))
        for handler in handlers:
            try:
                handler(event)
            except Exception:
                logger.exception(
                    "Event subscriber failed while handling %s",
                    type(event).__name__,
                )
