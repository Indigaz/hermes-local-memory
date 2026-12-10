---
name: local-memory-usage
description: Use for questions about past work. Search the raw history before answering from injected context.
version: 0.1.0
author: Hermes Local Memory contributors
license: MIT
metadata:
  hermes:
    tags: [hermes, memory, local-memory, search, recall]
---

# Local Memory Usage

Local Memory keeps every conversation turn as searchable raw history, durable
facts with an active/superseded/retracted lifecycle, a compact peer card, and
session summaries. The block injected into your context is a curated view of
that store — helpful, but it can be stale or incomplete.

## Rules

1. For any question about past work (what was decided, done, or left open; when
   something happened; which PR, SHA, task id, path, version, or error), call
   `memory_search_messages` before answering from injected context. Exact
   identifiers live in the raw turns; the injected block is a summary.
2. Query with specific keywords (names, ids, error strings, product names), not
   a full sentence — stop words are dropped automatically, but content words
   drive BM25 ranking. When the first search misses, run 2-3 more with
   different keywords. Use `memory_search` for curated durable facts.
3. When records disagree, the newest one wins; say that the value changed.
   Superseded facts are historical — never present them as current.
4. When an excerpt is not enough, widen the search (higher limit, session
   filter) or read the session. Cite what you found (session id or fact id).
5. If nothing matches, say so plainly. Do not fill gaps with guesses.
6. Memory changes what you do, not just what you recall: apply corrections and
   superseded instructions from what you find, even in situations that never
   occurred before.

## Pieces

- Tools: `memory_search_messages` (raw history), `memory_search` (durable
  facts), `memory_context` (inspect the injected block), `memory_get_card`.
- CLI: `hermes-local-memory search-messages <keywords>`,
  `hermes-local-memory search <keywords>`, `hermes-local-memory context
  --peer <id>`, `hermes-local-memory doctor`.
- Maintenance is a separate job: follow the `local_memory:maintenance`
  runbook for upkeep, reflection, and review workflows.