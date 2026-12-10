"""Tests for the v0.6.0 improvement set.

Covers: stop-word-filtered FTS query construction, first-class fact
supersession with provenance (schema v3 migration + Store.supersede_fact),
the supersede-links doctor check, the supersede-fact CLI command, and the
packaged usage skill registration.
"""
from __future__ import annotations

import importlib.util
import json
import sqlite3
from pathlib import Path

import pytest

from hermes_local_memory.cli import main
from hermes_local_memory.hermes_plugin import write_plugin_shim
from hermes_local_memory.schema import SCHEMA_VERSION
from hermes_local_memory.store import LocalMemoryStore, _fts_match_query


def _store(tmp_path: Path) -> LocalMemoryStore:
    store = LocalMemoryStore(tmp_path / "memory.sqlite")
    store.initialize()
    store.upsert_peer("alice", display_name="Alice", kind="human")
    store.upsert_peer("hermes", display_name="Hermes", kind="ai")
    return store


# -- FTS query construction -------------------------------------------------------------------


def test_fts_match_query_drops_stopwords() -> None:
    assert _fts_match_query("what was the router firmware") == '"router" OR "firmware"'


def test_fts_match_query_stopword_only_query_falls_back_to_raw_terms() -> None:
    # A stop-word-only query must still return something, never nothing.
    assert _fts_match_query("the of") == '"the" OR "of"'


def test_fts_match_query_empty_query() -> None:
    assert _fts_match_query("") == '""'
    assert _fts_match_query("   ") == '""'


def test_fts_match_query_strips_edge_punctuation() -> None:
    assert _fts_match_query("router.") == '"router"'
    assert _fts_match_query("(firmware)") == '"firmware"'


def test_fts_match_query_drops_single_character_tokens() -> None:
    assert _fts_match_query("a router") == '"router"'


def test_fts_match_query_keeps_identifier_tokens() -> None:
    assert _fts_match_query("PR#4417 fact_abc123") == '"PR#4417" OR "fact_abc123"'


def test_search_and_search_messages_handle_natural_language_queries(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.add_fact(
        subject_peer_id="alice",
        observer_peer_id="hermes",
        content="Router firmware updated to 1.2.3 on 2026-12-01",
        fact_id="fact_fw",
    )
    with store.transaction() as conn:
        conn.execute(
            "insert into sessions (id, profile_id, title) values ('s1', 'default', 'test')"
        )
    store.add_message(
        session_id="s1",
        peer_id="alice",
        role="user",
        content="Please flash the router firmware to 1.2.3 tonight",
    )
    fact_hits = store.search("what was the router firmware version", peer_id="alice")
    assert [hit["id"] for hit in fact_hits] == ["fact_fw"]
    msg_hits = store.search_messages("what did I ask about the router firmware")
    assert len(msg_hits) == 1
    assert msg_hits[0]["content"].startswith("Please flash")


# -- Supersession ------------------------------------------------------------------------------


def _old_and_new_facts(store: LocalMemoryStore) -> tuple[str, str]:
    store.add_fact(
        subject_peer_id="alice",
        observer_peer_id="hermes",
        content="Router LAN IP is 10.0.0.1",
        fact_id="fact_old",
    )
    store.add_fact(
        subject_peer_id="alice",
        observer_peer_id="hermes",
        content="Router LAN IP is 10.0.0.9",
        fact_id="fact_new",
    )
    return "fact_old", "fact_new"


def test_supersede_retires_old_fact_with_provenance(tmp_path: Path) -> None:
    store = _store(tmp_path)
    old_id, new_id = _old_and_new_facts(store)
    result = store.supersede_fact(old_id, new_id)
    assert result == {
        "superseded": "fact_old",
        "superseded_by": "fact_new",
        "previous_status": "active",
    }
    old = store.get_fact(old_id)
    assert old is not None
    assert old["status"] == "superseded"
    assert old["superseded_by_fact_id"] == new_id
    new = store.get_fact(new_id)
    assert new is not None
    assert new["status"] == "active"
    assert new["superseded_by_fact_id"] is None
    # Only the current value is surfaced by search and context injection.
    hits = store.search("router lan ip", peer_id="alice")
    assert [hit["id"] for hit in hits] == [new_id]
    context = store.build_context(subject_peer_id="alice", observer_peer_id="hermes")
    assert "10.0.0.9" in context
    assert "10.0.0.1" not in context


def test_supersede_chain_points_at_newest_successor(tmp_path: Path) -> None:
    store = _store(tmp_path)
    old_id, new_id = _old_and_new_facts(store)
    store.supersede_fact(old_id, new_id)
    store.add_fact(
        subject_peer_id="alice",
        observer_peer_id="hermes",
        content="Router LAN IP is 10.0.0.42",
        fact_id="fact_newer",
    )
    result = store.supersede_fact(old_id, "fact_newer")
    assert result["previous_status"] == "superseded"
    old = store.get_fact(old_id)
    assert old is not None
    assert old["superseded_by_fact_id"] == "fact_newer"


def test_supersede_validation_errors(tmp_path: Path) -> None:
    store = _store(tmp_path)
    old_id, new_id = _old_and_new_facts(store)
    store.add_fact(
        subject_peer_id="alice",
        observer_peer_id="hermes",
        content="Draft value not yet active",
        status="candidate",
        fact_id="fact_cand",
    )
    with pytest.raises(ValueError, match="unknown fact id: fact_ghost"):
        store.supersede_fact("fact_ghost", new_id)
    with pytest.raises(ValueError, match="unknown fact id: fact_ghost"):
        store.supersede_fact(old_id, "fact_ghost")
    with pytest.raises(ValueError, match="cannot supersede itself"):
        store.supersede_fact(old_id, old_id)
    with pytest.raises(ValueError, match="must be active"):
        store.supersede_fact(old_id, "fact_cand")
    store.update_fact_status(old_id, "retracted")
    with pytest.raises(ValueError, match="retracted"):
        store.supersede_fact(old_id, new_id)


def test_format_fact_line_renders_supersession_lineage(tmp_path: Path) -> None:
    store = _store(tmp_path)
    old_id, new_id = _old_and_new_facts(store)
    store.supersede_fact(old_id, new_id)
    line = store._format_fact_line(store.get_fact(old_id))  # noqa: SLF001
    assert f"superseded_by={new_id}" in line


# -- Schema v3 migration ------------------------------------------------------------------------

_V2_FACTS_DDL = """
create table meta (key text primary key, value text not null);
insert into meta(key, value) values ('schema_version', '2');
create table facts (
  id text primary key,
  subject_peer_id text not null,
  observer_peer_id text not null,
  scope text not null default 'global',
  scope_id text,
  kind text not null default 'note',
  content text not null,
  confidence real not null default 1.0,
  status text not null default 'active',
  source text not null default 'manual',
  evidence_json text not null default '[]',
  created_at text not null default (datetime('now')),
  updated_at text not null default (datetime('now'))
);
insert into facts (id, subject_peer_id, observer_peer_id, content)
values ('fact_legacy', 'p_legacy', 'p_legacy2', 'pre-migration fact');
"""


def test_migration_v2_to_v3_is_additive_idempotent_and_usable(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.sqlite"
    con = sqlite3.connect(db_path)
    con.executescript(_V2_FACTS_DDL)
    con.commit()
    con.close()

    store = LocalMemoryStore(db_path)
    store.initialize()

    con = sqlite3.connect(db_path)
    columns = {row[1] for row in con.execute("pragma table_info(facts)")}
    version = con.execute("select value from meta where key = 'schema_version'").fetchone()[0]
    con.close()
    assert "superseded_by_fact_id" in columns
    assert version == str(SCHEMA_VERSION) == "3"

    # The pre-migration row survives untouched.
    legacy = store.get_fact("fact_legacy")
    assert legacy is not None
    assert legacy["content"] == "pre-migration fact"
    assert legacy["superseded_by_fact_id"] is None

    # A second initialize() is a no-op.
    store.initialize()

    # The migrated store is fully usable: peers, facts, supersession.
    store.upsert_peer("alice", display_name="Alice", kind="human")
    store.upsert_peer("hermes", display_name="Hermes", kind="ai")
    store.add_fact(
        subject_peer_id="alice",
        observer_peer_id="hermes",
        content="old value",
        fact_id="fact_a",
    )
    store.add_fact(
        subject_peer_id="alice",
        observer_peer_id="hermes",
        content="new value",
        fact_id="fact_b",
    )
    store.supersede_fact("fact_a", "fact_b")
    assert store.get_fact("fact_a")["status"] == "superseded"


# -- Doctor -------------------------------------------------------------------------------------


def test_doctor_reports_supersede_links(tmp_path: Path) -> None:
    store = _store(tmp_path)
    old_id, new_id = _old_and_new_facts(store)

    result = store.self_test()
    check = next(c for c in result["checks"] if c["check"] == "supersede_links")
    assert check["status"] == "pass"
    assert "0 superseded fact(s)" in check["detail"]

    store.supersede_fact(old_id, new_id)
    result = store.self_test()
    check = next(c for c in result["checks"] if c["check"] == "supersede_links")
    assert check["status"] == "pass"
    assert "1 superseded fact(s)" in check["detail"]

    # A link pointing at a missing successor is a warning, not a hard failure.
    with store.transaction() as conn:
        conn.execute(
            "update facts set superseded_by_fact_id = 'fact_ghost' where id = ?",
            (old_id,),
        )
    result = store.self_test()
    check = next(c for c in result["checks"] if c["check"] == "supersede_links")
    assert check["status"] == "warn"
    assert "broken link" in check["detail"]
    assert result["ok"] is True


# -- CLI ------------------------------------------------------------------------------------------


def test_cli_supersede_fact_json_and_errors(tmp_path: Path, capsys) -> None:  # noqa: ANN001
    store = _store(tmp_path)
    _old_and_new_facts(store)
    db = str(tmp_path / "memory.sqlite")

    assert main(["--db", db, "supersede-fact", "fact_old", "fact_new"]) == 0
    out = capsys.readouterr().out
    assert "superseded fact_old by fact_new" in out

    assert main(["--db", db, "supersede-fact", "--json", "fact_old", "fact_new"]) == 0
    payload = json.loads(capsys.readouterr().out)
    # Chains are allowed: superseding an already-superseded fact re-points the
    # link at the newest successor.
    assert payload == {
        "superseded": "fact_old",
        "superseded_by": "fact_new",
        "previous_status": "superseded",
    }

    assert main(["--db", db, "supersede-fact", "fact_old", "fact_ghost"]) == 1
    assert "unknown fact id" in capsys.readouterr().out


# -- Packaged usage skill -------------------------------------------------------------------------


class _RegisterCtx:
    def __init__(self) -> None:
        self.skills: dict[str, Path] = {}
        self.provider = None

    def register_memory_provider(self, provider) -> None:  # noqa: ANN001
        self.provider = provider

    def register_skill(self, name: str, path) -> None:  # noqa: ANN001
        self.skills[name] = Path(path)


def test_shim_registers_maintenance_and_usage_skills(tmp_path: Path) -> None:
    plugin_dir = tmp_path / "plugins" / "local_memory"
    shim_path = write_plugin_shim(plugin_dir, package_root=Path.cwd() / "src")
    content = shim_path.read_text(encoding="utf-8")
    assert "local-memory-usage" in content
    assert 'register_skill("usage"' in content

    spec = importlib.util.spec_from_file_location("local_memory_shim_test", shim_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    ctx = _RegisterCtx()
    module.register(ctx)
    assert set(ctx.skills) == {"maintenance", "usage"}
    assert ctx.skills["usage"].is_file()
    usage_text = ctx.skills["usage"].read_text(encoding="utf-8")
    assert "memory_search_messages" in usage_text
    assert "local-memory-usage" in usage_text


def test_packaged_usage_skill_frontmatter() -> None:
    skill_path = Path(__file__).resolve().parents[1] / "skills" / "local-memory-usage" / "SKILL.md"
    text = skill_path.read_text(encoding="utf-8")
    assert text.startswith("---\n")
    assert "name: local-memory-usage" in text
    assert "memory_search_messages" in text
    assert "superseded" in text.lower()