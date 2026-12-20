# Orca and T3 Code contracts

Pinned offline contract review. Neither application is required by the test suite.

## Orca `v1.4.305`

Reviewed `stablyai/orca@03d73f1932d9edb85841a0f37ae602948c528900`:

- [Pinned CLI terminal JSON contract](https://github.com/stablyai/orca/blob/03d73f1932d9edb85841a0f37ae602948c528900/docs/site/content/docs/cli/reference.mdx#terminals)
- [Pinned CLI identity guide](https://github.com/stablyai/orca/blob/03d73f1932d9edb85841a0f37ae602948c528900/skill-guides/orca-cli.md#terminals)
- [Pinned worktree pane guide](https://github.com/stablyai/orca/blob/03d73f1932d9edb85841a0f37ae602948c528900/skill-guides/orca-cli.md#worktrees)

The bridge uses only `orca terminal list --json`, `orca worktree ps --json`, `orca terminal read --screen --terminal <handle> --json`, and `orca terminal send --terminal <handle> --text <text> --enter --json`. It joins `worktree ps` `agents[].paneKey` (`tabId:leafId`) to terminal rows to exclude Orca-managed panes. `agentIdentity` is only an executor type such as `codex`; it is not a session identifier. Screen output is a current frame, not a transcript.

Candidates require a terminal handle, `tabId`/`leafId`, matching `agentIdentity`, and an `executionHostId` listed by `hostScope.hostIds`; `omittedHostIds` must be present and empty. Missing coverage, missing identity, or truncated/incomplete `worktree ps` ownership fails closed. Optional `connected`/`writable` fields reject only when explicitly false. Read and send require an explicit `--target` and recheck the candidate immediately before use. Sending first reads the current screen; it refuses permission, approval, or trust prompts, and refuses to send if the response source is not `screen`. An empty Orca result does not hide a matching Herdr, Tern, or Terminal.app candidate.
A caller pane is always excluded by `ORCA_TERMINAL_HANDLE`. Auto-probing is enabled only when that handle is present; an external translator host may explicitly request `--backend orca`. Orca environment markers without a reliable caller handle fail closed. An empty or caller-only result never shadows another live backend.

A send receipt is reported as `turn_started`, `input_accepted`, `blocked_permission`, `accepted_false`, or `timeout`. `accepted: true` alone proves input acceptance, not a started turn. `--wait-submit` observes the same request; it does not resend. An uncertain result never triggers an automatic retry or backend fallback. Inspect the target before any user-approved resend. Orca terminal input is limited to independently confirmed external provider CLI panes; Orca-managed agent messaging belongs to Orca orchestration.

State is stored in each executor's existing binding scope with `backend: "orca"` and the confirmed terminal handle. No Orca namespace is added.

## T3 Code `main` snapshot

Reviewed `pingdotgg/t3code@38576e11ca947446aa272b45154539762a926c96`. The latest-release tag `v0.1.15` points to the earlier commit `4a68c84103da3859d8b363a009216590b1b795ed`.

- [Host CLI guide](https://github.com/pingdotgg/t3code/blob/38576e11ca947446aa272b45154539762a926c96/docs/user/outside-agents.md#host-scripts-t3-thread)
- [`thread show` implementation](https://github.com/pingdotgg/t3code/blob/38576e11ca947446aa272b45154539762a926c96/apps/server/src/cli/thread.ts#L1211-L1250)
- [Orchestrator MCP result contract](https://github.com/pingdotgg/t3code/blob/38576e11ca947446aa272b45154539762a926c96/packages/contracts/src/orchestratorMcp.ts#L525-L573)

`t3code_hydrate.py inspect <thread-id>` calls only `t3 thread show <thread-id> --messages <N> --json`, adding `--base-dir` only when requested. It requires the already-running local T3 server; `T3CODE_HOME` is inherited by the CLI. The documented CLI path creates a temporary local MCP session for the read and currently requests `full-access`; this is a T3 CLI behavior, not a reason to call a write command. The hydrator never starts a server, sends a thread message, or reads T3 SQLite files.

The pinned result exposes T3 thread, project/worktree, branch, message, pending-request and provider-instance fields. It does not expose a native provider session ID or a driver mapping. `providerInstanceId` and T3 run IDs are not treated as native session IDs. The report therefore sets `dispatch_eligible: false`, recommends `clipboard`, and emits exact OMP, Codex, Pi and OpenCode hydrator command forms with explicit verified-ID/store placeholders. None may run until a separate source establishes that native mapping. Pending request counts and question IDs are reported; approval details are unavailable.

## Goal handoff boundary

Orca's Goal display and T3's provider Goal UI do not create a generic cross-agent Goal API. Keep Goal state with the provider-native session and use [goal-adapters.md](goal-adapters.md) to decide whether a native command is available. The T3 hydrator remains read-only; `thread send` is not a Goal bridge and can answer a pending question. Orca terminal routing remains separate from Orca orchestration writes.

## Deliberate cuts

No GUI/Web automation, private Orca sockets or runtime tokens, Orca-managed-agent messaging, Orca worktree mutation, T3 `thread send`, T3 server startup, or T3 SQLite parsing. Offline tests use mocked documented CLI output only; live receipt timing, permissions, and the temporary T3 MCP session are not exercised.
