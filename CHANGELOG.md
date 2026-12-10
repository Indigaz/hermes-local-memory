# Changelog

## Unreleased

### Added

- First-class fact supersession with provenance (schema v3): `Store.supersede_fact()` and the `supersede-fact` CLI retire an active fact in favor of a newer one, keeping the old row auditable and linking it via `superseded_by_fact_id`. Search and context injection filter on `status = 'active'`, so only the current value is surfaced — the changed-fact answer the roborick bake-off (rounds 6/7) showed keyword stores lack ("which fact is current"). Migrations are additive and idempotent; v2 databases upgrade in place.
- `doctor` check `supersede_links`: superseded-fact counts plus a warning on broken successor links.
- Packaged `local_memory:usage` skill: search-before-answer guidance for chat sessions — exact identifiers live in raw turns, query with keywords not sentences, newest wins on disagreement, cite what you found. Adopted from the vault-memory bake-off's agent-guidance pattern.

### Changed

- FTS query construction (`search`, `search-messages`) drops stop words and 1-character tokens and strips edge punctuation before OR-joining quoted terms, so BM25 ranking is no longer diluted by terms that match every document. Stop-word-only queries fall back to the raw terms (they still return something, never nothing). Pattern adopted from roborick/hermes-vault-memory (round 6: reworded questions with no shared wording are keyword search's measured weak spot — "BM25 needs shared words"; function words are the non-discriminative ones that dilute ranking).

## v0.5.0

### Added

- Raw message history search: `memory_search_messages` provider tool and `search-messages` CLI command. `messages_fts` was fully indexed but never queried; the only search path covered durable facts, so exact identifiers, numbers, and dates stated only in conversation were unreachable. Benchmark evidence (roborick1, r/hermesagent seven-setup comparison) shows searchable full history is the winning pattern for exact-detail recall.
- `doctor` CLI command: read-only self-test covering schema version, FTS index integrity, identity drift patterns, and builtin alias resolution. Exits non-zero on hard failures so cron jobs can alert on it.
- `rebuild-index` CLI command: rebuilds both FTS indexes from their base tables and reports post-rebuild status.
- `Store.fts_status()` / `Store.rebuild_fts()`: index-vs-base integrity checks. Index-side counts use the FTS5 `*_docsize` shadow tables — plain SELECTs on external-content FTS tables proxy to the content table and cannot observe index state.
- Identity drift detection: `Store.detect_identity_drift()` flags ghost peers (aliases pointing at peers with zero memory in every role) and a builtin `user` alias resolving to a peer without subject-role memory while other peers hold it. This is the failure mode where runtime surfaces register new peer ids (e.g. `tui-uid-1000`), context injection renders empty, and nothing errors. Drift warnings ride along in every `maintenance` plan under `warnings`.

### Changed

- `maintenance` plans (CLI and `memory_maintenance` tool) include the identity-drift `warnings` list.

### Documented

- README banner plus documentation for the robustness features: `memory_search_messages` / `search-messages`, `doctor`, `rebuild-index`, identity-drift warnings, and schema v2 notes.

## v0.4.0

### Added

- Schema v2 migration framework: idempotent `_apply_migrations()` driven by a `schema_migrations` table. Migrates existing v1 databases in place — adds the `sessions.reflected_to_message_id` checkpoint column plus four lookup indexes (fact status, session messages, peer aliases, summary scope). `SCHEMA_VERSION` is now 2. (Verification: opening a copy of a v1 production database leaves `PRAGMA user_version` at 2 with the new column and indexes present; a second open is a no-op.)
- `textnorm` module with shared deterministic `normalize_key()` / `content_key()`, replacing divergent inline normalizers in consolidation and peer review.
- `Store.transaction()` context manager and a `connect()` busy timeout (default 5s); `merge_peer()` fact/card/message reassignment now runs inside one transaction.
- `messages --tail` CLI flag shows the most recent messages instead of the oldest; non-JSON CLI plan rendering no longer prints raw dict reprs.
- `Store.count_facts()` for cheap bounded maintenance scans.
- Observer-aware fact search: `search_facts(observer_peer_id=...)` returns facts owned by the observer when `subject_peer_id` is omitted, otherwise cross-peer observation rows; `audit` reports fact totals per peer.
- `build_context()` resolves `peer_aliases` rows for subject and observer, so runtime-scoped ids (e.g. `desktop:uid:1000`) still see the canonical peer's cards and facts.
- Provider idempotency: turn-scoped event ids derived from a stable `turn_id` make replayed or continued turns update instead of duplicate; built-in `user`/`ai` aliases are first-write-wins so they stop churning between platform sessions.
- Provider runtime-peer reconciliation: a fresh platform peer id that maps, via an existing alias, to a canonical peer is merged into it instead of fragmenting memory.
- Reflection durability: the per-session `reflected_to_message_id` checkpoint advances only after a patch apply succeeds; failed applies leave the message range eligible for retry. `reflection-maintenance` and `consolidation-maintenance` accept `--observer`/`--subject`.
- Peer/card/candidate review hardening: `mark_canonical` support, alias-redirect validation, supersede validation against active facts, and the `MAX_FACT_CHARS` size limit enforced at store level.

### Changed

- `merge_peer()` now preserves the source peer's cards: card items are merged (deduplicated) into the target peer's card per scope and the result reports `cards_touched` / `card_lines_added`; a same-content guard skips no-op merges. This replaces the earlier silent card deletion and the intermediate card-re-pointing approach. (Verification: `test_merge_peer_preserves_source_card_lines` and the merge-peer regression tests.)
- Markdown and Honcho importers truncate over-long content with a warning instead of failing, and use timezone-aware `datetime.now(UTC)` timestamps.
- Honcho API import/export resilience: 400/403/404 responses degrade to skipped-card warnings instead of aborting the run; `HonchoApiError` carries `status_code`.
- Maintenance runbook synced with operational lessons (schema quirks, stale-process trap, cron-model misreport, identity-drift repair recipe) plus `references/audit-recipe.md`.

## v0.3.1

### Fixed

- Added a no-op `LocalMemoryProvider.shutdown()` lifecycle hook so Hermes Agent versions that call provider shutdown unconditionally do not emit noisy warnings for the SQLite-backed provider.

## v0.3.0

### Changed

- Changed `install-shim` to prefer the package-provided plugin skill `local_memory:maintenance` instead of copying `local-memory-maintenance` into `~/.hermes/skills` by default.
- Made `install-shim` remove managed legacy copied maintenance skills when provenance confirms they were installed by `hermes-local-memory`, preventing stale copied runbooks from shadowing the packaged skill.
- Kept `sync-skills` as an explicit legacy compatibility path for older Hermes installations that cannot load plugin-provided skills.
- Updated Local Memory maintenance docs and agent guidance to treat copied `local-memory-maintenance` as legacy fallback only.

## v0.2.3

### Changed

- Clarified packaged Local Memory maintenance guidance so first Honcho migration review is treated as a one-time adoption step, not recurring nightly report noise.
- Updated maintenance reports to omit routine skipped imported-Honcho bulk-promotion/migration status after first migration has completed unless a fresh import or actionable issue requires review.

## v0.2.2

### Added

- Added `hermes-local-memory sync-skills` to install/update the packaged `local-memory-maintenance` skill into a Hermes home directory without modifying Hermes Agent.
- Made `install-shim` register the package-provided maintenance skill and remove managed legacy copied skills by default; `sync-skills` remains an explicit compatibility fallback.
- Added provenance metadata when replacing an existing installed maintenance skill. Existing skill directories are removed before sync so stale copies/backups are not picked up as extra Hermes skills.

### Changed

- Shortened the recommended cron prompt so deployment-specific cron jobs load the packaged skill and avoid duplicating the full maintenance flow.

## v0.2.1

### Added

- Added provider peer-review `peer_merges` patches so maintenance jobs can merge runtime/ephemeral duplicate peers into canonical peers through `memory_apply_peer_review_patch`, while preserving retired peer IDs as aliases.
- Added packaged maintenance-skill guidance for `peer_merges` and `keep_source_alias=true` identity reconciliation.

### Fixed

- Fixed runtime reconciliation for sanitized peer IDs such as `telegram-default`: when `telegram:default` already resolves to a canonical peer, direct message/session references are moved to the canonical peer and the retired peer ID is retained as a verified alias.
- Fixed the release workflow so tag pushes create GitHub releases from CI-built artifacts as well as publishing those same artifacts to PyPI via Trusted Publishing.
- Made artifact packaging tests use the current project version instead of a hard-coded released version.

## v0.2.0

### Changed

- Re-released the provider-first memory maintenance workflow as the `0.2.0` feature milestone.
- Included clarified packaged-skill guidance for first Honcho migration review: inspect packet state first, promote only stable high-signal imports, and retract or leave noisy numeric-id/system/artifact candidates.

## v0.1.4

### Added

- Added provider-tool names that make packet-building explicit: `memory_build_peer_review_packet`, `memory_build_reflection_packets`, `memory_build_candidate_review_packet`, and `memory_build_card_review_packet`.
- Added explicit card tools, `memory_get_card` and `memory_set_card`, replacing the ambiguous exposed `memory_profile` getter/setter shape while retaining hidden legacy compatibility.
- Added a packaged `skills/local-memory-maintenance/SKILL.md` workflow so downstream agents can load the full maintenance cycle instead of relying on ad hoc prompts.
- Added first-migration Honcho review tools (`memory_build_honcho_migration_review_packet`, `memory_apply_honcho_migration_review_patch`, and CLI equivalents) so agents can promote selected high-signal imported memories and rebuild cards without deterministic bulk promotion.

### Fixed

- Made deterministic maintenance conservative for imported Honcho candidates: `honcho-*` / `honcho-api-*` candidate facts are no longer bulk-promoted by `--promote-candidates`.
- Stopped maintenance from appending every existing active fact into compact peer cards. Cards are compact synthesized views and should be changed through `memory_set_card`, card review, or validated `card_replace` patches.
- Made provider `memory_maintenance` return compact changed-pair summaries instead of very large full pair payloads, making scheduled jobs less prompt-heavy.
- Made compact-card writes reject accidental empty cards unless `allow_empty=true` is explicit.

### Documented

- Clarified the reflection → candidate facts/summaries → conservative maintenance → explicit card synthesis model.
- Updated setup, CLI, feature, design, and agent docs with conservative maintenance guidance.
- Documented that large candidate-promotion plans, especially from imported Honcho conclusions, should be treated as policy/tooling regressions and skipped rather than applied.

### Safety

- Raw messages remain preserved.
- Imported Honcho conclusions remain searchable/reviewable as candidate facts unless explicitly promoted by review.
- Card cleanup is full-card replacement, so changes are auditable and reversible via DB backups.

## v0.1.3

- Anonymized public test fixtures and examples.

## v0.1.2

- Fixed alias-preservation behavior for migrated identities.

## v0.1.1

- Published package to PyPI via GitHub Trusted Publishing.

## v0.1.0

- Initial alpha release with SQLite store, Hermes provider, CLI, migration tools, review packets, and plugin shim.
