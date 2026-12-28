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
    from hermes_cli.gateway_client import GatewayClientError, connect_gateway
    from hermes_cli.gateway_runtime import discover_gateway_endpoint

    discovery = await asyncio.to_thread(discover_gateway_endpoint, home, timeout=0.6)
    if discovery.endpoint is None:
        return set()
    try:
        async with connect_gateway(endpoint=discovery.endpoint) as client:
            result = await client.rpc("session.list", scope="live", limit=200)
    except (GatewayClientError, OSError, TimeoutError):
        _log.debug("live session probe failed for %s", home, exc_info=True)
        return set()
    running = set()
    for row in result.get("sessions") or ():
        if row.get("running") and row.get("session_id"):
            running.add(str(row["session_id"]))
    return running


def probe_running_ids(homes_by_profile: dict[str, Path]) -> dict[str, set[str]]:
    async def _all():
        out: dict[str, set[str]] = {}
        for profile, home in homes_by_profile.items():
            out[profile] = await _live_running_ids(home)
        return out

    result = _run_sync(_all())
    return result if isinstance(result, dict) else {}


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
    try:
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
