# Features

This document describes current and planned Hermes Local Memory features.

## Current features

### Local SQLite database

Local Memory stores its data in SQLite. The default provider location is:

```text
$HERMES_HOME/memory/local_memory.sqlite
```

The store uses SQLite FTS5 for text search and WAL mode for practical local concurrency.

The schema is versioned (currently v2). On first open, existing v1 databases are migrated in place by an idempotent migration step recorded in the `schema_migrations` table: the v2 migration adds the `sessions.reflected_to_message_id` reflection checkpoint column plus lookup indexes for facts, session messages, peer aliases, and summaries. Re-opening an already-migrated database is a no-op.

### Profiles

A profile represents a memory boundary. The store creates a `default` profile automatically. Future Hermes integration will map active Hermes profiles into this table.

### Peers

Peers represent humans, assistants, groups, and systems. The current schema supports:

- `human`
- `ai`
- `group`
- `system`

### Aliases

Aliases map external identifiers or friendly names onto canonical peer IDs.

Example:

```text
telegram:1001 -> telegram-1001
user               -> telegram-1001
ai                 -> Bob
```

Aliases include source, confidence, and verification flags. This makes peers a first-class agent-maintained layer: Hermes can review new platform identities, map obvious aliases to canonical peers, and escalate ambiguous identities for human help instead of silently fragmenting memory.

The built-in `user` and `ai` aliases are first-write-wins: once an alias exists it is never re-pointed by a later session, so platform sessions stop fighting over the friendly names. Runtime peer reconciliation complements this — when a fresh platform peer id resolves, via an existing alias, to a canonical peer, the runtime merges into the canonical peer instead of creating a parallel memory identity.

### Sessions

Sessions represent conversation lanes. A Telegram DM, CLI conversation, or group chat can each have its own session. Session titles are metadata rather than primary identity.

### Raw messages

`sync_turn()` stores user and assistant messages as raw history. Raw history is intended to be the durable ground truth for future consolidation and migration verification.

### Durable facts

`memory_conclude` writes durable facts. Facts include:

- subject peer
- observer peer
- kind
- status
- source
- confidence
- evidence message IDs
- the fact that superseded them (when status is `superseded`; schema v3 provenance via `superseded_by_fact_id`)

### Peer cards

`memory_get_card` reads a compact peer card. `memory_set_card` explicitly replaces a full compact peer card and returns a before/after diff. Empty-card replacement is rejected unless `allow_empty=true` is provided. Cards are optimized for cheap context injection and quick inspection. They are **compact synthesized views**, not append-only mirrors of the fact table. Ordinary maintenance must not blindly append every active fact into an existing card; card cleanup/synthesis should happen through `card-review-packet` / `apply-card-review-patch` or a validated consolidation patch with a full `card_replace`.

### Deterministic search

`memory_search` searches active facts through SQLite FTS5. Fact search is observer-aware: `search_facts(observer_peer_id=...)` returns facts owned by the observer when no subject is given, and cross-peer observation rows when a subject is given. Query construction drops English stop words and single-character tokens before building FTS5 `OR` matches, so natural-language questions like "what was the router firmware?" match on their content words; queries that are entirely stop words fall back to the raw terms, because FTS5 rejects stop words as bare terms.

`memory_search_messages` searches the raw message history through the same FTS5 machinery (`search_messages(session_id=..., peer_id=..., role=..., limit=...)`). Durable facts cover distilled knowledge; exact identifiers, numbers, and dates only ever stated in conversation live in raw history, and this tool makes them reachable. Results are ranked by FTS relevance and labeled with their session, peer, and role.

### Inspectable context injection

`prefetch()` builds an injected context block. `memory_context` returns the exact same block for inspection. Context Builder v2 renders explicit sections for identity/session metadata, aliases, compact peer card, active durable facts, latest session summary, and query-relevant active facts. Candidate facts and raw message windows are excluded from ordinary prompt injection. Subject and observer identifiers are resolved through `peer_aliases`, so a runtime-scoped id (e.g. `desktop:uid:1000`) still sees the canonical peer's card and facts instead of an empty context.

### GitHub CI

The repository has GitHub Actions CI running tests and Ruff linting on Python 3.11, 3.12, 3.13, and 3.14.

## Current provider API

```python
from hermes_local_memory import LocalMemoryProvider

provider = LocalMemoryProvider()
provider.initialize(
    "session-1",
    hermes_home="/tmp/hermes-home",
    platform="telegram",
    user_id="1001",
    agent_identity="Bob",
)

provider.sync_turn("Remember X", "Got it")
context = provider.prefetch("X")
```

The provider exposes these tool schemas:
- `memory_get_card`
- `memory_set_card`
- `memory_search`
- `memory_search_messages`
- `memory_context`
- `memory_conclude`
- `memory_consolidate`
- `memory_maintenance`
- `memory_build_peer_review_packet`
- `memory_apply_peer_review_patch`
- `memory_build_reflection_packets`
- `memory_apply_reflection_patch`
- `memory_build_candidate_review_packet`
- `memory_apply_candidate_review_patch`
- `memory_build_card_review_packet`
- `memory_apply_card_review_patch`
- `memory_build_honcho_migration_review_packet`
- `memory_apply_honcho_migration_review_patch`

## Additional feature areas

### Hermes plugin shim

Local Memory can generate a tiny Hermes user-plugin shim:

```text
$HERMES_HOME/plugins/local_memory/__init__.py
```

Install it from the published package:

```bash
hermes-local-memory install-shim --hermes-home ~/.hermes
```

The shim registers two packaged skills: `local-memory-maintenance` (how to run maintenance and consolidation safely) and `local-memory-usage` (deterministic lookup recipes — including `memory_search_messages` for exact identifiers, numbers, and dates — plus the rule that superseded facts are history, not current value).

From a GitHub checkout used for development or unreleased debugging:

```bash
PYTHONPATH=src python -m hermes_local_memory.cli install-shim --hermes-home ~/.hermes
```

The shim calls Hermes' `register_memory_provider` hook and instantiates `LocalMemoryProvider`. It also registers the package-versioned maintenance runbook as the plugin skill `local_memory:maintenance`; scheduled jobs should prefer that namespaced skill over copied global skills so package updates keep maintenance guidance current.

Safe validation path without switching the live provider:

```bash
# Confirm the shim can be discovered and loaded by Hermes' plugin loader.
PYTHONPATH="/path/to/hermes-agent:/path/to/hermes-local-memory/src" python - <<'PY'
from plugins.memory import discover_memory_providers, load_memory_provider
assert any(p[0] == 'local_memory' and p[2] for p in discover_memory_providers())
provider = load_memory_provider('local_memory')
assert provider is not None
print(provider.name)
PY
```

This does not change `memory.provider` and therefore does not replace the active memory backend.

### Hermes built-in markdown importer

Users who stayed on Hermes' standard built-in memory can import `USER.md` and `MEMORY.md` directly:

```bash
hermes-local-memory --db memory.sqlite import hermes-markdown \
  --source-dir ~/.hermes/memories \
  --user-peer alice \
  --assistant-peer bob \
  --dry-run \
  --json
```

The importer splits entries by Hermes' `§` delimiter. `USER.md` entries become active user facts and the user compact card; `MEMORY.md` entries become active assistant/self facts and the assistant self-card. Apply mode is additive and idempotent, with automatic target DB backup unless `--no-backup` is passed.

### Honcho importer

The preferred importer path uses Honcho's HTTP API so it can work with local, remote, or hosted Honcho instances:

```bash
hermes-local-memory --db memory.sqlite import honcho-api \
  --base-url http://localhost:8000/v3 \
  --workspace hermes \
  --api-key "$HONCHO_API_KEY" \
  --dry-run \
  --json
```

Current API dry-run/apply support handles:

- peers
- `honcho:<peer>` aliases
- sessions
- session peer links
- raw messages
- peer cards from the peer-card API
- conclusions as `candidate` facts

Use `--dry-run` to preview and `--apply` to write. Apply mode is additive and idempotent; it does not mutate Honcho and does not switch the active Hermes provider. Existing target DBs are backed up automatically unless `--no-backup` is passed. The API importer is resilient to partial Honcho availability: per-card 400/403/404 responses are skipped with a warning instead of aborting the whole run, and over-long imported content is truncated with a warning rather than failing the import.

A secondary SQLite fixture importer remains available for tests and local forensic exports:

```bash
hermes-local-memory --db memory.sqlite import honcho \
  --source-db honcho-export.sqlite \
  --workspace hermes \
  --dry-run \
  --json
```

The SQLite fixture importer remains dry-run only. Identity map file support and richer collision detection remain planned.

### Reflection / distillation

Reflection is the dreaming-like process, but implemented as an explicit agent workflow instead of a hidden backend worker. It currently:

1. discovers stale sessions with unreflected raw messages
2. builds source-labeled reflection packets containing session metadata, participants, message windows, current cards, existing facts, and safety rules
3. lets Hermes Agent produce reflection patches
4. validates evidence message IDs against the packet window
5. writes new memories as `candidate` facts, not active facts
6. writes session summaries as reflection checkpoints

Reflection durability is checkpoint-based: each session tracks `reflected_to_message_id`, and the checkpoint advances only after a patch apply succeeds. A failed apply leaves the message range eligible for retry, so messages are neither silently skipped nor re-reflected forever. `reflection-maintenance` and `consolidation-maintenance` accept `--observer`/`--subject` to scope the run.

CLI examples:

```bash
hermes-local-memory --db memory.sqlite reflection-maintenance \
  --observer bob \
  --min-messages 20 \
  --max-messages 100 \
  --json

hermes-local-memory --db memory.sqlite apply-reflection-patch /tmp/reflection-patch.json \
  --dry-run \
  --json
```

Reflection should run before consolidation in scheduled maintenance.

### Candidate review

Candidate review is the safe adoption path for noisy imported memories. It builds a source-filterable packet for one subject/observer pair, lets Hermes Agent choose narrow actions, and validates a structured patch before changing fact status or compact card items.

First Honcho migration has a combined review helper: `memory_build_honcho_migration_review_packet` / `memory_apply_honcho_migration_review_patch` in agent sessions, or CLI `honcho-migration-review-packet` / `apply-honcho-migration-review-patch` outside Hermes. This flow treats Honcho candidates as valuable migration material while still preventing deterministic bulk promotion: selected high-signal candidates can be promoted and used to rebuild compact cards in one audited patch.

Supported actions:

- promote candidate facts to `active`
- supersede duplicate candidates
- retract wrong/noisy candidates
- append compact card additions

This is preferable to blindly applying broad imported-candidate promotion.

### Card review

Card review is the migration cleanup path for imported compact cards. Imported cards can contain valuable profile lines while also carrying duplicate, stale, task-local, or overly verbose items. Card review makes that cleanup explicit:

1. build a `card-review-packet` for one subject/observer pair
2. let Hermes Agent draft a compact full-card replacement
3. validate the `card-review-patch`
4. apply only after dry-run or policy approval

Card review replaces only the derived card. It does not mutate facts, summaries, aliases, sessions, or raw messages.

### Peer review

Peer review gives Hermes Agent control of peer identity maintenance. It currently:

1. discovers unverified or platform-shaped peers such as `telegram-1001` or `honcho-abc`
2. builds a `peer-review-packet` with their aliases and candidate canonical peers
3. lets Hermes Agent decide whether to move aliases to existing canonical peers
4. lets Hermes Agent emit human prompts when the identity is ambiguous
5. validates and applies alias moves only with `apply-peer-review-patch --apply`

Peer review does not rewrite raw messages or delete peer rows. It changes the alias layer so future context, facts, and cards resolve to the right canonical person.

### Consolidation / maintenance

Consolidation is explicit, deterministic, and inspectable. It is conservative by design. It currently:

1. reads the current peer card, active facts, and candidate facts for a subject/observer pair
2. supersedes candidate facts that duplicate an existing card line or active fact
3. optionally promotes only safe candidates: high-confidence local/reflection candidates are eligible, while imported Honcho candidates remain candidates until explicit review
4. proposes card additions for newly promoted safe candidates, not for every existing active fact
5. bootstraps an empty card from high-confidence non-imported active facts, so peers with durable facts are not left with `(no card)`
6. can run for one pair or all subject/observer pairs with cards/facts
7. applies only with `--apply` or `memory_consolidate({"apply": true})`

Cards remain compact synthesized views. Ordinary maintenance must not grow an already-populated card by appending every active fact. If an existing card needs synthesis or cleanup, use card review or a validated consolidation patch with `card_replace`.

CLI examples:

```bash
hermes-local-memory --db memory.sqlite consolidate \
  --peer alice \
  --observer bob \
  --promote-candidates \
  --dry-run \
  --json

hermes-local-memory --db memory.sqlite consolidate \
  --peer alice \
  --observer bob \
  --promote-candidates \
  --apply \
  --json

hermes-local-memory --db memory.sqlite maintenance \
  --promote-candidates \
  --dry-run \
  --json
```

Provider tool:

```json
{
  "peer": "user",
  "promote_candidates": true,
  "apply": false
}
```

The MVP does not call an LLM, delete raw history, or silently mutate memory during normal context injection. Hermes Agent owns the reasoning step for reflection, candidate review, card synthesis, and ambiguous consolidation; Local Memory owns packet building, validation, storage, conservative deterministic maintenance, and auditable apply.

### Fact replacement/retraction

The CLI can add, retract, and supersede facts:

```bash
hermes-local-memory --db memory.sqlite fact add "..." --peer alice --observer bob
hermes-local-memory --db memory.sqlite fact retract fact_abc123
hermes-local-memory --db memory.sqlite supersede-fact fact_old fact_new
```

- add: CLI done, provider done through `memory_conclude`
- retract: CLI done
- replace/supersede: store + CLI done. `Store.supersede_fact()` retires an active fact and links it to its successor via `superseded_by_fact_id` (schema v3); the superseded fact stays inspectable (`facts --include-superseded`) but leaves search and injected context. The provider tool surface stays add-only by design: supersession is an explicit, inspectable act (CLI or a validated consolidation patch), never an implicit background rewrite. `doctor` validates the link graph via its `supersede_links` check.

### Summaries

Session summaries are written by validated reflection patches and act as reflection checkpoints. Profile/card synthesis is intentionally separate: summaries and facts provide evidence, while cards are compact views maintained through profile/card tools or validated patches.

### Optional embeddings

Embeddings should be an optional retrieval layer, not a core dependency. The deterministic FTS/fact/card path should remain functional without them.

### Inspection CLI

The CLI includes read-only inspection commands:

```bash
hermes-local-memory --db memory.sqlite peers
hermes-local-memory --db memory.sqlite aliases
hermes-local-memory --db memory.sqlite sessions
hermes-local-memory --db memory.sqlite cards --peer user
hermes-local-memory --db memory.sqlite messages --peer user
hermes-local-memory --db memory.sqlite facts --peer user
hermes-local-memory --db memory.sqlite search "migration history"
hermes-local-memory --db memory.sqlite context --peer user --observer ai --query "migration"
```

See [CLI](cli.md) for details.

## Feature boundaries

Local Memory deliberately does not currently include:

- required background workers
- required cloud APIs
- autonomous hidden dream loops
- hidden backend dialectic answers
- destructive migration paths

These boundaries are intentional. The project can add sophisticated features later only if they remain local, inspectable, and testable.
