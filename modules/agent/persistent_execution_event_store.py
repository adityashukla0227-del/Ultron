
"""
Ultron Persistent Execution Event Store.

Provides the ExecutionEventStore interface using an injected
ExecutionEventPersistence backend.

The persistence backend remains the single source of truth.
"""

from __future__ import annotations

from typing import Final

from modules.agent.execution_event import ExecutionEvent
from modules.agent.execution_event_persistence import (
    ExecutionEventPersistence,
)
from modules.agent.execution_event_store import ExecutionEventStore


_CLEAR_ALL: Final = object()


class PersistentExecutionEventStore(ExecutionEventStore):
    """
    Persistence-backed execution event store.

    Preserves the ExecutionEventStore API while delegating
    storage and retrieval to an ExecutionEventPersistence backend.

    The persistence backend is not owned by this store.
    Its lifecycle remains the caller's responsibility.
    """

    def __init__(
        self,
        persistence: ExecutionEventPersistence,
    ) -> None:
        if not isinstance(
            persistence,
            ExecutionEventPersistence,
        ):
            raise TypeError(
                "persistence must implement ExecutionEventPersistence"
            )

        super().__init__()
        self._persistence = persistence

    # ========================================================
    # Recording
    # ========================================================

    def record(
        self,
        event: ExecutionEvent,
    ) -> ExecutionEvent:
        self._validate_event(event)

        with self._lock:
            return self._persistence.save(event)

    def record_many(
        self,
        events: list[ExecutionEvent],
    ) -> list[ExecutionEvent]:
        if not isinstance(events, list):
            raise TypeError("events must be a list")

        for event in events:
            self._validate_event(event)

        with self._lock:
            return self._persistence.save_many(events)

    # ========================================================
    # Retrieval
    # ========================================================

    def get_events(
        self,
        execution_id: str,
    ) -> list[ExecutionEvent]:
        self._validate_execution_id(execution_id)

        with self._lock:
            return list(
                self._persistence.get_events(execution_id)
            )

    def get_latest(
        self,
        execution_id: str,
    ) -> ExecutionEvent | None:
        self._validate_execution_id(execution_id)

        with self._lock:
            return self._persistence.get_latest(execution_id)

    def get_step_events(
        self,
        execution_id: str,
        step_id: str,
    ) -> list[ExecutionEvent]:
        self._validate_execution_id(execution_id)
        self._validate_step_id(step_id)

        with self._lock:
            events = self._persistence.get_events(execution_id)

            return [
                event
                for event in events
                if event.step_id == step_id
            ]

    def count(
        self,
        execution_id: str,
    ) -> int:
        self._validate_execution_id(execution_id)

        with self._lock:
            return self._persistence.count(execution_id)

    def has_events(
        self,
        execution_id: str,
    ) -> bool:
        self._validate_execution_id(execution_id)

        with self._lock:
            return self._persistence.count(execution_id) > 0

    def execution_ids(self) -> list[str]:
        with self._lock:
            return list(self._persistence.execution_ids())

    # ========================================================
    # Clearing
    # ========================================================

    def clear(
        self,
        execution_id: str | object = _CLEAR_ALL,
    ) -> None:
        if execution_id is _CLEAR_ALL:
            with self._lock:
                self._persistence.clear()
            return

        self._validate_execution_id(execution_id)

        with self._lock:
            self._persistence.clear(execution_id)

    # ========================================================
    # Snapshot
    # ========================================================

    def snapshot(
        self,
    ) -> dict[str, list[ExecutionEvent]]:
        with self._lock:
            return {
                execution_id: list(
                    self._persistence.get_events(execution_id)
                )
                for execution_id in self._persistence.execution_ids()
            }

    # ========================================================
    # Representation
    # ========================================================

    def __repr__(self) -> str:
        with self._lock:
            execution_ids = self._persistence.execution_ids()

            execution_count = len(execution_ids)
            event_count = sum(
                self._persistence.count(execution_id)
                for execution_id in execution_ids
            )

        return (
            "PersistentExecutionEventStore("
            f"executions={execution_count}, "
            f"events={event_count}"
            ")"
        )


__all__ = [
    "PersistentExecutionEventStore",
]
