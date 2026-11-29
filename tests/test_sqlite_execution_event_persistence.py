"""
Tests for Ultron SQLite Execution Event Persistence.

v0.47 — Persistent Execution History
"""

import sqlite3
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


# ============================================================
# Helpers
# ============================================================


def make_event(
    execution_id: str = "exec-1",
    event_type: ExecutionEventType = ExecutionEventType.EXECUTION_STARTED,
    *,
    step_id: str | None = None,
    step_index: int | None = None,
    message: str | None = None,
    metadata: dict | None = None,
    timestamp: datetime | None = None,
) -> ExecutionEvent:
    """Create a test execution event."""

    return ExecutionEvent(
        event_type=event_type,
        execution_id=execution_id,
        timestamp=timestamp or datetime.now(timezone.utc),
        step_id=step_id,
        step_index=step_index,
        message=message,
        metadata=metadata or {},
    )


@pytest.fixture
def persistence(tmp_path):
    """Provide a temporary SQLite persistence instance."""

    database_path = tmp_path / "execution_events.db"

    store = SQLiteExecutionEventPersistence(
        database_path
    )

    yield store

    store.close()


# ============================================================
# Initialization
# ============================================================


def test_persistence_creates_database(persistence):
    """SQLite persistence should initialize successfully."""

    assert persistence.database_path.exists()


def test_persistence_creates_execution_id_index(persistence):
    """SQLite should index execution_id for execution-level queries."""

    cursor = persistence._connection.execute(
        "PRAGMA index_list(execution_events)"
    )

    indexes = cursor.fetchall()

    index_names = [index[1] for index in indexes]

    assert "idx_execution_events_execution_id" in index_names


def test_existing_database_preserves_events_and_creates_index(tmp_path):
    """Existing databases should retain events when the index is added."""

    database_path = tmp_path / "existing_events.db"

    first = SQLiteExecutionEventPersistence(database_path)
    event = make_event(execution_id="existing-exec")
    first.save(event)
    first.close()

    second = SQLiteExecutionEventPersistence(database_path)

    try:
        assert second.get_events("existing-exec") == [event]

        cursor = second._connection.execute(
            "PRAGMA index_list(execution_events)"
        )
        index_names = [row[1] for row in cursor.fetchall()]

        assert "idx_execution_events_execution_id" in index_names
    finally:
        second.close()


def test_constructor_closes_connection_on_initialization_failure(
    tmp_path,
    monkeypatch,
):
    """Constructor should close an opened connection if setup fails."""

    database_path = tmp_path / "initialization_failure.db"

    setup_connection = sqlite3.connect(str(database_path))
    setup_connection.execute(
        "CREATE TABLE execution_events (id INTEGER PRIMARY KEY)"
    )
    setup_connection.commit()
    setup_connection.close()

    connections = []
    original_connect = sqlite3.connect

    def tracked_connect(*args, **kwargs):
        connection = original_connect(*args, **kwargs)
        connections.append(connection)
        return connection

    monkeypatch.setattr(sqlite3, "connect", tracked_connect)

    with pytest.raises(ExecutionEventPersistenceError):
        SQLiteExecutionEventPersistence(database_path)

    assert len(connections) == 1

    with pytest.raises(sqlite3.ProgrammingError):
        connections[0].execute("SELECT 1")


def test_invalid_database_path_type():
    """Invalid database path types should be rejected."""

    with pytest.raises(ExecutionEventPersistenceError):
        SQLiteExecutionEventPersistence(123)


def test_empty_database_path():
    """Empty database paths should be rejected."""

    with pytest.raises(ExecutionEventPersistenceError):
        SQLiteExecutionEventPersistence("")


# ============================================================
# Save
# ============================================================


def test_save_event(persistence):
    """A single execution event should be persisted."""

    event = make_event()

    result = persistence.save(event)

    assert result == event
    assert persistence.count("exec-1") == 1


def test_save_rejects_invalid_event(persistence):
    """save() should reject invalid event objects."""

    with pytest.raises(ExecutionEventPersistenceError):
        persistence.save("invalid")


def test_saved_event_can_be_retrieved(persistence):
    """Persisted events should be retrievable."""

    event = make_event(
        event_type=ExecutionEventType.EXECUTION_STARTED,
        message="Execution started",
    )

    persistence.save(event)

    events = persistence.get_events("exec-1")

    assert len(events) == 1
    assert events[0] == event


def test_save_rolls_back_on_database_error(persistence):
    """save() should rollback when the database insert fails."""

    persistence._connection.execute(
        """
        CREATE TRIGGER fail_execution_event_insert
        BEFORE INSERT ON execution_events
        BEGIN
            SELECT RAISE(ABORT, 'forced insert failure');
        END;
        """
    )
    persistence._connection.commit()

    event = make_event(execution_id="rollback-exec")

    with pytest.raises(ExecutionEventPersistenceError):
        persistence.save(event)

    assert persistence.count("rollback-exec") == 0
    assert persistence._connection.in_transaction is False


# ============================================================
# Save Many
# ============================================================


def test_save_many_events(persistence):
    """Multiple events should be persisted."""

    events = [
        make_event(
            event_type=ExecutionEventType.EXECUTION_STARTED,
        ),
        make_event(
            event_type=ExecutionEventType.STEP_STARTED,
            step_id="step-1",
            step_index=0,
        ),
        make_event(
            event_type=ExecutionEventType.STEP_COMPLETED,
            step_id="step-1",
            step_index=0,
        ),
        make_event(
            event_type=ExecutionEventType.EXECUTION_COMPLETED,
        ),
    ]

    result = persistence.save_many(events)

    assert result == events
    assert persistence.count("exec-1") == 4


def test_save_many_rejects_non_list(persistence):
    """save_many() should require a list."""

    with pytest.raises(ExecutionEventPersistenceError):
        persistence.save_many("invalid")


def test_save_many_rejects_invalid_event(persistence):
    """save_many() should reject invalid events."""

    events = [
        make_event(),
        "invalid",
    ]

    with pytest.raises(ExecutionEventPersistenceError):
        persistence.save_many(events)

    assert persistence.count("exec-1") == 0


def test_save_many_is_atomic(persistence):
    """Invalid batch input should not partially persist."""

    events = [
        make_event(
            event_type=ExecutionEventType.STEP_STARTED,
            step_id="step-1",
        ),
        "invalid",
        make_event(
            event_type=ExecutionEventType.STEP_COMPLETED,
            step_id="step-1",
        ),
    ]

    with pytest.raises(ExecutionEventPersistenceError):
        persistence.save_many(events)

    assert persistence.count("exec-1") == 0


def test_save_many_rolls_back_on_database_failure(persistence):
    """A database failure during batch insertion must roll back all events."""

    events = [
        make_event(
            event_type=ExecutionEventType.STEP_STARTED,
            step_id="step-1",
        ),
        make_event(
            event_type=ExecutionEventType.STEP_COMPLETED,
            step_id="step-1",
        ),
    ]

    with persistence._lock:
        persistence._connection.execute(
            """
            CREATE TRIGGER fail_second_event
            BEFORE INSERT ON execution_events
            WHEN NEW.event_type = 'step_completed'
            BEGIN
                SELECT RAISE(ABORT, 'simulated database failure');
            END;
            """
        )
        persistence._connection.commit()

    with pytest.raises(ExecutionEventPersistenceError):
        persistence.save_many(events)

    assert persistence.count("exec-1") == 0


# ============================================================
# Retrieval
# ============================================================


def test_get_events_returns_events_in_insertion_order(persistence):
    """Events should preserve insertion order."""

    events = [
        make_event(
            event_type=ExecutionEventType.EXECUTION_STARTED,
        ),
        make_event(
            event_type=ExecutionEventType.STEP_STARTED,
            step_id="step-1",
        ),
        make_event(
            event_type=ExecutionEventType.STEP_COMPLETED,
            step_id="step-1",
        ),
        make_event(
            event_type=ExecutionEventType.EXECUTION_COMPLETED,
        ),
    ]

    persistence.save_many(events)

    retrieved = persistence.get_events("exec-1")

    assert retrieved == events


def test_get_events_unknown_execution_returns_empty_list(
    persistence,
):
    """Unknown executions should return an empty list."""

    assert persistence.get_events("unknown") == []


def test_get_latest_returns_latest_event(persistence):
    """get_latest() should return the last persisted event."""

    events = [
        make_event(
            event_type=ExecutionEventType.EXECUTION_STARTED,
        ),
        make_event(
            event_type=ExecutionEventType.EXECUTION_COMPLETED,
        ),
    ]

    persistence.save_many(events)

    latest = persistence.get_latest("exec-1")

    assert latest == events[-1]


def test_get_latest_uses_insertion_order_not_timestamp(
    persistence,
):
    """Latest event should be determined by insertion order."""

    first_event = make_event(
        timestamp=datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc),
    )

    second_event = make_event(
        event_type=ExecutionEventType.EXECUTION_COMPLETED,
        timestamp=datetime(2026, 11, 24, 10, 0, tzinfo=timezone.utc),
    )

    persistence.save_many([first_event, second_event])

    latest = persistence.get_latest("exec-1")

    assert latest == second_event


def test_get_latest_unknown_execution_returns_none(
    persistence,
):
    """Unknown executions should return None."""

    assert persistence.get_latest("unknown") is None


def test_get_latest_does_not_load_all_events(
    persistence,
    monkeypatch,
):
    """get_latest() should fetch only the latest event."""

    event = make_event()
    persistence.save(event)

    def fail_if_called(*args, **kwargs):
        raise AssertionError(
            "get_latest() should not load all events."
        )

    monkeypatch.setattr(
        persistence,
        "get_events",
        fail_if_called,
    )

    assert persistence.get_latest("exec-1") == event


# ============================================================
# Counting
# ============================================================


def test_count_returns_event_count(persistence):
    """count() should return the number of persisted events."""

    events = [
        make_event(),
        make_event(
            event_type=ExecutionEventType.STEP_STARTED,
            step_id="step-1",
        ),
        make_event(
            event_type=ExecutionEventType.STEP_COMPLETED,
            step_id="step-1",
        ),
    ]

    persistence.save_many(events)

    assert persistence.count("exec-1") == 3


def test_count_unknown_execution_returns_zero(persistence):
    """Unknown executions should have a count of zero."""

    assert persistence.count("unknown") == 0


# ============================================================
# Execution IDs
# ============================================================


def test_execution_ids_returns_all_execution_ids(
    persistence,
):
    """execution_ids() should return all stored execution IDs."""

    persistence.save(
        make_event(
            execution_id="exec-1",
        )
    )

    persistence.save(
        make_event(
            execution_id="exec-2",
        )
    )

    persistence.save(
        make_event(
            execution_id="exec-3",
        )
    )

    assert persistence.execution_ids() == [
        "exec-1",
        "exec-2",
        "exec-3",
    ]


def test_execution_ids_empty_store(persistence):
    """Empty persistence should return no execution IDs."""

    assert persistence.execution_ids() == []


# ============================================================
# Data Preservation
# ============================================================


def test_metadata_is_preserved(persistence):
    """Event metadata should survive persistence."""

    event = make_event(
        metadata={
            "tool": "web_search",
            "attempt": 2,
            "success": True,
        }
    )

    persistence.save(event)

    retrieved = persistence.get_events("exec-1")[0]

    assert retrieved.metadata == event.metadata


def test_timestamp_is_preserved(persistence):
    """Event timestamps should survive persistence."""

    timestamp = datetime(
        2026,
        8,
        27,
        10,
        30,
        45,
        123456,
        tzinfo=timezone.utc,
    )

    event = make_event(
        timestamp=timestamp,
    )

    persistence.save(event)

    retrieved = persistence.get_events("exec-1")[0]

    assert retrieved.timestamp == timestamp


def test_step_information_is_preserved(persistence):
    """Step ID and step index should survive persistence."""

    event = make_event(
        event_type=ExecutionEventType.STEP_COMPLETED,
        step_id="step-42",
        step_index=41,
    )

    persistence.save(event)

    retrieved = persistence.get_events("exec-1")[0]

    assert retrieved.step_id == "step-42"
    assert retrieved.step_index == 41


def test_message_is_preserved(persistence):
    """Event messages should survive persistence."""

    event = make_event(
        message="Tool execution completed successfully",
    )

    persistence.save(event)

    retrieved = persistence.get_events("exec-1")[0]

    assert retrieved.message == event.message


def test_event_type_is_preserved(persistence):
    """Event types should survive persistence."""

    event = make_event(
        event_type=ExecutionEventType.STEP_RETRIED,
        step_id="step-1",
    )

    persistence.save(event)

    retrieved = persistence.get_events("exec-1")[0]

    assert retrieved.event_type == ExecutionEventType.STEP_RETRIED


# ============================================================
# Multiple Executions
# ============================================================


def test_multiple_executions_are_isolated(persistence):
    """Events from different executions should remain isolated."""

    event_1 = make_event(
        execution_id="exec-1",
    )

    event_2 = make_event(
        execution_id="exec-2",
    )

    persistence.save(event_1)
    persistence.save(event_2)

    assert persistence.get_events("exec-1") == [event_1]
    assert persistence.get_events("exec-2") == [event_2]


def test_count_is_execution_specific(persistence):
    """Event counts should be isolated per execution."""

    persistence.save_many(
        [
            make_event(execution_id="exec-1"),
            make_event(execution_id="exec-1"),
            make_event(execution_id="exec-1"),
        ]
    )

    persistence.save(
        make_event(
            execution_id="exec-2",
        )
    )

    assert persistence.count("exec-1") == 3
    assert persistence.count("exec-2") == 1


# ============================================================
# Validation
# ============================================================


@pytest.mark.parametrize(
    "execution_id",
    [
        "",
        "   ",
        None,
        123,
        [],
    ],
)
def test_get_events_validates_execution_id(
    persistence,
    execution_id,
):
    """get_events() should validate execution IDs."""

    with pytest.raises(ExecutionEventPersistenceError):
        persistence.get_events(execution_id)


@pytest.mark.parametrize(
    "execution_id",
    [
        "",
        "   ",
        None,
        123,
    ],
)
def test_get_latest_validates_execution_id(
    persistence,
    execution_id,
):
    """get_latest() should validate execution IDs."""

    with pytest.raises(ExecutionEventPersistenceError):
        persistence.get_latest(execution_id)


@pytest.mark.parametrize(
    "execution_id",
    [
        "",
        "   ",
        None,
        123,
    ],
)
def test_count_validates_execution_id(
    persistence,
    execution_id,
):
    """count() should validate execution IDs."""

    with pytest.raises(ExecutionEventPersistenceError):
        persistence.count(execution_id)


# ============================================================
# Clear
# ============================================================


def test_clear_single_execution(persistence):
    """clear(execution_id) should remove only that execution."""

    event_1 = make_event(
        execution_id="exec-1",
    )

    event_2 = make_event(
        execution_id="exec-2",
    )

    persistence.save(event_1)
    persistence.save(event_2)

    persistence.clear("exec-1")

    assert persistence.get_events("exec-1") == []
    assert persistence.get_events("exec-2") == [event_2]


def test_clear_all_executions(persistence):
    """clear() should remove all persisted events."""

    persistence.save(
        make_event(
            execution_id="exec-1",
        )
    )

    persistence.save(
        make_event(
            execution_id="exec-2",
        )
    )

    persistence.clear()

    assert persistence.execution_ids() == []
    assert persistence.count("exec-1") == 0
    assert persistence.count("exec-2") == 0


def test_clear_unknown_execution_is_safe(persistence):
    """Clearing an unknown execution should be harmless."""

    persistence.clear("unknown")

    assert persistence.execution_ids() == []


def test_clear_rolls_back_on_database_error(persistence):
    """clear() should rollback when deletion fails."""

    event = make_event(execution_id="clear-rollback-exec")
    persistence.save(event)

    persistence._connection.execute(
        """
        CREATE TRIGGER fail_execution_event_delete
        BEFORE DELETE ON execution_events
        BEGIN
            SELECT RAISE(ABORT, 'forced delete failure');
        END;
        """
    )
    persistence._connection.commit()

    with pytest.raises(ExecutionEventPersistenceError):
        persistence.clear("clear-rollback-exec")

    assert persistence.get_events("clear-rollback-exec") == [event]
    assert persistence._connection.in_transaction is False


# ============================================================
# Persistence Across Connections
# ============================================================


def test_events_persist_across_connections(tmp_path):
    """
    Events should remain available after closing and
    reopening the SQLite connection.
    """

    database_path = tmp_path / "persistent_events.db"

    event = make_event(
        execution_id="persistent-exec",
        event_type=ExecutionEventType.EXECUTION_COMPLETED,
        metadata={"persistent": True},
    )

    first = SQLiteExecutionEventPersistence(
        database_path
    )

    first.save(event)
    first.close()

    second = SQLiteExecutionEventPersistence(
        database_path
    )

    try:
        events = second.get_events(
            "persistent-exec"
        )

        assert events == [event]

    finally:
        second.close()


def test_multiple_events_persist_across_connections(
    tmp_path,
):
    """Multiple events should survive connection reopening."""

    database_path = tmp_path / "persistent_events.db"

    events = [
        make_event(
            execution_id="persistent-exec",
            event_type=ExecutionEventType.EXECUTION_STARTED,
        ),
        make_event(
            execution_id="persistent-exec",
            event_type=ExecutionEventType.STEP_STARTED,
            step_id="step-1",
        ),
        make_event(
            execution_id="persistent-exec",
            event_type=ExecutionEventType.STEP_COMPLETED,
            step_id="step-1",
        ),
        make_event(
            execution_id="persistent-exec",
            event_type=ExecutionEventType.EXECUTION_COMPLETED,
        ),
    ]

    first = SQLiteExecutionEventPersistence(
        database_path
    )

    first.save_many(events)
    first.close()

    second = SQLiteExecutionEventPersistence(
        database_path
    )

    try:
        assert second.get_events(
            "persistent-exec"
        ) == events

        assert second.count(
            "persistent-exec"
        ) == 4

    finally:
        second.close()


# ============================================================
# Context Manager
# ============================================================


def test_context_manager_closes_connection(tmp_path):
    """Persistence should support context-manager usage."""

    database_path = tmp_path / "context.db"

    with SQLiteExecutionEventPersistence(
        database_path
    ) as persistence:
        persistence.save(
            make_event()
        )

    assert database_path.exists()
