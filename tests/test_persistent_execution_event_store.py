
from datetime import datetime, timezone

import pytest

from modules.agent.execution_event import (
    ExecutionEvent,
    ExecutionEventType,
)
from modules.agent.execution_event_persistence import (
    ExecutionEventPersistenceError,
)
from modules.agent.sqlite_execution_event_persistence import (
    SQLiteExecutionEventPersistence,
)
from modules.agent.execution_event_store import ExecutionEventStore
from modules.agent.persistent_execution_event_store import (
    PersistentExecutionEventStore,
)


@pytest.fixture
def persistence(tmp_path):
    instance = SQLiteExecutionEventPersistence(
        tmp_path / "execution_events.db"
    )
    yield instance
    instance.close()


@pytest.fixture
def store(persistence):
    return PersistentExecutionEventStore(persistence)


def make_event(
    execution_id="exec-001",
    event_type=ExecutionEventType.EXECUTION_STARTED,
    step_id=None,
    step_index=None,
):
    return ExecutionEvent(
        event_type=event_type,
        execution_id=execution_id,
        timestamp=datetime.now(timezone.utc),
        step_id=step_id,
        step_index=step_index,
    )


def test_is_execution_event_store_subclass(store):
    assert isinstance(store, ExecutionEventStore)


def test_store_starts_empty(store):
    assert store.execution_ids() == []
    assert store.snapshot() == {}


def test_record_persists_event(store, persistence):
    event = make_event()

    result = store.record(event)

    assert result is event
    assert persistence.get_events("exec-001") == [event]
    assert store.count("exec-001") == 1


def test_record_preserves_insertion_order(store):
    first = make_event()
    second = make_event(
        event_type=ExecutionEventType.STEP_STARTED,
        step_id="step-001",
        step_index=0,
    )

    store.record(first)
    store.record(second)

    assert store.get_events("exec-001") == [first, second]


def test_record_many_persists_atomically(store, persistence):
    events = [
        make_event(),
        make_event(
            event_type=ExecutionEventType.STEP_STARTED,
            step_id="step-001",
            step_index=0,
        ),
    ]

    assert store.record_many(events) == events
    assert persistence.get_events("exec-001") == events


def test_record_many_rejects_invalid_batch_without_writing(store):
    valid = make_event()

    with pytest.raises(TypeError):
        store.record_many([valid, "invalid"])

    assert store.get_events("exec-001") == []


def test_get_latest_returns_last_inserted_event(store):
    first = make_event()
    second = make_event(
        event_type=ExecutionEventType.STEP_STARTED,
        step_id="step-001",
        step_index=0,
    )

    store.record_many([first, second])

    assert store.get_latest("exec-001") == second


def test_get_latest_returns_none_for_unknown_execution(store):
    assert store.get_latest("missing") is None


def test_get_step_events_filters_by_step(store):
    first = make_event(
        event_type=ExecutionEventType.STEP_STARTED,
        step_id="step-001",
        step_index=0,
    )
    second = make_event(
        event_type=ExecutionEventType.STEP_COMPLETED,
        step_id="step-001",
        step_index=0,
    )
    other = make_event(
        event_type=ExecutionEventType.STEP_STARTED,
        step_id="step-002",
        step_index=1,
    )

    store.record_many([first, second, other])

    assert store.get_step_events(
        "exec-001",
        "step-001",
    ) == [first, second]


def test_count_and_has_events(store):
    event = make_event()

    assert store.count("exec-001") == 0
    assert store.has_events("exec-001") is False

    store.record(event)

    assert store.count("exec-001") == 1
    assert store.has_events("exec-001") is True


def test_execution_ids_preserve_first_appearance_order(store):
    first = make_event("exec-001")
    second = make_event("exec-002")
    third = make_event(
        "exec-001",
        ExecutionEventType.STEP_STARTED,
        "step-001",
        0,
    )

    store.record_many([first, second, third])

    assert store.execution_ids() == ["exec-001", "exec-002"]


def test_clear_one_execution(store):
    first = make_event("exec-001")
    second = make_event("exec-002")

    store.record_many([first, second])
    store.clear("exec-001")

    assert store.get_events("exec-001") == []
    assert store.get_events("exec-002") == [second]


def test_clear_without_argument_clears_all(store):
    store.record_many([
        make_event("exec-001"),
        make_event("exec-002"),
    ])

    store.clear()

    assert store.execution_ids() == []
    assert store.snapshot() == {}


def test_clear_explicit_none_is_rejected(store):
    with pytest.raises(TypeError):
        store.clear(None)


def test_snapshot_is_defensive(store):
    event = make_event()
    store.record(event)

    snapshot = store.snapshot()
    snapshot["exec-001"].clear()
    snapshot["extra"] = []

    assert store.get_events("exec-001") == [event]
    assert store.execution_ids() == ["exec-001"]


def test_persistence_failure_does_not_create_memory_copy(
    store,
    persistence,
    monkeypatch,
):
    def fail_save(event):
        raise ExecutionEventPersistenceError("database failure")

    monkeypatch.setattr(persistence, "save", fail_save)

    event = make_event()

    with pytest.raises(ExecutionEventPersistenceError):
        store.record(event)

    assert persistence.get_events("exec-001") == []
    assert store.get_events("exec-001") == []
