"""Sidebar run-state: live turn detection plus durable pause/resume.

A pause interrupts the running turn through the profile's gateway owner and
records the session id in ``<profile_home>/session_pauses.json``. Admission and
TUI prompt dispatch refuse a paused session until resume clears that record.
The transcript stays intact; resume only lifts the hold.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Optional

_log = logging.getLogger(__name__)

PAUSE_FILE = "session_pauses.json"
RUN_IDLE = "idle"
RUN_RUNNING = "running"
RUN_PAUSED = "paused"


def pause_path(home: Path | str) -> Path:
    return Path(home) / PAUSE_FILE


def read_paused_ids(home: Path | str) -> set[str]:
    path = pause_path(home)
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return set()
    ids = raw.get("paused") if isinstance(raw, dict) else None
    if not isinstance(ids, list):
        return set()
    return {str(item) for item in ids if str(item).strip()}


def write_paused_ids(home: Path | str, ids: Iterable[str]) -> None:
    path = pause_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"paused": sorted({str(item) for item in ids if str(item).strip()})}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)


def set_session_paused(home: Path | str, session_id: str, paused: bool) -> set[str]:
    ids = read_paused_ids(home)
    if paused:
        ids.add(session_id)
    else:
        ids.discard(session_id)
    write_paused_ids(home, ids)
    return ids


def session_is_paused(home: Path | str | None, session_id: str | None) -> bool:
    if not home or not session_id:
        return False
    paused = read_paused_ids(home)
    return session_id in paused


def _row_ids(row: dict[str, Any]) -> set[str]:
    ids = {str(row.get("id") or "")}
    for item in row.get("_lineage_ids") or ():
        if item:
            ids.add(str(item))
    ids.discard("")
    return ids


def annotate_run_states(
    sessions: list[dict[str, Any]],
    *,
    homes_by_profile: dict[str, Path],
    running_by_profile: Optional[dict[str, set[str]]] = None,
) -> list[dict[str, Any]]:
    """Stamp ``run_state`` on each listed row. Paused wins over a still-settling turn."""
    running_by_profile = running_by_profile or {}
    paused_by_profile = {
        profile: read_paused_ids(home) for profile, home in homes_by_profile.items()
    }
    for row in sessions:
        profile = str(row.get("profile") or "")
        ids = _row_ids(row)
        if ids & paused_by_profile.get(profile, set()):
            row["run_state"] = RUN_PAUSED
        elif ids & running_by_profile.get(profile, set()):
            row["run_state"] = RUN_RUNNING
        else:
            row["run_state"] = RUN_IDLE
    return sessions


def _run_sync(coro):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    # A sync FastAPI handler runs in a worker thread; if a loop is already
    # running on this thread, skip the live probe rather than nest loops.
    coro.close()
    return {}


async def _live_running_ids(home: Path) -> set[str]:
    from agent.runtime_scope import bind_profile_scope
    from hermes_cli.gateway_client import GatewayClientError, connect_gateway
    from hermes_cli.gateway_runtime import discover_gateway_endpoint

    discovery = await asyncio.to_thread(discover_gateway_endpoint, home, timeout=0.6)
    if discovery.endpoint is None:
        return set()
    # connect_gateway mints the attach ticket for get_hermes_home(); bind the
    # listed profile so a dashboard on default can see other profiles' live turns.
    try:
        with bind_profile_scope(home, hydrate_secrets=False):
            async with connect_gateway(endpoint=discovery.endpoint) as client:
                result = await client.rpc("session.list", scope="live", limit=200)
    except (GatewayClientError, OSError, TimeoutError):
        _log.debug("live session probe failed for %s", home, exc_info=True)
        return set()
    running = set()
    for row in result.get("sessions") or ():
        session_id = row.get("session_id") or row.get("id")
        if row.get("running") and session_id:
            running.add(str(session_id))
    return running


def probe_running_ids(homes_by_profile: dict[str, Path]) -> dict[str, set[str]]:
    async def _all():
        out: dict[str, set[str]] = {}
        for profile, home in homes_by_profile.items():
            out[profile] = await _live_running_ids(home)
        return out

    result = _run_sync(_all())
    return result if isinstance(result, dict) else {}


def _norm_path(value: Optional[str]) -> str:
    return str(value or "").rstrip("/\\")


def _cwd_under(cwd: str, workspace: str) -> bool:
    if not cwd or not workspace:
        return False
    return cwd == workspace or cwd.startswith(workspace + "/") or cwd.startswith(workspace + "\\")


def _owner_session_id(conn, task_id: str, run_id: Optional[int]) -> Optional[str]:
    if run_id is None:
        return None
    row = conn.execute(
        "SELECT payload FROM task_events WHERE task_id = ? AND run_id = ? AND kind = 'owner_admitted' "
        "ORDER BY id DESC LIMIT 1",
        (task_id, run_id),
    ).fetchone()
    if row is None:
        return None
    try:
        payload = json.loads(row["payload"] if hasattr(row, "keys") else row[0])
    except (TypeError, ValueError, json.JSONDecodeError):
        return None
    session_id = payload.get("session_id") if isinstance(payload, dict) else None
    return str(session_id) if session_id else None


def _running_kanban_attempts(paths: Iterable[Path]) -> list[dict[str, Any]]:
    attempts: list[dict[str, Any]] = []
    for path in paths:
        conn = None
        try:
            from hermes_cli.sqlite_safe_read import connect_tracked

            conn = connect_tracked(path, isolation_level=None)
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT t.id, t.assignee, t.workspace_path, t.current_run_id, r.profile AS run_profile "
                "FROM tasks t JOIN task_runs r ON r.id = t.current_run_id "
                "WHERE t.status = 'running' AND r.status = 'running' AND r.ended_at IS NULL"
            )
            for row in rows:
                task_id = str(row["id"] or "")
                if not task_id:
                    continue
                attempts.append({
                    "task_id": task_id,
                    "assignee": str(row["assignee"] or row["run_profile"] or ""),
                    "workspace": _norm_path(row["workspace_path"]),
                    "session_id": _owner_session_id(conn, task_id, row["current_run_id"]),
                })
        except Exception:  # health: allow BLE001 -- a missing board must not empty the sidebar
            _log.debug("kanban running probe skipped for %s", path, exc_info=True)
        finally:
            if conn is not None:
                conn.close()
    return attempts


def _kanban_paths(kanban_paths: Optional[Iterable[Path]]) -> list[Path]:
    if kanban_paths is not None:
        return [Path(path) for path in kanban_paths]
    from hermes_cli.session_clusters import _kanban_db_paths

    return _kanban_db_paths()


def collect_running_by_profile(
    sessions: list[dict[str, Any]],
    homes_by_profile: dict[str, Path],
    *,
    kanban_paths: Optional[Iterable[Path]] = None,
    gateway_running: Optional[dict[str, set[str]]] = None,
) -> dict[str, set[str]]:
    """Live gateway turns plus active Kanban worker sessions, keyed by profile.

    ``session.list`` hides ``source=kanban`` workers, so a running card is
    recognised from ``task_runs`` (owner receipt session id, or the worker cwd
    under the task workspace) even when the assignee is not the launch profile.
    """
    running = {
        profile: set(ids)
        for profile, ids in (gateway_running if gateway_running is not None else probe_running_ids(homes_by_profile)).items()
    }
    for profile in homes_by_profile:
        running.setdefault(profile, set())
    attempts = _running_kanban_attempts(_kanban_paths(kanban_paths))
    if not attempts:
        return running
    by_session = {attempt["session_id"]: attempt for attempt in attempts if attempt.get("session_id")}
    for row in sessions:
        profile = str(row.get("profile") or "")
        ids = _row_ids(row)
        cwd = _norm_path(row.get("cwd"))
        matched = next((by_session[sid] for sid in ids if sid in by_session), None)
        if matched is None:
            for attempt in attempts:
                assignee = attempt["assignee"]
                if assignee and profile and assignee != profile:
                    continue
                if _cwd_under(cwd, attempt["workspace"]):
                    matched = attempt
                    break
        if matched is None:
            continue
        owner = matched["assignee"] or profile
        running.setdefault(owner, set()).update(ids)
        if profile:
            running.setdefault(profile, set()).update(ids)
    return running


def _store_generation(home: Path, session_id: str) -> Optional[int]:
    from hermes_cli.web_server_sessions import _open_session_db_at_path

    db_path = Path(home) / "state.db"
    if not db_path.exists():
        return None
    store = _open_session_db_at_path(db_path, read_only=True)
    try:
        record = store.sessions.get(session_id)
        return None if record is None else int(record.runtime_generation)
    finally:
        store.close()


async def interrupt_running_session(home: Path, session_id: str) -> bool:
    """Stop the live turn for *session_id* when the gateway reports one. Returns whether a stop was sent."""
    from hermes_cli.gateway_client import GatewayClientError, GatewayRPCError, connect_gateway
    from hermes_cli.gateway_runtime import discover_gateway_endpoint

    discovery = await asyncio.to_thread(discover_gateway_endpoint, home, timeout=1.5)
    if discovery.endpoint is None:
        return False
    from agent.runtime_scope import bind_profile_scope

    try:
        with bind_profile_scope(home, hydrate_secrets=False):
            async with connect_gateway(endpoint=discovery.endpoint) as client:
                listed = await client.rpc("session.list", scope="live", limit=200)
                match = next(
                    (row for row in listed.get("sessions") or ()
                     if str(row.get("session_id") or "") == session_id and row.get("running")),
                    None,
                )
                if match is None:
                    return False
                generation = match.get("execution_generation")
                if generation is None:
                    info = await client.rpc("session.info", session_id=session_id)
                    generation = info.get("execution_generation")
                if generation is None:
                    generation = _store_generation(home, session_id)
                if generation is None:
                    return False
                await client.rpc(
                    "session.interrupt", session_id=session_id, execution_generation=int(generation))
                return True
    except (GatewayClientError, GatewayRPCError, OSError, TimeoutError, TypeError, ValueError):
        _log.debug("pause interrupt failed for %s in %s", session_id, home, exc_info=True)
        return False
