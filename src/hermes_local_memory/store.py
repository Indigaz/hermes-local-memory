from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from hermes_local_memory.schema import SCHEMA_SQL, SCHEMA_VERSION

MAX_FACT_CHARS = 2000

# Stop words dropped when building FTS MATCH expressions: they match nearly
# every document, so OR-joining them adds noise rows and dilutes BM25
# ranking. Adopted from the roborick/hermes-vault-memory bake-off, where
# keyword search's measured weak spot is paraphrased, stop-word-heavy
# queries (round 6: vault 30% on paraphrased questions at its own depth).
_FTS_STOPWORDS = frozenset(
    [
        "a", "an", "and", "are", "as", "at", "be", "been", "but", "by", "can",
        "could", "did", "do", "does", "for", "from", "had", "has", "have", "how",
        "i", "if", "in", "into", "is", "it", "its", "of", "on", "or", "our",
        "over", "should", "so", "than", "that", "the", "their", "them", "then",
        "there", "these", "they", "this", "to", "under", "up", "was", "we",
        "were", "what", "when", "where", "which", "who", "whom", "why", "will",
        "with", "would", "you", "your", "about", "after", "before", "give",
        "gave", "get", "got", "use", "used", "using", "via", "done", "any",
        "all", "also", "exactly",
    ]
)

_TOKEN_EDGES = "\"'.,;:!?()[]{}#*"


def _fts_match_query(query: str) -> str:
    """Build an FTS5 MATCH expression: quoted content terms, OR-joined.

    Stop words and 1-character tokens are dropped (they match everything and
    only add BM25 noise); edge punctuation is stripped so ``router.`` still
    matches ``router``. If every token is a stop word, the raw terms are
    kept -- a stop-word-only query still returns something, never nothing.
    """
    raw = [term for term in query.split() if term.strip()]
    terms: list[str] = []
    for term in raw:
        token = term.strip(_TOKEN_EDGES)
        if len(token) < 2 or token.lower() in _FTS_STOPWORDS:
            continue
        terms.append(token.replace('"', '""'))
    if not terms:
        terms = [term.replace('"', '""') for term in raw]
    if not terms:
        return '""'
    return " OR ".join(f'"{term}"' for term in terms)


class LocalMemoryStore:
    """SQLite-backed local memory store.

    The store is intentionally small and explicit: raw messages are immutable-ish
    history, facts/cards/summaries are inspectable derived layers, and aliases
    are first-class identity data.
    """

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)

    def initialize(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as conn:
            conn.executescript(SCHEMA_SQL)
            self._apply_migrations(conn)
            conn.execute(
                "update meta set value = ? where key = 'schema_version'",
                (str(SCHEMA_VERSION),),
            )

    def _apply_migrations(self, conn: sqlite3.Connection) -> None:
        """Apply additive migrations for pre-v3 databases (idempotent)."""
        session_columns = {
            row[1]
            for row in conn.execute("pragma table_info(sessions)").fetchall()
        }
        if "reflected_to_message_id" not in session_columns:
            conn.execute("alter table sessions add column reflected_to_message_id integer")
        fact_columns = {
            row[1]
            for row in conn.execute("pragma table_info(facts)").fetchall()
        }
        if "superseded_by_fact_id" not in fact_columns:
            conn.execute("alter table facts add column superseded_by_fact_id text")
        conn.execute(
            """
            create index if not exists facts_superseded_by_fact_id_idx
            on facts(superseded_by_fact_id)
            where superseded_by_fact_id is not null
            """
        )

    def connect(self, timeout: float = 30.0) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=timeout)
        conn.row_factory = sqlite3.Row
        conn.execute("pragma foreign_keys = on")
        conn.execute("pragma synchronous = normal")
        return conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Open a short-lived connection, commit/rollback, and always close."""
        conn = self.connect()
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
        return dict(row) if row is not None else None

    @staticmethod
    def _json(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    @staticmethod
    def _new_id(prefix: str) -> str:
        return f"{prefix}_{uuid.uuid4().hex[:16]}"

    def get_profile(self, profile_id: str) -> dict[str, Any] | None:
        with self.transaction() as conn:
            row = conn.execute("select * from profiles where id = ?", (profile_id,)).fetchone()
            return self._row_to_dict(row)

    def upsert_peer(
        self,
        peer_id: str,
        *,
        display_name: str,
        kind: str,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self.transaction() as conn:
            conn.execute(
                """
                insert into peers(id, display_name, kind, metadata_json)
                values (?, ?, ?, ?)
                on conflict(id) do update set
                  display_name = excluded.display_name,
                  kind = excluded.kind,
                  metadata_json = excluded.metadata_json
                """,
                (peer_id, display_name, kind, self._json(metadata or {})),
            )
            row = conn.execute("select * from peers where id = ?", (peer_id,)).fetchone()
            assert row is not None
            return dict(row)

    def set_alias(
        self,
        alias: str,
        *,
        peer_id: str,
        source: str | None = None,
        confidence: float = 1.0,
        verified: bool = False,
    ) -> dict[str, Any]:
        with self.transaction() as conn:
            conn.execute(
                """
                insert into peer_aliases(alias, peer_id, source, confidence, verified)
                values (?, ?, ?, ?, ?)
                on conflict(alias) do update set
                  peer_id = excluded.peer_id,
                  source = excluded.source,
                  confidence = excluded.confidence,
                  verified = excluded.verified
                """,
                (alias, peer_id, source, confidence, int(verified)),
            )
            row = conn.execute("select * from peer_aliases where alias = ?", (alias,)).fetchone()
            assert row is not None
            return dict(row)

    def get_alias(self, alias: str) -> dict[str, Any] | None:
        with self.transaction() as conn:
            row = conn.execute("select * from peer_aliases where alias = ?", (alias,)).fetchone()
            return self._row_to_dict(row)

    def resolve_peer(self, peer_or_alias: str) -> dict[str, Any] | None:
        with self.transaction() as conn:
            row = conn.execute("select * from peers where id = ?", (peer_or_alias,)).fetchone()
            if row is not None:
                return dict(row)
            row = conn.execute(
                """
                select p.*
                from peer_aliases a
                join peers p on p.id = a.peer_id
                where a.alias = ?
                """,
                (peer_or_alias,),
            ).fetchone()
            return self._row_to_dict(row)

    def merge_peer(
        self,
        source_peer_id: str,
        target_peer_id: str,
        *,
        keep_source_alias: bool = False,
        source: str = "peer-merge",
    ) -> dict[str, Any]:
        if source_peer_id == target_peer_id:
            return {
                "source_peer_id": source_peer_id,
                "target_peer_id": target_peer_id,
                "deleted": False,
            }
        with self.transaction() as conn:
            source_peer = conn.execute(
                "select * from peers where id = ?",
                (source_peer_id,),
            ).fetchone()
            target = conn.execute("select * from peers where id = ?", (target_peer_id,)).fetchone()
            if source_peer is None:
                return {
                    "source_peer_id": source_peer_id,
                    "target_peer_id": target_peer_id,
                    "deleted": False,
                }
            if target is None:
                raise ValueError(f"unknown target peer id: {target_peer_id}")
            counts = {
                "aliases": conn.execute(
                    "select count(*) from peer_aliases where peer_id = ?",
                    (source_peer_id,),
                ).fetchone()[0],
                "messages": conn.execute(
                    "select count(*) from messages where peer_id = ?",
                    (source_peer_id,),
                ).fetchone()[0],
                "session_peers": conn.execute(
                    "select count(*) from session_peers where peer_id = ?",
                    (source_peer_id,),
                ).fetchone()[0],
                "subject_facts": conn.execute(
                    "select count(*) from facts where subject_peer_id = ?",
                    (source_peer_id,),
                ).fetchone()[0],
                "observer_facts": conn.execute(
                    "select count(*) from facts where observer_peer_id = ?",
                    (source_peer_id,),
                ).fetchone()[0],
                "subject_cards": conn.execute(
                    "select count(*) from cards where subject_peer_id = ?",
                    (source_peer_id,),
                ).fetchone()[0],
                "observer_cards": conn.execute(
                    "select count(*) from cards where observer_peer_id = ?",
                    (source_peer_id,),
                ).fetchone()[0],
            }
            conn.execute(
                "update peer_aliases set peer_id = ? where peer_id = ?",
                (target_peer_id, source_peer_id),
            )
            conn.execute(
                "update messages set peer_id = ? where peer_id = ?",
                (target_peer_id, source_peer_id),
            )
            for row in conn.execute(
                "select session_id, role from session_peers where peer_id = ?",
                (source_peer_id,),
            ).fetchall():
                conn.execute(
                    """
                    insert or ignore into session_peers(session_id, peer_id, role)
                    values (?, ?, ?)
                    """,
                    (row["session_id"], target_peer_id, row["role"]),
                )
            conn.execute("delete from session_peers where peer_id = ?", (source_peer_id,))
            conn.execute(
                "update facts set subject_peer_id = ? where subject_peer_id = ?",
                (target_peer_id, source_peer_id),
            )
            conn.execute(
                "update facts set observer_peer_id = ? where observer_peer_id = ?",
                (target_peer_id, source_peer_id),
            )
            cards_touched = 0
            card_lines_added = 0
            source_cards = conn.execute(
                """
                select subject_peer_id, observer_peer_id, scope, scope_id, content_json
                from cards
                where subject_peer_id = ? or observer_peer_id = ?
                """,
                (source_peer_id, source_peer_id),
            ).fetchall()
            for card_row in source_cards:
                target_subject = (
                    target_peer_id
                    if card_row["subject_peer_id"] == source_peer_id
                    else card_row["subject_peer_id"]
                )
                target_observer = (
                    target_peer_id
                    if card_row["observer_peer_id"] == source_peer_id
                    else card_row["observer_peer_id"]
                )
                existing_row = conn.execute(
                    """
                    select content_json from cards
                    where subject_peer_id = ? and observer_peer_id = ?
                      and scope = ? and scope_id = ?
                    """,
                    (
                        target_subject,
                        target_observer,
                        card_row["scope"],
                        card_row["scope_id"],
                    ),
                ).fetchone()
                existing_items: list[str] = (
                    json.loads(existing_row["content_json"] or "[]")
                    if existing_row is not None
                    else []
                )
                source_items: list[str] = json.loads(card_row["content_json"] or "[]")
                merged_items = [*existing_items]
                for item in source_items:
                    if item not in merged_items:
                        merged_items.append(item)
                card_lines_added += len(merged_items) - len(existing_items)
                conn.execute(
                    """
                    insert into cards(
                      subject_peer_id, observer_peer_id, scope, scope_id, content_json
                    ) values (?, ?, ?, ?, ?)
                    on conflict(subject_peer_id, observer_peer_id, scope, scope_id)
                    do update set
                      content_json = excluded.content_json,
                      updated_at = datetime('now')
                    """,
                    (
                        target_subject,
                        target_observer,
                        card_row["scope"],
                        card_row["scope_id"],
                        self._json(merged_items),
                    ),
                )
                cards_touched += 1
            conn.execute(
                "delete from cards where subject_peer_id = ? or observer_peer_id = ?",
                (source_peer_id, source_peer_id),
            )
            conn.execute("delete from peers where id = ?", (source_peer_id,))
            if keep_source_alias:
                conn.execute(
                    """
                    insert into peer_aliases(alias, peer_id, source, confidence, verified)
                    values (?, ?, ?, ?, ?)
                    on conflict(alias) do update set
                      peer_id = excluded.peer_id,
                      source = excluded.source,
                      confidence = excluded.confidence,
                      verified = excluded.verified
                    """,
                    (source_peer_id, target_peer_id, source, 1.0, 1),
                )
            return {
                "source_peer_id": source_peer_id,
                "target_peer_id": target_peer_id,
                "deleted": True,
                "source_alias_added": keep_source_alias,
                "moved": counts,
                "cards_touched": cards_touched,
                "card_lines_added": card_lines_added,
            }

    def update_peer_metadata(
        self,
        peer_id: str,
        updates: dict[str, Any],
    ) -> dict[str, Any]:
        """Merge key/value updates into a peer's metadata_json (raises if unknown)."""
        with self.transaction() as conn:
            row = conn.execute("select * from peers where id = ?", (peer_id,)).fetchone()
            if row is None:
                raise KeyError(f"peer not found: {peer_id}")
            metadata: dict[str, Any] = json.loads(row["metadata_json"] or "{}")
            metadata.update(updates)
            conn.execute(
                "update peers set metadata_json = ? where id = ?",
                (self._json(metadata), peer_id),
            )
            fresh = conn.execute("select * from peers where id = ?", (peer_id,)).fetchone()
            assert fresh is not None
            return dict(fresh)

    def upsert_session(
        self,
        session_id: str,
        *,
        profile_id: str = "default",
        platform: str | None = None,
        external_id: str | None = None,
        title: str | None = None,
        scope: str = "private",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self.transaction() as conn:
            conn.execute(
                "insert or ignore into profiles(id, display_name) values (?, ?)",
                (profile_id, profile_id.title()),
            )
            conn.execute(
                """
                insert into sessions(
                  id, profile_id, platform, external_id, title, scope, metadata_json
                ) values (?, ?, ?, ?, ?, ?, ?)
                on conflict(id) do update set
                  profile_id = excluded.profile_id,
                  platform = excluded.platform,
                  external_id = excluded.external_id,
                  title = excluded.title,
                  scope = excluded.scope,
                  metadata_json = excluded.metadata_json,
                  updated_at = datetime('now')
                """,
                (
                    session_id,
                    profile_id,
                    platform,
                    external_id,
                    title,
                    scope,
                    self._json(metadata or {}),
                ),
            )
            row = conn.execute("select * from sessions where id = ?", (session_id,)).fetchone()
            assert row is not None
            return dict(row)

    def set_session_reflected_to(self, session_id: str, message_id: int) -> None:
        """Advance the session's reflection checkpoint monotonically."""
        with self.transaction() as conn:
            conn.execute(
                """
                update sessions
                set reflected_to_message_id = max(coalesce(reflected_to_message_id, 0), ?),
                    updated_at = datetime('now')
                where id = ?
                """,
                (message_id, session_id),
            )

    def session_reflected_to(self, session_id: str) -> int:
        with self.transaction() as conn:
            row = conn.execute(
                """
                select coalesce(reflected_to_message_id, 0) as reflected_to
                from sessions where id = ?
                """,
                (session_id,),
            ).fetchone()
            return int(row["reflected_to"]) if row is not None else 0

    def add_message(
        self,
        *,
        session_id: str,
        peer_id: str,
        role: str,
        content: str,
        source_message_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self.transaction() as conn:
            conn.execute(
                """
                insert or ignore into session_peers(session_id, peer_id, role)
                values (?, ?, ?)
                """,
                (session_id, peer_id, "assistant" if role == "assistant" else "participant"),
            )
            cur = conn.execute(
                """
                insert or ignore into messages(
                  session_id, peer_id, role, content, source_message_id, metadata_json
                ) values (?, ?, ?, ?, ?, ?)
                """,
                (session_id, peer_id, role, content, source_message_id, self._json(metadata or {})),
            )
            if cur.lastrowid is not None and cur.lastrowid > 0:
                row = conn.execute(
                    "select * from messages where id = ?",
                    (cur.lastrowid,),
                ).fetchone()
            else:
                # Duplicate source_message_id (e.g. a retried turn sync):
                # return the existing row so callers can rely on idempotency.
                row = conn.execute(
                    "select * from messages where source_message_id = ? and session_id = ?",
                    (source_message_id, session_id),
                ).fetchone()
            assert row is not None
            return dict(row)

    def add_fact(
        self,
        *,
        subject_peer_id: str,
        observer_peer_id: str,
        content: str,
        scope: str = "global",
        scope_id: str | None = None,
        kind: str = "note",
        confidence: float = 1.0,
        status: str = "active",
        source: str = "manual",
        evidence_message_ids: list[int] | None = None,
        fact_id: str | None = None,
    ) -> dict[str, Any]:
        if len(content) > MAX_FACT_CHARS:
            raise ValueError(
                f"fact content exceeds {MAX_FACT_CHARS} characters ({len(content)}); "
                "split it into shorter facts"
            )
        fact_id = fact_id or self._new_id("fact")
        evidence = evidence_message_ids or []
        with self.transaction() as conn:
            conn.execute(
                """
                insert into facts(
                  id, subject_peer_id, observer_peer_id, scope, scope_id, kind, content,
                  confidence, status, source, evidence_json
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fact_id,
                    subject_peer_id,
                    observer_peer_id,
                    scope,
                    scope_id,
                    kind,
                    content,
                    confidence,
                    status,
                    source,
                    self._json(evidence),
                ),
            )
            row = conn.execute("select * from facts where id = ?", (fact_id,)).fetchone()
            assert row is not None
            return self._hydrate_fact(row)

    def _hydrate_fact(self, row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        data["evidence_message_ids"] = json.loads(data.pop("evidence_json") or "[]")
        return data

    def get_fact(self, fact_id: str) -> dict[str, Any] | None:
        with self.transaction() as conn:
            row = conn.execute("select * from facts where id = ?", (fact_id,)).fetchone()
            return self._hydrate_fact(row) if row is not None else None

    def update_fact_status(self, fact_id: str, status: str) -> dict[str, Any]:
        with self.transaction() as conn:
            conn.execute(
                """
                update facts
                set status = ?, updated_at = datetime('now')
                where id = ?
                """,
                (status, fact_id),
            )
            row = conn.execute("select * from facts where id = ?", (fact_id,)).fetchone()
            if row is None:
                raise KeyError(f"fact not found: {fact_id}")
            return self._hydrate_fact(row)

    def list_peers(self) -> list[dict[str, Any]]:
        with self.transaction() as conn:
            rows = conn.execute(
                "select * from peers order by display_name collate nocase, id"
            ).fetchall()
            return [dict(row) for row in rows]

    def list_aliases(self) -> list[dict[str, Any]]:
        with self.transaction() as conn:
            rows = conn.execute("select * from peer_aliases order by alias").fetchall()
            return [dict(row) for row in rows]

    def list_sessions(self) -> list[dict[str, Any]]:
        with self.transaction() as conn:
            rows = conn.execute("select * from sessions order by updated_at desc, id").fetchall()
            return [dict(row) for row in rows]

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        with self.transaction() as conn:
            row = conn.execute("select * from sessions where id = ?", (session_id,)).fetchone()
            return self._row_to_dict(row)

    def list_session_participants(self, session_id: str) -> list[dict[str, Any]]:
        with self.transaction() as conn:
            rows = conn.execute(
                """
                select sp.session_id, sp.peer_id, sp.role, p.display_name, p.kind
                from session_peers sp
                join peers p on p.id = sp.peer_id
                where sp.session_id = ? and sp.left_at is null
                order by sp.role, p.display_name collate nocase, p.id
                """,
                (session_id,),
            ).fetchall()
            return [dict(row) for row in rows]

    def list_cards(
        self,
        *,
        subject_peer_id: str | None = None,
        observer_peer_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses = []
        params: list[Any] = []
        if subject_peer_id:
            clauses.append("subject_peer_id = ?")
            params.append(subject_peer_id)
        if observer_peer_id:
            clauses.append("observer_peer_id = ?")
            params.append(observer_peer_id)
        where = f"where {' and '.join(clauses)}" if clauses else ""
        params.append(limit)
        with self.transaction() as conn:
            rows = conn.execute(
                f"""
                select * from cards
                {where}
                order by updated_at desc, subject_peer_id, observer_peer_id
                limit ?
                """,
                params,
            ).fetchall()
        result = []
        for row in rows:
            data = dict(row)
            data["items"] = json.loads(data.pop("content_json") or "[]")
            result.append(data)
        return result

    def list_messages(
        self,
        *,
        session_id: str | None = None,
        peer_id: str | None = None,
        limit: int = 50,
        tail: bool = False,
    ) -> list[dict[str, Any]]:
        clauses = []
        params: list[Any] = []
        if session_id:
            clauses.append("session_id = ?")
            params.append(session_id)
        if peer_id:
            clauses.append("peer_id = ?")
            params.append(peer_id)
        where = f"where {' and '.join(clauses)}" if clauses else ""
        params.append(limit)
        with self.transaction() as conn:
            rows = conn.execute(
                f"""
                select * from messages
                {where}
                order by id {'desc' if tail else 'asc'}
                limit ?
                """,
                params,
            ).fetchall()
            return [dict(row) for row in rows]

    def list_messages_after(
        self,
        *,
        session_id: str,
        after_message_id: int = 0,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        with self.transaction() as conn:
            rows = conn.execute(
                """
                select * from messages
                where session_id = ? and id > ?
                order by id asc
                limit ?
                """,
                (session_id, after_message_id, limit),
            ).fetchall()
            return [dict(row) for row in rows]

    def count_messages_after(self, *, session_id: str, after_message_id: int = 0) -> int:
        with self.transaction() as conn:
            row = conn.execute(
                """
                select count(*) as count
                from messages
                where session_id = ? and id > ?
                """,
                (session_id, after_message_id),
            ).fetchone()
            return int(row["count"] if row is not None else 0)

    def list_facts(
        self,
        *,
        peer_id: str | None = None,
        observer_peer_id: str | None = None,
        status: str | None = "active",
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses = []
        params: list[Any] = []
        if peer_id:
            clauses.append("subject_peer_id = ?")
            params.append(peer_id)
        if observer_peer_id:
            clauses.append("observer_peer_id = ?")
            params.append(observer_peer_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f"where {' and '.join(clauses)}" if clauses else ""
        params.append(limit)
        with self.transaction() as conn:
            rows = conn.execute(
                f"""
                select * from facts
                {where}
                order by updated_at desc, created_at desc, id
                limit ?
                """,
                params,
            ).fetchall()
            return [self._hydrate_fact(row) for row in rows]

    def count_facts(
        self,
        *,
        peer_id: str | None = None,
        observer_peer_id: str | None = None,
        status: str | None = None,
    ) -> int:
        clauses = []
        params: list[Any] = []
        if peer_id:
            clauses.append("subject_peer_id = ?")
            params.append(peer_id)
        if observer_peer_id:
            clauses.append("observer_peer_id = ?")
            params.append(observer_peer_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f"where {' and '.join(clauses)}" if clauses else ""
        with self.transaction() as conn:
            row = conn.execute(
                f"select count(*) as count from facts {where}",
                params,
            ).fetchone()
            return int(row["count"]) if row is not None else 0

    def search(
        self,
        query: str,
        *,
        peer_id: str | None = None,
        observer_peer_id: str | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        # Stop-word-filtered, quoted, OR-joined terms (see _fts_match_query).
        fts_query = _fts_match_query(query)
        with self.transaction() as conn:
            params: list[Any] = [fts_query]
            where_peer = ""
            if observer_peer_id is not None:
                # Observer-scoped search: facts recorded by this observer, about
                # the given peer or about the observer itself (self-facts).
                if peer_id:
                    where_peer = (
                        "and f.observer_peer_id = ? "
                        "and (f.subject_peer_id = ? or f.subject_peer_id = ?)"
                    )
                    params.extend([observer_peer_id, peer_id, observer_peer_id])
                else:
                    where_peer = "and f.observer_peer_id = ?"
                    params.append(observer_peer_id)
            elif peer_id:
                where_peer = "and f.subject_peer_id = ?"
                params.append(peer_id)
            params.append(limit)
            rows = conn.execute(
                f"""
                select f.*
                from facts_fts x
                join facts f on f.rowid = x.rowid
                where facts_fts match ?
                  and f.status = 'active'
                  {where_peer}
                order by bm25(facts_fts)
                limit ?
                """,
                params,
            ).fetchall()
            return [self._hydrate_fact(row) for row in rows]

    def search_messages(
        self,
        query: str,
        *,
        session_id: str | None = None,
        peer_id: str | None = None,
        role: str | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Full-text search over the raw message history (messages_fts).

        Raw history is the durable ground truth; facts are a distilled view
        of it that can paraphrase away exact identifiers, numbers, and dates.
        Hits carry session, peer, role, and created_at so callers can see
        when and where each hit occurred and prefer the latest occurrence.
        Results are ordered by bm25 relevance.
        """
        # Same stop-word-filtered quoting/OR strategy as search().
        fts_query = _fts_match_query(query)
        with self.transaction() as conn:
            params: list[Any] = [fts_query]
            where_filters = ""
            if session_id is not None:
                where_filters += " and m.session_id = ?"
                params.append(session_id)
            if peer_id is not None:
                where_filters += " and m.peer_id = ?"
                params.append(peer_id)
            if role is not None:
                where_filters += " and m.role = ?"
                params.append(role)
            params.append(limit)
            rows = conn.execute(
                f"""
                select m.id, m.session_id, m.peer_id, m.role, m.content,
                       m.created_at, m.source_message_id
                from messages_fts x
                join messages m on m.id = x.rowid
                where messages_fts match ?
                {where_filters}
                order by bm25(messages_fts)
                limit ?
                """,
                params,
            ).fetchall()
            return [dict(row) for row in rows]

    def supersede_fact(self, old_fact_id: str, new_fact_id: str) -> dict[str, Any]:
        """Retire ``old_fact_id`` in favor of ``new_fact_id``, keeping provenance.

        The old fact keeps its row (auditable history) but leaves the active
        set, and ``superseded_by_fact_id`` records which fact replaced it.
        Search and context injection filter on ``status = 'active'``, so only
        the newest value is ever surfaced -- the changed-fact answer the
        bake-off showed keyword stores lack ("which fact is current").

        Chains are allowed: a fact that was already superseded can be linked
        to a newer successor. Raises ``ValueError`` on unknown ids,
        self-supersession, superseding a retracted fact, or a non-active
        replacement.
        """
        with self.transaction() as conn:
            old = conn.execute(
                "select * from facts where id = ?", (old_fact_id,)
            ).fetchone()
            if old is None:
                raise ValueError(f"unknown fact id: {old_fact_id}")
            new = conn.execute(
                "select * from facts where id = ?", (new_fact_id,)
            ).fetchone()
            if new is None:
                raise ValueError(f"unknown fact id: {new_fact_id}")
            if old["id"] == new["id"]:
                raise ValueError("a fact cannot supersede itself")
            if old["status"] == "retracted":
                raise ValueError(f"fact {old_fact_id} is retracted; retraction is final")
            if new["status"] != "active":
                raise ValueError(
                    f"replacement fact {new_fact_id} must be active (status={new['status']})"
                )
            previous_status = old["status"]
            conn.execute(
                """
                update facts
                set status = 'superseded',
                    superseded_by_fact_id = ?,
                    updated_at = datetime('now')
                where id = ?
                """,
                (new["id"], old["id"]),
            )
        return {
            "superseded": old["id"],
            "superseded_by": new["id"],
            "previous_status": previous_status,
        }

    def detect_identity_drift(self) -> list[dict[str, Any]]:
        """Detect silent identity-drift patterns and return warnings.

        Identity drift happens when runtime surfaces register new peer ids
        (e.g. tui-uid-1000, desktop-uid-1000) while the real memory lives
        under another peer. The agent then sees an empty context block with
        no error — the failure mode is silent. These checks make it loud.

        A peer "has memory" when it appears in any role: facts as subject or
        observer, cards as subject or observer, or messages it authored.
        """
        warnings: list[dict[str, Any]] = []
        with self.transaction() as conn:
            peers = [row["id"] for row in conn.execute("select id from peers").fetchall()]
            aliases = [
                (row["alias"], row["peer_id"])
                for row in conn.execute("select alias, peer_id from peer_aliases").fetchall()
            ]
            memory: dict[str, dict[str, int]] = {}
            for pid in peers:
                memory[pid] = {
                    "facts_subject": conn.execute(
                        "select count(*) from facts where subject_peer_id = ?", (pid,)
                    ).fetchone()[0],
                    "facts_observer": conn.execute(
                        "select count(*) from facts where observer_peer_id = ?", (pid,)
                    ).fetchone()[0],
                    "cards_subject": conn.execute(
                        "select count(*) from cards where subject_peer_id = ?", (pid,)
                    ).fetchone()[0],
                    "cards_observer": conn.execute(
                        "select count(*) from cards where observer_peer_id = ?", (pid,)
                    ).fetchone()[0],
                    "messages": conn.execute(
                        "select count(*) from messages where peer_id = ?", (pid,)
                    ).fetchone()[0],
                }

            # Check 1: the builtin human entry alias resolves to a peer with
            # no subject-role memory — context injection renders empty.
            # ('ai' is excluded: an AI peer legitimately holds memory only
            # in the observer role.)
            for alias_name, peer_id in aliases:
                if alias_name == "user":
                    counts = memory.get(peer_id)
                    if (
                        counts is not None
                        and counts["facts_subject"] == 0
                        and counts["cards_subject"] == 0
                    ):
                        # Only drift when the memory actually lives elsewhere:
                        # a brand-new user with no facts/cards yet is normal.
                        holders = [
                            pid
                            for pid in peers
                            if pid != peer_id
                            and (
                                memory[pid]["facts_subject"]
                                or memory[pid]["cards_subject"]
                            )
                        ]
                        if not holders:
                            continue
                        warnings.append(
                            {
                                "check": "builtin_alias_empty_peer",
                                "severity": "warn",
                                "detail": (
                                    f"alias 'user' resolves to peer '{peer_id}' which has "
                                    "no facts or cards; context injection will render empty"
                                ),
                                "suggestion": (
                                    "point 'user' at the peer holding the memory (set_alias) "
                                    "or merge the empty peer (merge_peer)"
                                ),
                            }
                        )

            # Check 2: ghost peers — zero memory in every role, yet aliases
            # point at them. Typical runtime identity fragments.
            alias_targets: dict[str, list[str]] = {}
            for alias_name, peer_id in aliases:
                alias_targets.setdefault(peer_id, []).append(alias_name)
            for pid in peers:
                counts = memory[pid]
                has_memory = any(counts.values())
                if not has_memory and pid in alias_targets:
                    warnings.append(
                        {
                            "check": "ghost_peer",
                            "severity": "warn",
                            "detail": (
                                f"peer '{pid}' has aliases {alias_targets[pid]} but no "
                                "facts, cards, or messages in any role"
                            ),
                            "suggestion": (
                                "likely a runtime identity fragment; merge into the peer "
                                "holding the memory (merge_peer with keep_source_alias=True)"
                            ),
                        }
                    )
        return warnings

    def fts_status(self) -> dict[str, Any]:
        """Compare base-table row counts against their FTS indexes.

        A nonzero gap means the FTS index is out of sync with the base
        tables (e.g. an index lost to corruption, or a partial restore);
        search would silently miss those rows until rebuild-index runs.

        NOTE: plain SELECTs on an external-content FTS5 table proxy to the
        content table, so count(*) on the fts table cannot see index state.
        The *_docsize shadow tables hold one row per indexed document and
        are the only reliable index-side counter.
        """
        with self.transaction() as conn:
            messages = conn.execute("select count(*) from messages").fetchone()[0]
            messages_fts = conn.execute(
                "select count(*) from messages_fts_docsize"
            ).fetchone()[0]
            facts = conn.execute("select count(*) from facts").fetchone()[0]
            facts_fts = conn.execute(
                "select count(*) from facts_fts_docsize"
            ).fetchone()[0]
        return {
            "messages": messages,
            "messages_fts": messages_fts,
            "messages_gap": messages - messages_fts,
            "facts": facts,
            "facts_fts": facts_fts,
            "facts_gap": facts - facts_fts,
            "healthy": messages == messages_fts and facts == facts_fts,
        }

    def rebuild_fts(self) -> dict[str, Any]:
        """Rebuild both FTS indexes from their base tables; returns status."""
        with self.transaction() as conn:
            conn.execute("insert into messages_fts(messages_fts) values('rebuild')")
            conn.execute("insert into facts_fts(facts_fts) values('rebuild')")
        return self.fts_status()

    def self_test(self) -> dict[str, Any]:
        """Offline read-only health check: schema, indexes, identity.

        Returns {"ok": bool, "checks": [...]}. ok is False only for hard
        failures (schema version mismatch, FTS gap); drift is a warning.
        """
        checks: list[dict[str, Any]] = []
        with self.transaction() as conn:
            row = conn.execute(
                "select value from meta where key = 'schema_version'"
            ).fetchone()
            stored = row["value"] if row is not None else None
        checks.append(
            {
                "check": "schema_version",
                "status": "pass" if stored == str(SCHEMA_VERSION) else "fail",
                "detail": f"stored={stored} expected={SCHEMA_VERSION}",
            }
        )

        fts = self.fts_status()
        checks.append(
            {
                "check": "fts_integrity",
                "status": "pass" if fts["healthy"] else "fail",
                "detail": (
                    f"messages {fts['messages']}/{fts['messages_fts']}, "
                    f"facts {fts['facts']}/{fts['facts_fts']}"
                    + ("" if fts["healthy"] else " — run rebuild-index")
                ),
            }
        )

        drift = self.detect_identity_drift()
        checks.append(
            {
                "check": "identity_drift",
                "status": "pass" if not drift else "warn",
                "detail": (
                    "; ".join(w["detail"] for w in drift)
                    if drift
                    else "no drift patterns detected"
                ),
                "warnings": drift,
            }
        )

        with self.transaction() as conn:
            superseded_count = conn.execute(
                "select count(*) from facts where status = 'superseded'"
            ).fetchone()[0]
            broken_links = conn.execute(
                """
                select count(*) from facts f
                left join facts s on s.id = f.superseded_by_fact_id
                where f.superseded_by_fact_id is not null and s.id is null
                """
            ).fetchone()[0]
        checks.append(
            {
                "check": "supersede_links",
                "status": "pass" if broken_links == 0 else "warn",
                "detail": (
                    f"{superseded_count} superseded fact(s)"
                    + (
                        ""
                        if broken_links == 0
                        else f", {broken_links} broken link(s) -- successor fact missing"
                    )
                ),
            }
        )

        with self.transaction() as conn:
            builtin = {
                row["alias"]: row["peer_id"]
                for row in conn.execute(
                    "select alias, peer_id from peer_aliases where alias in ('user', 'ai')"
                ).fetchall()
            }
        for name in ("user", "ai"):
            target = builtin.get(name)
            # Missing builtin aliases are a warning, not a failure: a fresh
            # store legitimately has none until the first conversation. The
            # dangerous case (alias exists but points at an empty peer) is
            # covered by detect_identity_drift.
            checks.append(
                {
                    "check": f"builtin_alias:{name}",
                    "status": "pass" if target else "warn",
                    "detail": f"resolves to {target}" if target else "missing (not yet set)",
                }
            )

        ok = not any(c["status"] == "fail" for c in checks)
        return {"ok": ok, "checks": checks}

    def message_exists_by_source_id(self, source_message_id: str) -> bool:
        with self.transaction() as conn:
            row = conn.execute(
                "select 1 from messages where source_message_id = ? limit 1",
                (source_message_id,),
            ).fetchone()
            return row is not None

    def fact_exists(self, fact_id: str) -> bool:
        return self.get_fact(fact_id) is not None

    def set_card(
        self,
        *,
        subject_peer_id: str,
        observer_peer_id: str,
        items: list[str],
        scope: str = "global",
        scope_id: str = "",
    ) -> dict[str, Any]:
        with self.transaction() as conn:
            conn.execute(
                """
                insert into cards(subject_peer_id, observer_peer_id, scope, scope_id, content_json)
                values (?, ?, ?, ?, ?)
                on conflict(subject_peer_id, observer_peer_id, scope, scope_id) do update set
                  content_json = excluded.content_json,
                  updated_at = datetime('now')
                """,
                (subject_peer_id, observer_peer_id, scope, scope_id, self._json(items)),
            )
            row = conn.execute(
                """
                select * from cards
                where subject_peer_id = ? and observer_peer_id = ? and scope = ? and scope_id = ?
                """,
                (subject_peer_id, observer_peer_id, scope, scope_id),
            ).fetchone()
            assert row is not None
            data = dict(row)
            data["items"] = json.loads(data.pop("content_json") or "[]")
            return data

    def get_card(
        self,
        *,
        subject_peer_id: str,
        observer_peer_id: str,
        scope: str = "global",
        scope_id: str = "",
    ) -> list[str]:
        with self.transaction() as conn:
            row = conn.execute(
                """
                select content_json from cards
                where subject_peer_id = ? and observer_peer_id = ? and scope = ? and scope_id = ?
                """,
                (subject_peer_id, observer_peer_id, scope, scope_id),
            ).fetchone()
            if row is None:
                return []
            return list(json.loads(row["content_json"] or "[]"))

    def add_summary(
        self,
        *,
        scope: str,
        scope_id: str,
        content: str,
        covered_from_message_id: int | None = None,
        covered_to_message_id: int | None = None,
        model: str | None = None,
        summary_id: str | None = None,
    ) -> dict[str, Any]:
        summary_id = summary_id or self._new_id("summary")
        with self.transaction() as conn:
            conn.execute(
                """
                insert into summaries(
                  id, scope, scope_id, content, covered_from_message_id,
                  covered_to_message_id, model
                ) values (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    summary_id,
                    scope,
                    scope_id,
                    content,
                    covered_from_message_id,
                    covered_to_message_id,
                    model,
                ),
            )
            row = conn.execute("select * from summaries where id = ?", (summary_id,)).fetchone()
            assert row is not None
            return dict(row)

    def list_summaries(
        self,
        *,
        scope: str | None = None,
        scope_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses = []
        params: list[Any] = []
        if scope:
            clauses.append("scope = ?")
            params.append(scope)
        if scope_id:
            clauses.append("scope_id = ?")
            params.append(scope_id)
        where = f"where {' and '.join(clauses)}" if clauses else ""
        params.append(limit)
        with self.transaction() as conn:
            rows = conn.execute(
                f"""
                select * from summaries
                {where}
                order by updated_at desc, created_at desc, id
                limit ?
                """,
                params,
            ).fetchall()
            return [dict(row) for row in rows]

    def last_summary_to_message_id(self, *, scope: str, scope_id: str) -> int | None:
        with self.transaction() as conn:
            row = conn.execute(
                """
                select max(covered_to_message_id) as last_id
                from summaries
                where scope = ? and scope_id = ? and covered_to_message_id is not null
                """,
                (scope, scope_id),
            ).fetchone()
            if row is None or row["last_id"] is None:
                return None
            return int(row["last_id"])

    def build_context(
        self,
        *,
        subject_peer_id: str,
        observer_peer_id: str,
        session_id: str | None = None,
        query: str | None = None,
        max_facts: int = 8,
    ) -> str:
        subject_row = self.resolve_peer(subject_peer_id)
        observer_row = self.resolve_peer(observer_peer_id)
        subject_peer_id = subject_row["id"] if subject_row is not None else subject_peer_id
        observer_peer_id = observer_row["id"] if observer_row is not None else observer_peer_id
        session = self.get_session(session_id) if session_id else None
        aliases = self._aliases_for_peer(subject_peer_id)
        card = self.get_card(subject_peer_id=subject_peer_id, observer_peer_id=observer_peer_id)
        durable_facts = self._recent_active_facts(
            subject_peer_id=subject_peer_id,
            observer_peer_id=observer_peer_id,
            limit=max_facts,
        )
        retrieved = (
            self.search(
                query,
                peer_id=subject_peer_id,
                observer_peer_id=observer_peer_id,
                limit=max_facts,
            )
            if query
            else []
        )
        retrieved = [
            fact
            for fact in retrieved
            if fact["observer_peer_id"] == observer_peer_id
            and fact["subject_peer_id"] in {subject_peer_id, observer_peer_id}
            and fact["id"] not in {item["id"] for item in durable_facts}
        ]
        summary = self._latest_session_summary(session_id) if session_id else None

        subject_name = subject_row["display_name"] if subject_row else subject_peer_id
        observer_name = observer_row["display_name"] if observer_row else observer_peer_id
        lines = ["# Local Memory", ""]
        lines.extend(
            [
                "## Identity",
                f"Subject peer: `{subject_peer_id}`",
                f"Subject display name: {subject_name}",
                f"Observer peer: `{observer_peer_id}`",
                f"Observer display name: {observer_name}",
            ]
        )
        if aliases:
            lines.append("Aliases: " + ", ".join(f"`{alias}`" for alias in aliases[:8]))
        if session_id:
            lines.append(f"Session: `{session_id}`")
            if session and session.get("title"):
                lines.append(f"Session title: {session['title']}")
        lines.append("")

        lines.append("## Compact peer card")
        lines.extend([f"- {item}" for item in card] if card else ["(no card)"])
        lines.append("")

        lines.append("## Durable facts")
        if durable_facts:
            for fact in durable_facts:
                lines.append(self._format_fact_line(fact))
        else:
            lines.append("(no active facts)")
        lines.append("")

        if summary:
            lines.append("## Current session summary")
            covered = _format_covered_range(summary)
            model = f", model={summary['model']}" if summary.get("model") else ""
            lines.append(f"- {summary['content']} (covered={covered}{model})")
            lines.append("")

        if retrieved:
            lines.append("## Relevant retrieved memories")
            for fact in retrieved:
                lines.append(self._format_fact_line(fact))
            lines.append("")

        return "\n".join(lines).strip()

    def _aliases_for_peer(self, peer_id: str) -> list[str]:
        with self.transaction() as conn:
            rows = conn.execute(
                """
                select alias
                from peer_aliases
                where peer_id = ?
                order by verified desc, alias
                """,
                (peer_id,),
            ).fetchall()
            return [str(row["alias"]) for row in rows]

    def _recent_active_facts(
        self,
        *,
        subject_peer_id: str,
        observer_peer_id: str,
        limit: int,
    ) -> list[dict[str, Any]]:
        with self.transaction() as conn:
            rows = conn.execute(
                """
                select * from facts
                where subject_peer_id = ? and observer_peer_id = ? and status = 'active'
                order by updated_at desc, created_at desc, id
                limit ?
                """,
                (subject_peer_id, observer_peer_id, limit),
            ).fetchall()
            return [self._hydrate_fact(row) for row in rows]

    def _latest_session_summary(self, session_id: str) -> dict[str, Any] | None:
        with self.transaction() as conn:
            row = conn.execute(
                """
                select * from summaries
                where scope = 'session' and scope_id = ?
                order by covered_to_message_id desc, updated_at desc, created_at desc
                limit 1
                """,
                (session_id,),
            ).fetchone()
            return dict(row) if row is not None else None

    @staticmethod
    def _format_fact_line(fact: dict[str, Any]) -> str:
        evidence = fact.get("evidence_message_ids") or []
        evidence_label = f", evidence={evidence}" if evidence else ""
        superseded_label = (
            f", superseded_by={fact['superseded_by_fact_id']}"
            if fact.get("superseded_by_fact_id")
            else ""
        )
        return (
            f"- {fact['content']} "
            f"(kind={fact['kind']}, source={fact['source']}{evidence_label}{superseded_label})"
        )


def _format_covered_range(summary: dict[str, Any]) -> str:
    start = summary.get("covered_from_message_id")
    end = summary.get("covered_to_message_id")
    if start is None and end is None:
        return "unknown"
    if start is None:
        return f"through {end}"
    if end is None:
        return f"from {start}"
    return f"{start}-{end}"
