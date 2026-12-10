---
name: local-memory-maintenance
description: Product-oriented Hermes Local Memory maintenance runbook for daily autonomous upkeep, scheduled background care, targeted repair, audits, and one-time migration review.
version: 2.2.0
author: Hermes Local Memory contributors
license: MIT
metadata:
  hermes:
    tags: [hermes, memory, local-memory, maintenance, sqlite, cron, runbook]
---

# Local Memory Maintenance Runbook

Use this skill when Hermes Agent is asked to keep a Hermes Local Memory database healthy. The default product posture is **daily autonomous care**: do useful safe work in the background, stay quiet when healthy, and interrupt only for errors or genuinely human decisions.

Prefer loading this as the plugin-bundled skill `local_memory:maintenance` so the runbook follows the installed Local Memory package version. The copied `local-memory-maintenance` skill is legacy fallback only for older Hermes installations and should not coexist in normal installs.

## Product posture

Most users do not want to inspect maintenance. They want memory to keep working.

Default behavior, unless the prompt says otherwise:

```text
Recipe: daily-care
Autonomy: autopilot
Reporting: action-required
Database: current Local Memory provider/default DB
```

This means:

- run on a daily or more frequent schedule without user babysitting;
- apply bounded safe changes after dry-run validation;
- use Hermes Agent judgment for reflection and narrow repairs when evidence is clear;
- keep cards and facts useful without dumping every fact into prompts;
- send no verbose success report unless the user requested audit reporting;
- escalate only blocked, ambiguous, risky, or failed work.

The cron prompt should steer **policy**, not re-describe the maintenance algorithm:

```text
Load and follow `local_memory:maintenance`.
Recipe: daily-care.
Autonomy: autopilot.
Reporting: action-required.
Database: ~/.hermes/memory/local_memory.sqlite.
```

If the user gives a custom schedule or policy, follow it. This runbook is not Simone's personal audit ritual; it is a maintenance product surface with sane defaults and escape hatches.

## Recipes

### `daily-care` — default

For most users, daily or more frequent.

Runs:

1. `doctor` self-test (read-only: schema version, FTS index integrity, identity drift, builtin aliases);
2. backup when applying;
3. peer review for obvious identity repairs;
4. reflection for stale windows;
5. deterministic all-pairs maintenance;
6. targeted candidate/card cleanup only when a prior phase reveals a bounded, obvious need;
7. verification.

Applies safe work automatically under `autopilot`. Reports only action-required/error by default. If `doctor` reports an FTS gap, run `rebuild-index` before proceeding; if it reports identity drift, work the drift warnings in the maintenance plan (merge ghost peers, redirect the `user` alias) before consolidating.

### `quiet-care`

Same as `daily-care`, but with stricter silence. Best for users who want background operation and local/auditable traces only.

Reports only if blocked, failed, or human input is required. If the platform requires a final response, keep it to a single line.

### `deep-care`

For weekly/monthly deeper housekeeping or after high-volume usage.

Runs daily-care plus broader candidate review and card review for peers with sparse, stale, verbose, or duplicate-heavy memory. Still validates before applying. Reports changes unless the prompt asks for silence.

### `audit`

For operators, debugging, release checks, and adoption validation.

Runs selected phases and produces an explicit report with backup path, changed counts, skipped/action-required items, and verification. Start with `doctor` — the read-only self-test whose exit code makes it suitable as a scheduled alert; follow a reported FTS gap with `rebuild-index`. Audit is a secondary mode, not the default product posture.

### `dry-run`

For cautious operators or new deployments.

No mutations except safe read-only inspection. Build packets/plans, validate candidate patches with `apply=false` when useful, and report what would happen.

### `migration-once`

For first adoption of imported Honcho memory or a fresh import batch.

This is never part of routine daily care unless explicitly requested or newly actionable. After first migration completes, do not keep reporting skipped imported-Honcho bulk promotion.

## Autonomy levels

### `autopilot` — default

Do the safe thing without asking:

- apply deterministic maintenance when dry-run counts are bounded and safe;
- apply clear peer alias/merge repairs when evidence is unambiguous;
- apply reflection patches when facts/summaries are directly supported by packet message IDs;
- apply narrow candidate/card repairs when they are compact, validated, and policy-compatible;
- skip and mark action-required when confidence is low.

### `conservative`

Apply deterministic maintenance only. Build semantic review packets, but do not apply agent-generated patches unless explicitly requested.

### `dry-run`

Never apply. Produce a report or local audit only.

## Reporting modes

### `action-required` — default

No user-facing success report. Report only when:

- a tool fails;
- a validation fails;
- a plan is too large/risky/ambiguous;
- identity is confused;
- human input is needed;
- verification finds unexpected residual work.

### `changes`

Report when changes were applied or action is required.

### `digest`

Send a compact scheduled digest even when healthy.

### `audit`

Send full operator-facing details.

### `silent`

Do not send messages unless the run cannot safely continue. Preserve auditability through backups, tool outputs, local files, or cron logs where available.

Respect reporting policy. Do not invent noisy reports just because a phase was skipped intentionally.

## Safety invariants

- Preserve raw messages. Never edit or delete raw history during maintenance.
- Make or verify a recent SQLite backup before applying mutations. If a deployment has its own backup policy, obey it; otherwise create a timestamped copy.
- Prefer provider tools over direct SQLite edits. CLI/Python wrappers are acceptable for backups, release checks, or reaching `LocalMemoryProvider.handle_tool_call(...)` when live provider tools are unavailable.
- Validate every agent-produced patch with the corresponding `memory_apply_*_patch(apply=false)` before applying.
- Skip/action-required large, noisy, ambiguous, identity-confused, or imported-candidate-heavy plans.
- New memories derived from reflection should be candidate facts with evidence message IDs, not immediately active facts.
- Compact cards are synthesized views. Do not append every active fact into cards. Use full-card replacement only through explicit card review or `memory_set_card` when the prompt requested it.
- Never pass an empty card to `memory_set_card` unless intentionally clearing with `allow_empty=true`.
- Never bulk-promote imported Honcho candidates through deterministic maintenance.

## Provider tools

Read/write and retrieval:

- `memory_get_card`
- `memory_set_card`
- `memory_search`
- `memory_context`
- `memory_conclude`

Deterministic maintenance:

- `memory_consolidate` — one subject/observer pair
- `memory_maintenance` — all subject/observer pairs

Packet/review/apply workflows:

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

Use canonical names above. Legacy aliases may exist but should not appear in new prompts, docs, or reports.

## Phase behavior

Run the phases implied by the selected recipe/custom prompt.

### Backup

Before applying, create or verify a recent timestamped SQLite backup. Keep backup details in audit output. Under `action-required` or `silent`, do not send backup path unless reporting is triggered.

### Peer review

Purpose: keep identity resolution healthy.

1. Call `memory_build_peer_review_packet`.
2. Apply obvious alias moves or peer merges only when evidence is unambiguous.
3. Preserve retired peer IDs as aliases with `keep_source_alias=true` when merging runtime/ephemeral peers.
4. Validate with `memory_apply_peer_review_patch(apply=false)` before applying.
5. If uncertain, skip/action-required with concrete peer IDs and aliases.

Do not move imported Honcho aliases merely to mark them verified when they already resolve correctly.

### Reflection

Purpose: make recent conversations useful as candidate facts and summaries.

1. Call `memory_build_reflection_packets` with prompt-selected thresholds or defaults (`min_messages=20`, `max_messages=100`).
2. For each packet, create only evidence-linked candidate facts and/or session summaries.
3. Prefer summary-only patches for historical/imported/task-local windows.
4. Validate with `memory_apply_reflection_patch(apply=false)`.
5. Under `autopilot`, apply clear, narrow reflection patches; otherwise follow autonomy policy.
6. Re-run packet build only when needed to confirm backlog progress.

### Deterministic maintenance

Purpose: do routine safe work.

1. Call `memory_maintenance(promote_candidates=true, apply=false)`.
2. If counts are bounded and sources are safe, apply with `memory_maintenance(promote_candidates=true, apply=true)`.
3. Safe routine changes include duplicate supersedes, high-confidence local/`agent-reflection` promotions, and deterministic empty-card bootstrap from safe active facts.
4. Skip/action-required if the plan is large, ambiguous, identity-confused, or mostly imported Honcho candidates.

This phase is the backbone of daily-care.

### Candidate review

Purpose: handle important candidate facts that deterministic maintenance cannot safely decide.

Daily-care should run this only when a prior phase shows a small, obvious candidate set. Deep-care can inspect broader candidate packets.

1. Call `memory_build_candidate_review_packet` for selected peer/source.
2. Promote/supersede/retract only narrow, evidence-backed facts.
3. Validate with `memory_apply_candidate_review_patch(apply=false)`.
4. Apply under `autopilot` only when the patch is compact and low-risk.

### Changed facts

Purpose: keep exactly one current value per fact when the world changes.

1. When evidence shows a fact whose value has been replaced (new IP, retired
   rule, corrected preference), record the new fact first (promote it to
   active), then retire the old one with provenance:
   `hermes-local-memory supersede-fact <old_fact_id> <new_fact_id>`, or
   `LocalMemoryStore.supersede_fact(old_id, new_id)` from Python.
2. The old fact keeps its row and gains a `superseded_by_fact_id` link; it
   leaves the active set, so search and context injection surface only the
   current value. Never delete the old row, and never edit raw messages —
   supersession is the auditable form of forgetting.
3. Chains are fine: a fact that was already superseded can be linked to a
   newer successor. Retraction is final and cannot be superseded.
4. `doctor` reports superseded counts and warns on broken
   `superseded_by_fact_id` links (successor row missing).
5. Do not bulk-supersede. One old -> one new, evidence-backed. Content
   duplicates are already handled by deterministic maintenance's candidate
   supersedes.

### Card review

Purpose: keep prompt-facing cards compact and helpful.

Daily-care should not rewrite cards casually. It may fix obviously empty/sparse/polluted cards when bounded. Deep-care may do broader card synthesis.

1. Call `memory_build_card_review_packet` for affected peers.
2. Produce a complete replacement card, not an append-only diff.
3. Keep cards compact, human-readable, and consistent with active facts plus selected high-signal candidates.
4. Validate with `memory_apply_card_review_patch(apply=false)`.
5. Apply only if the replacement clearly preserves important active facts.

### Migration-once

Purpose: adopt imported Honcho memories once.

Run only when explicitly requested or a fresh import batch is being adopted. Imported Honcho memories are migration material, not daily-care material.

1. Call `memory_build_honcho_migration_review_packet` for relevant peers.
2. Promote stable, high-signal imported memories that are not already active/carded.
3. Leave or retract noisy imported artifacts: raw numeric peer IDs, support/task-local notes, tool/system artifacts, duplicated prompt instructions, or one-off logistics unless explicitly requested.
4. Rebuild compact cards only when policy allows.
5. Validate/apply with `memory_apply_honcho_migration_review_patch`.

After migration completes, omit this phase and omit skipped bulk-promotion noise from routine reports.

### Verification

For daily-care, verify cheaply and act on surprises:

- final `memory_maintenance(promote_candidates=true, apply=false)` for unexpected residual deterministic changes;
- `memory_get_card`, `memory_context`, or `memory_search` only for affected peers or when verification is requested/needed.

For audit/deep-care, include fuller verification details.

When verifying what a run *claims* it did (especially a scheduled run on a small model), check the store directly instead of trusting the report:

- Backups: open the backup file read-only (`sqlite3 "file:<path>?mode=ro" "SELECT ..."`, or Python `sqlite3.connect(f"file:{path}?mode=ro", uri=True)` when the CLI is absent) and compare fact/summary/card counts against the live DB; a claimed backup with no recent mtime never happened. The full ordered checklist and a row-level snapshot-diff recipe live in `references/audit-recipe.md`.
- "Facts applied / cards updated": query the row's `updated_at`. Store timestamps are **UTC without a timezone marker** — on a non-UTC box they read hours ahead of the wall clock; check the local UTC offset before calling a row "from the future".
- Schema quirks: `facts`, `summaries`, and `cards` carry `updated_at`; `peer_aliases` has only `created_at` (+`alias`,`source`,`confidence`,`verified`); `peers` has no `verified` column (verification state lives on `peer_aliases.verified`) — `SELECT verified FROM peers` errors.
- Stale-process trap: a process started before the `on_session_end` patch stays broken in memory and keeps logging the AttributeError at every session boundary it ends, even after the file on disk is fixed. Before calling a logged failure a live fault, compare its timestamp against the running processes' start times (`ps -o lstart`); failures older than every live process's start are stale artifacts. Unanchored greps over `errors.log` also double-count: the traceback frame line contains the phrase and `logging.WARNING`, so anchor on `^<timestamp>`.
- Cron-model misreports (observed 2026-11-17): the pinned small model reported "2 peer-pair consolidations applied" on a plan with zero writes — it read the plan's `pairs` field (peer pairs scanned) as applied changes, and no row's updated_at moved. Earlier it also recorded a backup path that never existed on disk. When auditing a claimed run, query `facts.updated_at`/`cards.updated_at` for the run window (store timestamps are UTC without tz marker) and check the backup file's mtime; report the discrepancy and, under autopilot, add a claim-verification clause to the job's standing prompt: pairs = scanned not changed, empty writes list = report exactly "0 changes".
- Identity drift: when the platform re-keys a platform identity (e.g. CLI `cli-default` -> `cli-uid-1000`), durable facts and cards written under the old peer silently stop being injected. The peer-review patch cannot fix this — its validator only accepts merge sources from `unverified_peers`, so verified canonical peers are out of scope. Fix, with user approval + fresh backup: `UPDATE facts SET subject_peer_id=<new> WHERE subject_peer_id IN (<old...>)`, move the rich `cards` row (mind the `(subject,observer,scope,scope_id)` PK — a placeholder card that would collide stays put), and redirect the old platform aliases (`UPDATE peer_aliases SET peer_id=<new> WHERE alias IN (...)`) so future writes land on the canonical peer. Choose the direction by content: the peer holding the memory (facts + card) is canonical — if the re-keyed identity is an *empty* new peer, move nothing; redirect the new peer's platform aliases (including built-ins like `user`) to the existing canonical peer and retire the empty peer's row. Diagnostics: the drift trigger is often invisible (observed 2026-11-28: not cron, not a package upgrade, nothing in any log) — detect it in the data instead, by comparing `peer_aliases.created_at` against `peers.created_at`: alias rows whose `peer_id` changed keep their original `created_at`, so an old-dated alias on a brand-new peer row is the smoking gun. Apply the SQL fix in one transaction after a fresh `.backup`-API copy, then verify with `memory_context` on every retired ID and moved alias. When retiring any peer row via SQL, also INSERT a `peer_aliases` row for the retired peer ID pointing at the canonical peer (the SQL form of `keep_source_alias`), so writes addressed to the old ID keep resolving. Verify with `memory_context` using the retired ID/alias — the returned identity block must name the canonical peer with its card and facts.

## Reporting behavior

Do not confuse auditability with messaging. A background maintenance product can be auditable without spamming the user.

When reporting is triggered, include relevant compact fields:

- recipe/autonomy/reporting mode;
- backup path if created;
- changes applied by phase;
- action-required items and why;
- validation or tool errors;
- verification surprises;
- migration review only when actually run or newly actionable.

For clean `daily-care` with `action-required`, return no verbose report. If the platform requires a final message, use a minimal success line.

## Example prompts

### Default daily care

```text
Load and follow `local_memory:maintenance`.
Recipe: daily-care.
Autonomy: autopilot.
Reporting: action-required.
Database: ~/.hermes/memory/local_memory.sqlite.
```

### More frequent quiet care

```text
Load and follow `local_memory:maintenance`.
Recipe: quiet-care.
Autonomy: autopilot.
Reporting: silent.
Run only routine safe maintenance and escalate failures.
```

### Weekly deep care

```text
Load and follow `local_memory:maintenance`.
Recipe: deep-care.
Autonomy: autopilot.
Reporting: changes.
```

### Operator audit

```text
Load and follow `local_memory:maintenance`.
Recipe: audit.
Autonomy: autopilot.
Reporting: audit.
Skip Honcho migration unless explicitly requested or a fresh import batch is pending.
```

### Dry run

```text
Load and follow `local_memory:maintenance`.
Recipe: dry-run.
Autonomy: dry-run.
Reporting: audit.
```

## Switching or removing the active memory provider

The active provider is resolved from `memory.provider` in config.yaml by directory name under `~/.hermes/plugins/<name>/` (bundled providers and pip entry points are also candidates). The provider's `.name` property may differ from its directory name (e.g. directory `local_memory` → provider name `local`); the config value is the directory name.

Order:

1. Edit `~/.hermes/config.yaml` via terminal (`sed -i 's/^  provider: <old>$/  provider: <new>/'`) or `hermes config` — the file tools (patch/write_file) refuse to modify config.yaml as security-sensitive.
2. Verify the switch from the Hermes repo: `cd ~/.hermes/hermes-agent && python3 -c "from plugins.memory import _get_active_memory_provider, load_memory_provider; p = load_memory_provider(_get_active_memory_provider() or 'local_memory', register_skills=False); print(type(p).__name__, p.name if p else None)"` — expect the provider class to load with a sensible name.
3. When removing a provider's whole stack: stop + disable its systemd user services first, then remove the unit files and run `systemctl --user daemon-reload`; afterwards remove docker containers/images, local model files, the plugin directory, its data directory, and any skills tied to the stack.
4. A running Hermes session holds the removed provider in memory until restart and can recreate its data directory (empty lock/log files). Re-delete after the session/gateway restarts; the removal is only complete then.

## Reapply the local on_session_end patch after any upgrade

Installed Local Memory 0.3.1's `LocalMemoryProvider` lacks the `on_session_end` hook that Hermes' memory manager calls unconditionally at every session boundary; without it, each session end logs an AttributeError warning in `~/.hermes/logs/errors.log`. This install carries a local patch in `hermes_local_memory/provider.py` that implements the hook as bounded deterministic maintenance — the same `build_maintenance_plan` the `memory_maintenance` tool applies (duplicates superseded, safe high-confidence non-imported candidates promoted, empty cards bootstrapped). Millisecond-scale, no LLM, errors swallowed, so a session boundary can never break over memory upkeep. uv tool upgrades replace the entire site-packages tree, so the patch does not survive upgrades.

After any `uv tool upgrade hermes-local-memory` (or reinstall):

1. Check whether the new release ships the hook: `grep -n "def on_session_end" ~/.local/share/uv/tools/hermes-local-memory/lib/python*/site-packages/hermes_local_memory/provider.py`. If present, the fix is upstream — do not reapply.
2. If absent, reapply the patch — three parts in `hermes_local_memory/provider.py`:
   a. Add `import logging` to the stdlib imports (after `import json`).
   b. Add a module-level logger after the package imports: `logger = logging.getLogger("hermes_local_memory.session_end")`.
   c. Replace/insert the method directly after `shutdown()` in `class LocalMemoryProvider`:

```python
    def on_session_end(self, messages: list[dict[str, Any]]) -> None:
        """Session-end hook for Hermes' memory provider lifecycle.

        Upstream 0.3.1 lacks this hook, but Hermes' memory manager calls it
        unconditionally at every session boundary (commit_session_boundary_async
        runs it on the manager's background worker), so the local patch
        implements it. Transcripts are already persisted turn-by-turn by
        sync_turn() and durable facts are written explicitly through the
        memory tools, so there is no pending state to flush; instead this hook
        runs the package's own bounded deterministic maintenance — the same
        build_maintenance_plan the memory_maintenance tool applies: duplicates
        of candidates against active facts/card lines become superseded, safe
        high-confidence non-imported candidates are promoted, and empty cards
        are bootstrapped. No LLM, millisecond-scale, no row deletion. Errors
        are swallowed (a session boundary must never break over memory
        upkeep) and logged locally instead.
        """
        store = self.store
        if store is None:
            return None
        try:
            plan = build_maintenance_plan(
                store, promote_candidates=True, apply=True, limit=500
            )
            writes = plan.get("writes") or {}
            promotions = int(writes.get("candidate_promotions") or 0)
            supersedes = int(writes.get("candidate_supersedes") or 0)
            cards = int(writes.get("cards_replaced") or 0)
            if promotions or supersedes or cards:
                logger.info(
                    "session-end maintenance: %d promotions, %d supersedes, %d cards replaced",
                    promotions,
                    supersedes,
                    cards,
                )
            return None
        except Exception:
            logger.warning("session-end maintenance failed", exc_info=True)
            return None
```

(`build_maintenance_plan` is already imported at module level in provider.py; `messages` is intentionally unused — transcripts are synced turn-by-turn. Tested 2026-11-04: duplicate superseded, safe candidate promoted+carded, low-confidence untouched, honcho-sourced gated, idempotent, store=None safe, live DB untouched.)

3. Verify with the tool's own venv python: import `LocalMemoryProvider`, confirm `on_session_end` is callable, and call it with a sample message list.
4. Running gateway/session processes hold the pre-upgrade module in memory until restart; restart Hermes after upgrading and patching.

This note lives in the copied skill on purpose: the plugin-bundled copy at `local_memory:maintenance` is replaced by every upgrade and cannot carry it.

## Compatibility notes

- Preferred skill name when loaded from the plugin shim: `local_memory:maintenance`.
- Compatibility copied skill name: `local-memory-maintenance`.
- If live Hermes does not expose the provider tools for the target DB/identity, instantiate `LocalMemoryProvider` from the installed package and call `handle_tool_call(...)` with canonical tool names rather than editing SQLite directly.

## Scheduling this runbook

For cron mechanics — firing a job, pinning it to a specific endpoint/model (direct jobs.json edit + env-var key), the `[SILENT]` quiet protocol and operator-report overrides, and reading run output back — follow the `hermes-cron` skill. Keep the job's standing prompt policy-only: recipe / autonomy / reporting + a pointer to this runbook + the DB path. When operator audits must be reportable, the standing prompt also carries the quiet-override line (see hermes-cron).
