from __future__ import annotations

import sqlite3
from pathlib import Path

from hermes_local_memory import LocalMemoryStore
from hermes_local_memory.schema import SCHEMA_VERSION
from hermes_local_memory.store import MAX_FACT_CHARS


def test_store_initializes_schema_and_default_profile(tmp_path: Path) -> None:
    db_path = tmp_path / "memory.sqlite"

    store = LocalMemoryStore(db_path)
    store.initialize()

    profile = store.get_profile("default")
    assert profile is not None
    assert profile["id"] == "default"
    assert profile["display_name"] == "Default"


def test_resolve_alias_creates_verified_peer_mapping(tmp_path: Path) -> None:
    store = LocalMemoryStore(tmp_path / "memory.sqlite")
    store.initialize()

    peer = store.upsert_peer("alice", display_name="Alice", kind="human")
    store.set_alias("telegram:1001", peer_id=peer["id"], source="telegram", verified=True)

    resolved = store.resolve_peer("telegram:1001")

    assert resolved is not None
    assert resolved["id"] == "alice"
    assert resolved["display_name"] == "Alice"


def test_records_raw_turn_and_searches_facts_with_evidence(tmp_path: Path) -> None:
    store = LocalMemoryStore(tmp_path / "memory.sqlite")
    store.initialize()
    store.upsert_peer("alice", display_name="Alice", kind="human")
    store.upsert_peer("bob", display_name="Bob", kind="ai")
    store.upsert_session(
        "telegram-dm-1001",
        profile_id="default",
        platform="telegram",
        external_id="1001",
        title="Telegram DM with Alice",
    )

    user_msg = store.add_message(
        session_id="telegram-dm-1001",
        peer_id="alice",
        role="user",
        content="Remember that Sweden searches should be in Swedish and reported in English.",
    )
    store.add_message(
        session_id="telegram-dm-1001",
        peer_id="bob",
        role="assistant",
        content="Got it.",
    )
    fact = store.add_fact(
        subject_peer_id="alice",
        observer_peer_id="bob",
        content="Alice prefers Sweden-related searches in Swedish and answers in English.",
        kind="preference",
        evidence_message_ids=[user_msg["id"]],
    )

    results = store.search("Sweden Swedish English", peer_id="alice")

    assert results
    assert results[0]["id"] == fact["id"]
    assert results[0]["evidence_message_ids"] == [user_msg["id"]]


def test_context_block_is_deterministic_and_source_labeled(tmp_path: Path) -> None:
    store = LocalMemoryStore(tmp_path / "memory.sqlite")
    store.initialize()
    store.upsert_peer("alice", display_name="Alice", kind="human")
    store.upsert_peer("bob", display_name="Bob", kind="ai")
    store.upsert_session("telegram-dm-1001", profile_id="default", platform="telegram")
    store.add_fact(
        subject_peer_id="alice",
        observer_peer_id="bob",
        content="Alice values migration paths that preserve history.",
        kind="preference",
        source="manual",
    )
    store.set_card(
        subject_peer_id="alice",
        observer_peer_id="bob",
        items=["Name: Alice", "Lives in Example District, Example City, Sweden"],
    )

    context = store.build_context(
        subject_peer_id="alice",
        observer_peer_id="bob",
        session_id="telegram-dm-1001",
        query="memory migration",
    )

    assert "# Local Memory" in context
    assert "## Compact peer card" in context
    assert "Name: Alice" in context
    assert "## Durable facts" in context
    assert "preserve history" in context
    assert "source=manual" in context


def test_merge_peer_preserves_source_card_lines(tmp_path: Path) -> None:
    store = LocalMemoryStore(tmp_path / "memory.sqlite")
    store.initialize()
    store.upsert_peer("alice", display_name="Alice", kind="human")
    store.upsert_peer("alice-telegram", display_name="Alice (Telegram)", kind="human")
    store.upsert_peer("bob", display_name="Bob", kind="ai")
    store.set_card(
        subject_peer_id="alice-telegram",
        observer_peer_id="bob",
        items=["Name: Alice", "Phone: +123"],
    )
    store.set_card(
        subject_peer_id="alice",
        observer_peer_id="bob",
        items=["Name: Alice", "Prefers English"],
    )

    result = store.merge_peer("alice-telegram", "alice")

    assert result["cards_touched"] == 1
    assert result["card_lines_added"] == 1
    card = store.get_card(subject_peer_id="alice", observer_peer_id="bob")
    assert card == ["Name: Alice", "Prefers English", "Phone: +123"]
    # The source card row is gone; its content survives on the target card.
    assert store.get_card(subject_peer_id="alice-telegram", observer_peer_id="bob") == []


def test_merge_peer_creates_target_card_when_missing(tmp_path: Path) -> None:
    store = LocalMemoryStore(tmp_path / "memory.sqlite")
    store.initialize()
    store.upsert_peer("alice", display_name="Alice", kind="human")
    store.upsert_peer("alice-old", display_name="Alice Old", kind="human")
    store.upsert_peer("bob", display_name="Bob", kind="ai")
    store.set_card(subject_peer_id="alice-old", observer_peer_id="bob", items=["Name: Alice"])

    result = store.merge_peer("alice-old", "alice")

    assert result["cards_touched"] == 1
    assert result["card_lines_added"] == 1
    assert store.get_card(subject_peer_id="alice", observer_peer_id="bob") == ["Name: Alice"]


def test_search_observer_related_finds_self_facts(tmp_path: Path) -> None:
    store = LocalMemoryStore(tmp_path / "memory.sqlite")
    store.initialize()
    store.upsert_peer("alice", display_name="Alice", kind="human")
    store.upsert_peer("bot", display_name="Bot", kind="ai")
    store.add_fact(
        subject_peer_id="bot",
        observer_peer_id="bot",
        content="Bot uses the default dashboard service on this box.",
        kind="note",
    )

    # Legacy subject-only search must not surface the observer's self-facts.
    legacy = store.search("dashboard service", peer_id="alice")
    assert legacy == []

    related = store.search("dashboard service", peer_id="alice", observer_peer_id="bot")
    assert len(related) == 1
    assert related[0]["subject_peer_id"] == "bot"


def test_build_context_resolves_subject_by_alias(tmp_path: Path) -> None:
    store = LocalMemoryStore(tmp_path / "memory.sqlite")
    store.initialize()
    store.upsert_peer("alice", display_name="Alice", kind="human")
    store.upsert_peer("bob", display_name="Bob", kind="ai")
    store.set_alias("telegram:1001", peer_id="alice", source="telegram", verified=True)
    store.set_card(
        subject_peer_id="alice",
        observer_peer_id="bob",
        items=["Name: Alice"],
    )
    store.add_fact(
        subject_peer_id="alice",
        observer_peer_id="bob",
        content="Alice prefers concise summaries.",
        kind="preference",
    )

    context = store.build_context(
        subject_peer_id="telegram:1001",
        observer_peer_id="bob",
    )

    assert "Subject peer: `alice`" in context
    assert "Name: Alice" in context
    assert "concise summaries" in context


def test_list_messages_tail_returns_most_recent(tmp_path: Path) -> None:
    store = LocalMemoryStore(tmp_path / "memory.sqlite")
    store.initialize()
    store.upsert_peer("alice", display_name="Alice", kind="human")
    store.upsert_session("telegram-dm-1001", profile_id="default", platform="telegram")
    for index in range(5):
        store.add_message(
            session_id="telegram-dm-1001",
            peer_id="alice",
            role="user",
            content=f"message {index}",
        )

    head = store.list_messages(session_id="telegram-dm-1001", limit=3)
    assert [m["content"] for m in head] == ["message 0", "message 1", "message 2"]

    tail = store.list_messages(session_id="telegram-dm-1001", limit=3, tail=True)
    assert [m["content"] for m in tail] == ["message 4", "message 3", "message 2"]


def test_add_fact_rejects_oversized_content(tmp_path: Path) -> None:
    store = LocalMemoryStore(tmp_path / "memory.sqlite")
    store.initialize()
    store.upsert_peer("alice", display_name="Alice", kind="human")
    store.upsert_peer("bob", display_name="Bob", kind="ai")

    try:
        store.add_fact(
            subject_peer_id="alice",
            observer_peer_id="bob",
            content="x" * (MAX_FACT_CHARS + 1),
        )
        raise AssertionError("expected ValueError")
    except ValueError as exc:
        assert str(exc) == (
            f"fact content exceeds {MAX_FACT_CHARS} characters ({MAX_FACT_CHARS + 1}); "
            "split it into shorter facts"
        )


def test_add_message_is_idempotent_on_source_message_id(tmp_path: Path) -> None:
    store = LocalMemoryStore(tmp_path / "memory.sqlite")
    store.initialize()
    store.upsert_peer("alice", display_name="Alice", kind="human")
    store.upsert_peer("bob", display_name="Bob", kind="ai")
    store.upsert_session("telegram-dm-1001", profile_id="default", platform="telegram")

    first = store.add_message(
        session_id="telegram-dm-1001",
        peer_id="alice",
        role="user",
        content="hello",
        source_message_id="turn:s1:t1:user",
    )
    retry = store.add_message(
        session_id="telegram-dm-1001",
        peer_id="alice",
        role="user",
        content="hello",
        source_message_id="turn:s1:t1:user",
    )

    assert first["id"] == retry["id"]
    assert len(store.list_messages(session_id="telegram-dm-1001")) == 1


def test_initialize_migrates_v1_database(tmp_path: Path) -> None:
    db_path = tmp_path / "memory.sqlite"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        create table meta(key text primary key, value text not null);
        create table profiles(
          id text primary key,
          display_name text,
          created_at text not null default (datetime('now'))
        );
        create table sessions(
          id text primary key,
          profile_id text not null,
          platform text,
          external_id text,
          title text,
          scope text not null default 'private',
          created_at text not null default (datetime('now')),
          updated_at text not null default (datetime('now')),
          metadata_json text not null default '{}'
        );
        insert into meta(key, value) values ('schema_version', '1');
        insert into profiles(id, display_name) values ('default', 'Default');
        """
    )
    conn.commit()
    conn.close()

    store = LocalMemoryStore(db_path)
    store.initialize()

    conn = store.connect()
    try:
        columns = {row[1] for row in conn.execute("pragma table_info(sessions)")}
        assert "reflected_to_message_id" in columns
        row = conn.execute("select value from meta where key = 'schema_version'").fetchone()
        assert row[0] == str(SCHEMA_VERSION)
    finally:
        conn.close()


def test_search_messages_returns_dated_hits_with_filters(tmp_path: Path) -> None:
    store = LocalMemoryStore(tmp_path / "memory.sqlite")
    store.initialize()
    store.upsert_peer("alice", display_name="Alice", kind="human")
    store.upsert_peer("bob", display_name="Bob", kind="ai")
    store.upsert_session(
        "sess-a",
        profile_id="default",
        platform="telegram",
        external_id="1001",
        title="Session A",
    )
    store.upsert_session(
        "sess-b",
        profile_id="default",
        platform="telegram",
        external_id="1002",
        title="Session B",
    )
    store.add_message(
        session_id="sess-a",
        peer_id="alice",
        role="user",
        content="The router firmware upgrade completed at 03:14.",
    )
    store.add_message(
        session_id="sess-b",
        peer_id="bob",
        role="assistant",
        content="Router upgrade logged.",
    )

    # Raw history is searchable, and every hit carries provenance: when,
    # where, and by whom it was said.
    hits = store.search_messages("firmware upgrade")
    assert len(hits) == 2
    assert all(hit["created_at"] for hit in hits)
    assert {hit["session_id"] for hit in hits} == {"sess-a", "sess-b"}
    assert all(hit["role"] in {"user", "assistant"} for hit in hits)

    scoped = store.search_messages("upgrade", session_id="sess-a")
    assert [hit["session_id"] for hit in scoped] == ["sess-a"]

    by_peer = store.search_messages("upgrade", peer_id="bob")
    assert all(hit["peer_id"] == "bob" for hit in by_peer)

    by_role = store.search_messages("upgrade", role="assistant")
    assert all(hit["role"] == "assistant" for hit in by_role)

    limited = store.search_messages("upgrade", limit=1)
    assert len(limited) == 1

    assert store.search_messages("zzz-no-such-token") == []


def _seed_message_store(tmp_path: Path) -> tuple[LocalMemoryStore, dict]:
    store = LocalMemoryStore(tmp_path / "memory.sqlite")
    store.initialize()
    store.upsert_peer("alice", display_name="Alice", kind="human")
    store.upsert_session(
        "sess-a",
        profile_id="default",
        platform="telegram",
        external_id="1001",
        title="Session A",
    )
    msg = store.add_message(
        session_id="sess-a",
        peer_id="alice",
        role="user",
        content="The deploy token was 9f3a2c1.",
    )
    store.add_fact(
        fact_id="alice_pref",
        subject_peer_id="alice",
        observer_peer_id="alice",
        content="Alice prefers local-first memory.",
        kind="preference",
        status="active",
    )
    return store, msg


def _empty_fts_indexes(store: LocalMemoryStore) -> None:
    """Simulate index loss: drop the FTS tables and recreate them empty.

    This is the state a corrupted or partially-restored database ends up
    in: base rows exist, the search index does not know about them.
    """
    from hermes_local_memory.schema import SCHEMA_SQL

    with store.transaction() as conn:
        conn.execute("drop table messages_fts")
        conn.execute("drop table facts_fts")
        conn.executescript(SCHEMA_SQL)


def test_detect_identity_drift_flags_ghost_peer_and_empty_user_alias(tmp_path: Path) -> None:
    store, _msg = _seed_message_store(tmp_path)
    store.set_alias("user", peer_id="alice", source="test", verified=True)

    # Healthy baseline: no drift patterns.
    assert store.detect_identity_drift() == []

    # Drift: an empty runtime peer registers with an alias of its own name.
    store.upsert_peer("tui-uid-1000", display_name="uid:1000", kind="human")
    store.set_alias("tui-uid-1000", peer_id="tui-uid-1000", source="tui", verified=True)
    checks = {w["check"] for w in store.detect_identity_drift()}
    assert "ghost_peer" in checks

    # Drift: the builtin user alias now points at the empty peer while
    # alice holds the subject-role memory.
    store.set_alias("user", peer_id="tui-uid-1000", source="test", verified=True)
    checks = {w["check"] for w in store.detect_identity_drift()}
    assert "builtin_alias_empty_peer" in checks


def test_fts_status_detects_gap_and_rebuild_fixes_silent_misses(tmp_path: Path) -> None:
    store, _msg = _seed_message_store(tmp_path)

    status = store.fts_status()
    assert status["healthy"] is True
    assert status["messages_gap"] == 0
    assert store.search_messages("9f3a2c1")

    _empty_fts_indexes(store)

    assert store.fts_status()["healthy"] is False
    assert store.fts_status()["messages_gap"] == 1
    # The failure mode is silent: the row exists but search misses it.
    assert store.search_messages("9f3a2c1") == []

    status = store.rebuild_fts()
    assert status["healthy"] is True
    assert store.search_messages("9f3a2c1")


def test_self_test_passes_on_healthy_store_and_flags_fts_gap(tmp_path: Path) -> None:
    store, _msg = _seed_message_store(tmp_path)
    store.set_alias("user", peer_id="alice", source="test", verified=True)

    result = store.self_test()
    assert result["ok"] is True
    by_check = {c["check"]: c for c in result["checks"]}
    assert by_check["schema_version"]["status"] == "pass"
    assert by_check["fts_integrity"]["status"] == "pass"
    assert by_check["identity_drift"]["status"] == "pass"
    assert by_check["builtin_alias:user"]["status"] == "pass"

    _empty_fts_indexes(store)

    result = store.self_test()
    assert result["ok"] is False
    by_check = {c["check"]: c for c in result["checks"]}
    assert by_check["fts_integrity"]["status"] == "fail"
    assert "rebuild-index" in by_check["fts_integrity"]["detail"]
