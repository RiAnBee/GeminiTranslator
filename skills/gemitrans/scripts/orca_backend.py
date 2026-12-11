"""Shared, fail-closed Orca terminal CLI adapter for provider executor panes."""

from __future__ import annotations

import json
import os
import shutil

from typing import Any, Dict, List, Optional, Tuple
from codex_runtime import run_command

EXECUTORS = {"omp", "codex", "pi", "opencode"}


def _unavailable(reason: str, binary: Optional[str] = None) -> Dict[str, Any]:
    return {"backend": "orca", "available": False, "reason": reason, "binary": binary, "candidates": []}


def _object(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _json_object(text: str) -> Optional[Dict[str, Any]]:
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        return None
    return _object(value)


def _result_object(text: str) -> Optional[Dict[str, Any]]:
    value = _json_object(text)
    if value is None:
        return None
    nested = value.get("result")
    return _object(nested) if isinstance(nested, dict) else value


def _resolve_binary() -> Optional[str]:
    return shutil.which("orca")


def _managed_panes(worktree_data: Dict[str, Any]) -> Optional[set]:
    if worktree_data.get("truncated") is True:
        return None
    top_level_agents = worktree_data.get("agents")
    worktrees = worktree_data.get("worktrees")
    if (("agents" in worktree_data and not isinstance(top_level_agents, list))
            or ("worktrees" in worktree_data and not isinstance(worktrees, list))):
        return None
    if not isinstance(top_level_agents, list) and not isinstance(worktrees, list):
        return None
    collections = []
    if isinstance(top_level_agents, list):
        collections.append(top_level_agents)
    if isinstance(worktrees, list):
        for worktree in worktrees:
            agents = _object(worktree).get("agents")
            if not isinstance(agents, list):
                return None
            collections.append(agents)

    panes = set()
    for collection in collections:
        for agent in collection:
            key = _object(agent).get("paneKey")
            if not isinstance(key, str) or not key:
                return None
            panes.add(key)
    return panes


def _pane_key(row: Dict[str, Any]) -> str:
    tab_id, leaf_id = row.get("tabId"), row.get("leafId")
    if not isinstance(tab_id, str) or not tab_id or not isinstance(leaf_id, str) or not leaf_id:
        return ""
    return f"{tab_id}:{leaf_id}"


def _identity(row: Dict[str, Any]) -> str:
    value = row.get("agentIdentity")
    if isinstance(value, str):
        return value.casefold()
    # Some older peers may wrap the type in an object. Never use an ID from it.
    if isinstance(value, dict):
        return str(value.get("type") or value.get("agent") or "").casefold()
    return ""


def probe(executor: str, *, explicit: bool = False, binary: Optional[str] = None) -> Dict[str, Any]:
    """List only verified, non-managed external CLI panes for one executor."""
    if executor not in EXECUTORS:
        return _unavailable(f"Unsupported Orca executor: {executor}.", binary)
    caller = os.environ.get("ORCA_TERMINAL_HANDLE", "").strip()
    if not explicit and not caller:
        return _unavailable("Orca auto-probe requires ORCA_TERMINAL_HANDLE.", binary)
    if not caller and any(key.startswith("ORCA_") and value for key, value in os.environ.items()):
        return _unavailable("Orca environment detected without a reliable ORCA_TERMINAL_HANDLE; refusing self-unsafe discovery.", binary)
    binary = binary or _resolve_binary()
    if not binary:
        return _unavailable("orca binary not found.")

    rc, raw, err = run_command([binary, "terminal", "list", "--json"], timeout=8)
    if rc:
        return _unavailable((err or raw).strip() or "orca terminal list failed.", binary)
    terminal_data = _result_object(raw)
    terminals = terminal_data.get("terminals") if terminal_data is not None else None
    host_scope = _object(terminal_data.get("hostScope")) if terminal_data is not None else {}
    host_ids = host_scope.get("hostIds")
    omitted_host_ids = host_scope.get("omittedHostIds")
    if (not isinstance(terminals, list) or not isinstance(host_ids, list)
            or any(not isinstance(value, str) or not value for value in host_ids)
            or not isinstance(omitted_host_ids, list) or omitted_host_ids):
        return _unavailable("orca terminal list returned unverifiable or incomplete hostScope coverage.", binary)

    rc, raw, err = run_command([binary, "worktree", "ps", "--json"], timeout=8)
    if rc:
        return _unavailable((err or raw).strip() or "orca worktree ps failed; pane ownership is unknown.", binary)
    worktree_data = _result_object(raw)
    managed = _managed_panes(worktree_data) if worktree_data is not None else None
    if managed is None:
        return _unavailable("orca worktree ps returned incomplete or truncated agent pane ownership.", binary)
    candidates: List[Dict[str, Any]] = []
    for value in terminals:
        row = _object(value)
        handle = row.get("handle")
        host_id = row.get("executionHostId")
        pane_key = _pane_key(row)
        if (not isinstance(handle, str) or not handle or handle == caller or not pane_key
                or not isinstance(host_id, str) or host_id not in host_ids
                or row.get("connected") is False or row.get("writable") is False
                or _identity(row) != executor):
            continue
        if (pane_key in managed or any(row.get(key) is True
                                       for key in ("orcaManaged", "managedAgent", "managedByOrca"))):
            continue
        worktree_path = row.get("worktreePath")
        candidate = {
            "target": handle,
            "cwd": worktree_path if isinstance(worktree_path, str) else "",
            "title": str(row.get("paneTitle") or ""),
            "session_id": "",
            "launch_session_id": "",
            "launch_thread_id": "",
            "is_omp": executor == "omp",
            "agent_identity": executor,
            "tab_id": row.get("tabId"),
            "execution_host_id": host_id,
            "leaf_id": row.get("leafId"),
            "worktree_id": row.get("worktreeId"),
        }
        candidates.append(candidate)
    return {"backend": "orca", "available": bool(candidates), "binary": binary,
            "candidates": candidates,
            "reason": "" if candidates else "No independently confirmed non-Orca-managed provider CLI pane found."}


def _confirmed(executor: str, target: str, binary: Optional[str]) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    if not target:
        return None, _unavailable("Orca read/send requires an explicitly confirmed --target handle.", binary)
    current = probe(executor, explicit=True, binary=binary)
    if not current.get("available"):
        return None, current
    matches = [row for row in current["candidates"] if row["target"] == target]
    if len(matches) != 1:
        return None, _unavailable("Orca target is no longer a unique confirmed external CLI pane; inspect and rediscover.", binary)
    return matches[0], current


def _read_terminal_screen(binary: str, target: str, *, lines: int) -> Dict[str, Any]:
    rc, raw, err = run_command([binary, "terminal", "read", "--screen", "--terminal", target, "--json"], timeout=10)
    if rc:
        return {"ok": False, "error": (err or raw).strip() or "orca terminal read failed.",
                "backend": "orca", "target": target}
    result = _result_object(raw)
    terminal = _object(result.get("terminal")) if result is not None else {}
    tail = terminal.get("tail")
    if not isinstance(tail, list):
        return {"ok": False, "error": "orca terminal read returned malformed JSON (expected terminal.tail).",
                "backend": "orca", "target": target}
    return {"ok": True, "backend": "orca", "target": target,
            "screen": "\n".join(str(line) for line in tail[-lines:]),
            "terminal_status": terminal.get("status"), "source": terminal.get("source")}


def read_screen(executor: str, binary: str, target: str, *, lines: int = 120) -> Dict[str, Any]:
    if not isinstance(lines, int) or lines < 1:
        return {"ok": False, "error": "lines must be positive."}
    row, status = _confirmed(executor, target, binary)
    if row is None:
        return {"ok": False, "error": status.get("reason", "Orca target is not confirmed.")}
    return _read_terminal_screen(binary, target, lines=lines)


def _blocked(text: str) -> bool:
    lowered = text.casefold().strip()
    return lowered in {"permission", "trust", "approval", "blocked"} or any(token in lowered for token in (
        "agent_prompt_blocked", "approval-unseen", "permission menu", "trust menu", "approval menu",
        "permission required", "permission prompt", "trust prompt", "trust this", "do you trust",
        "approval prompt", "approve this command", "allow this command", "allow once",
    ))


def send(executor: str, binary: str, target: str, text: str, *, wait_seconds: int = 0) -> Dict[str, Any]:
    row, status = _confirmed(executor, target, binary)
    if row is None:
        return {"ok": False, "backend": "orca", "target": target or None,
                "delivery_status": "not_sent", "error": status.get("reason", "Orca target is not confirmed.")}
    if not text:
        return {"ok": False, "backend": "orca", "target": target,
                "delivery_status": "not_sent", "error": "Spec text is empty."}
    screen = _read_terminal_screen(binary, target, lines=80)
    if not screen.get("ok"):
        return {"ok": False, "backend": "orca", "target": target, "delivery_status": "not_sent",
                "error": f"Could not inspect the Orca target before sending: {screen.get('error', 'screen read failed')}"}
    if screen.get("source") != "screen":
        return {"ok": False, "backend": "orca", "target": target, "delivery_status": "not_sent",
                "error": "The current Orca screen is unavailable; input was not sent."}
    if _blocked(screen["screen"]):
        return {"ok": False, "backend": "orca", "target": target, "delivery_status": "blocked_permission",
                "delivery_uncertain": False, "submitted": False,
                "error": "The Orca screen shows a permission, approval, or trust prompt; input was not sent."}
    row, status = _confirmed(executor, target, binary)
    if row is None:
        return {"ok": False, "backend": "orca", "target": target, "delivery_status": "not_sent",
                "error": status.get("reason", "Orca target changed before send.")}
    argv = [binary, "terminal", "send", "--terminal", target, "--text", text, "--enter"]
    if wait_seconds > 0:
        argv.extend(("--wait-submit", str(min(wait_seconds, 3600))))
    argv.append("--json")
    timeout = max(10, wait_seconds + 15) if wait_seconds else 15
    rc, raw, err = run_command(argv, timeout=timeout)
    if rc:
        detail = (err or raw).strip()
        if rc == 124 or "timed out" in detail.casefold():
            return {"ok": False, "backend": "orca", "target": target, "delivery_status": "timeout",
                    "delivery_uncertain": True, "error": detail or "Orca send timed out; inspect before retrying."}
        if _blocked(detail):
            return {"ok": False, "backend": "orca", "target": target, "delivery_status": "blocked_permission",
                    "error": detail or "Orca reports a permission or trust prompt."}
        return {"ok": False, "backend": "orca", "target": target, "delivery_status": "accepted_false",
                "error": detail or f"orca terminal send failed ({rc})."}

    result = _result_object(raw)
    receipt = _object(result.get("send")) if result is not None else {}
    if not receipt and result is not None and "accepted" in result:
        receipt = result
    if not receipt:
        # A zero exit without a parseable receipt cannot prove whether input reached the pane.
        return {"ok": True, "backend": "orca", "target": target, "delivery_status": "input_accepted",
                "delivery_uncertain": True, "warning": "No structured Orca receipt; inspect the pane before any retry.",
                "stdout": raw.strip()}
    if receipt.get("accepted") is not True:
        reason = str(receipt.get("refusedReason") or "")
        blocked = reason in {"permission", "approval-unseen"} or _blocked(reason)
        return {"ok": False, "backend": "orca", "target": target,
                "delivery_status": "blocked_permission" if blocked else "accepted_false",
                "error": reason or "Orca refused terminal input.", "receipt": receipt}
    prompt = _object(receipt.get("prompt"))
    stages = prompt.get("stages") if isinstance(prompt.get("stages"), list) else []
    observation = str(prompt.get("observation") or "")
    if _blocked(observation):
        return {"ok": False, "backend": "orca", "target": target, "delivery_status": "blocked_permission",
                "error": f"Orca reported a {observation} prompt; input was not confirmed as submitted.",
                "receipt": receipt}
    if "turn_started" in stages:
        return {"ok": True, "backend": "orca", "target": target, "delivery_status": "turn_started",
                "submitted": True, "receipt": receipt}
    return {"ok": True, "backend": "orca", "target": target, "delivery_status": "input_accepted",
            "delivery_uncertain": True, "submitted": False, "receipt": receipt,
            "warning": "Input was accepted but turn start was not observed; inspect before any retry."}
