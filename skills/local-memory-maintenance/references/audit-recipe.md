# Audit & Direct-Store Recipes

Depth for the `audit` recipe and for direct SQLite work on `~/.hermes/memory/local_memory.sqlite` (identity fixes, merges, release checks). The SKILL.md invariants and verification rules still apply.

## Verifying a scheduled run — ordered checklist

Text-first; a run report is a claim, not a verification.

1. `~/.hermes/cron/jobs.json` — the job's `last_run_at`, `last_status`, `last_failure`, `failure_streak`, `next_run_at`; confirm the pinned model/provider is still what was intended (unpinned jobs drift to the global model).
2. `~/.hermes/cron/usage_audit.jsonl` (tail) — liveness without trusting the report: `prompt_tokens` is cumulative across tool calls, so a real multi-phase run accumulates hundreds of thousands; a prompt-drop or instant-silence run is a few KB with tens of completion tokens. Note the `model` actually served.
3. `~/.hermes/cron/output/<job_id>/<timestamp>.md` — prompt + final response. `[SILENT]` is policy-compliant when the fire prompt didn't demand a report, and proves nothing about the work done — steps 4–6 do.
4. Backups in `~/.hermes/memory/` — a "backup created" claim needs a file whose mtime sits inside the run window.
5. Row-level diff of store snapshots (backup → backup → live) with the recipe below — the source of truth for what changed. No data loss means zero added/removed fact IDs across snapshots, even when `subject_peer_id` moves.
6. `memory_context` for each affected peer — verify from the provider's perspective that card + facts are actually injected. After an identity fix, query with the *retired* peer ID or alias: the returned identity block must name the canonical peer.
7. `~/.hermes/logs/errors.log` — anchor on `^<timestamp>` (traceback frame lines repeat the message text; unanchored greps double-count). For session-end maintenance failures, compare failure timestamps against live process start times (`ps -o lstart`) before calling a logged error a live fault.

Store timestamps are UTC without a timezone marker; on a non-UTC host they read hours ahead of the wall clock. Convert before judging recency.

## Store snapshot + row diff (Python; sqlite3 CLI may be absent)

```python
import sqlite3

def ro(path):
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)

COLS = {
    "peers": "id, display_name, kind, created_at",
    "peer_aliases": "alias, peer_id, source, confidence, verified, created_at",
    "cards": "subject_peer_id, observer_peer_id, scope, scope_id, length(content_json), updated_at",
    "facts": "id, subject_peer_id, status, source, created_at, updated_at, substr(content,1,60)",
}

def load(conn, table):
    return {r[0]: r for r in conn.execute(f"SELECT {COLS[table]} FROM {table}")}

def diff(tables_a, tables_b):
    for t in tables_a:
        A, B = tables_a[t], tables_b[t]
        changed = [k for k in set(A) & set(B) if A[k] != B[k]]
        print(t, "added:", sorted(set(B) - set(A)),
              "removed:", sorted(set(A) - set(B)), "changed:", changed)
        for k in changed:
            print("  -", A[k]); print("  +", B[k])
```

Open each snapshot with `ro()`, `load` every table, then diff backup → backup → live. Schema notes: `cards` stores JSON in `content_json` (no `content` column); `summaries` has `scope_id` (no `session_id`); `peers` has no `verified` column.

## Writing to the live store (identity fixes, merges)

- Back up first with the backup API — a consistent single-file snapshot even in WAL mode:
  `dst = sqlite3.connect(backup_path); src.backup(dst); dst.close()`
- Do backup + all writes + commit in ONE connection in ONE cell. The execute_code kernel is persistent: an exception mid-cell leaves the connection open with an uncommitted transaction, and the write lock is held until the connection is closed or GC'd — the next cell's fresh connection then fails `database is locked` after exactly the default 5 s busy timeout.
- `rowcount` lives on the cursor (`cur.rowcount`), not the connection — `conn.rowcount` raises AttributeError.
- The DB is WAL and shared: the live provider's session-end maintenance and any in-flight cron run hold short write transactions. On `database is locked`, retry the whole transaction with `sqlite3.connect(db, timeout=60)`; provider transactions are millisecond-scale and clear. `fuser -v <db>` plus `ps -eo pid,lstart,comm,args` lists the holders.
- After retiring a peer row, INSERT a `peer_aliases` row for the retired peer ID pointing at the canonical peer (the SQL form of `keep_source_alias`).
- Verify with `memory_context` using the retired ID/alias (checklist step 6).
