"""Deterministic session clustering for the dashboard sidebar.

A cluster groups sessions that belong to the same logical task or slice:

1. Shared pull-request number parsed from the session title/metadata and from a
   linked Kanban task's title, body, comments, or ``/pull/N`` URL. Sessions on
   the same Kanban component join that PR when any member names it.
2. Kanban ``task_links`` connected component, when a session is linked to a task
   (originating ``tasks.session_id``, workspace cwd, or task id in cwd/title)
   and no PR number is known.
3. Shared non-default git branch.

Singleton keys are dropped so the sidebar still renders those rows as ordinary
sessions. Missing or unreadable ``kanban.db`` files skip Kanban matching and
fall through.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Optional

_log = logging.getLogger(__name__)

_PR_RE = re.compile(r"(?:PR\s*)?#(\d+)\b|/pull/(\d+)\b", re.IGNORECASE)
_DEFAULT_BRANCHES = frozenset({"main", "master", "develop", "dev", "trunk"})
_TASK_ID_RE = re.compile(r"\bt_[0-9a-f]{8}\b", re.IGNORECASE)
_SESSION_PR_FIELDS = ("title", "preview", "cwd", "git_branch")


class _UnionFind:
    def __init__(self) -> None:
        self._parent: dict[str, str] = {}

    def add(self, item: str) -> None:
        self._parent.setdefault(item, item)

    def find(self, item: str) -> str:
        self.add(item)
        parent = self._parent[item]
        if parent != item:
            parent = self.find(parent)
            self._parent[item] = parent
        return parent

    def union(self, left: str, right: str) -> None:
        root_l, root_r = self.find(left), self.find(right)
        if root_l == root_r:
            return
        # Deterministic: the lexicographically smaller id is the component root.
        if root_l < root_r:
            self._parent[root_r] = root_l
        else:
            self._parent[root_l] = root_r


def _kanban_db_paths() -> list[Path]:
    from hermes_cli.kanban_db import boards_root, kanban_home

    home = kanban_home()
    paths = [home / "kanban.db"]
    root = boards_root()
    if root.is_dir():
        for child in sorted(root.iterdir()):
            if child.is_dir():
                paths.append(child / "kanban.db")
    return [path for path in paths if path.is_file()]


def _task_text(task: dict[str, Any]) -> str:
    parts = [str(task.get("title") or ""), str(task.get("body") or "")]
    parts.extend(str(item) for item in task.get("comments") or ())
    return "\n".join(part for part in parts if part)


def _read_kanban_graph(paths: Iterable[Path]) -> tuple[dict[str, dict[str, Any]], _UnionFind]:
    tasks: dict[str, dict[str, Any]] = {}
    graph = _UnionFind()
    for path in paths:
        conn: Optional[sqlite3.Connection] = None
        try:
            from hermes_cli.sqlite_safe_read import connect_tracked

            conn = connect_tracked(path, isolation_level=None)
            conn.row_factory = sqlite3.Row
            for row in conn.execute(
                "SELECT id, title, body, session_id, workspace_path, branch_name, created_at FROM tasks"
            ):
                task_id = str(row["id"] or "")
                if not task_id:
                    continue
                graph.add(task_id)
                tasks[task_id] = {
                    "id": task_id,
                    "title": str(row["title"] or ""),
                    "body": str(row["body"] or ""),
                    "session_id": str(row["session_id"] or "") or None,
                    "workspace_path": str(row["workspace_path"] or "") or None,
                    "branch_name": str(row["branch_name"] or "") or None,
                    "created_at": int(row["created_at"] or 0),
                    "parents": [],
                    "comments": [],
                }
            for row in conn.execute("SELECT parent_id, child_id FROM task_links"):
                parent_id, child_id = str(row["parent_id"] or ""), str(row["child_id"] or "")
                if parent_id and child_id:
                    graph.union(parent_id, child_id)
                    if child_id in tasks:
                        tasks[child_id]["parents"].append(parent_id)
            try:
                comment_rows = conn.execute("SELECT task_id, body FROM task_comments")
            except sqlite3.Error:
                comment_rows = ()
            for row in comment_rows:
                task_id = str(row["task_id"] or "")
                if task_id in tasks and row["body"]:
                    tasks[task_id]["comments"].append(str(row["body"]))
        except Exception:  # health: allow BLE001 -- a missing/unreadable board must not fail the session list
            _log.debug("kanban cluster graph skipped for %s", path, exc_info=True)
        finally:
            if conn is not None:
                conn.close()
    return tasks, graph


def _session_ids(row: dict[str, Any]) -> set[str]:
    ids = {str(row.get("id") or "")}
    for item in row.get("_lineage_ids") or ():
        if item:
            ids.add(str(item))
    ids.discard("")
    return ids


def _norm_path(value: Optional[str]) -> str:
    return str(value or "").rstrip("/\\")


def _match_task(row: dict[str, Any], tasks: dict[str, dict[str, Any]]) -> Optional[dict[str, Any]]:
    session_ids = _session_ids(row)
    cwd = _norm_path(row.get("cwd"))
    title = str(row.get("title") or "")
    title_ids = {match.group(0).lower() for match in _TASK_ID_RE.finditer(title)}
    cwd_ids = {match.group(0).lower() for match in _TASK_ID_RE.finditer(cwd)}
    for task in tasks.values():
        if task["session_id"] and task["session_id"] in session_ids:
            return task
        workspace = _norm_path(task["workspace_path"])
        if cwd and workspace and (cwd == workspace or cwd.startswith(workspace + "/") or cwd.startswith(workspace + "\\")):
            return task
        task_id = task["id"].lower()
        if task_id in title_ids or task_id in cwd_ids:
            return task
        if cwd and (cwd.endswith("/" + task["id"]) or cwd.endswith("\\" + task["id"])):
            return task
    return None


def extract_pr_number(text: Optional[str]) -> Optional[str]:
    match = _PR_RE.search(text or "")
    if match is None:
        return None
    return match.group(1) or match.group(2)


def _first_pr(texts: Iterable[Optional[str]]) -> Optional[str]:
    for text in texts:
        pr = extract_pr_number(text)
        if pr:
            return pr
    return None


def _session_pr(row: dict[str, Any]) -> Optional[str]:
    blobs = [row.get(field) for field in _SESSION_PR_FIELDS]
    for key in ("metadata", "model_config"):
        value = row.get(key)
        if isinstance(value, dict):
            blobs.extend(str(item) for item in value.values() if item is not None)
        elif value:
            blobs.append(str(value))
    return _first_pr(blobs)


def _component_tasks(task_id: str, tasks: dict[str, dict[str, Any]], graph: _UnionFind) -> list[dict[str, Any]]:
    component = graph.find(task_id)
    return [task for task in tasks.values() if graph.find(task["id"]) == component]


def _component_pr(task: dict[str, Any], tasks: dict[str, dict[str, Any]], graph: _UnionFind) -> Optional[str]:
    found = {pr for member in _component_tasks(task["id"], tasks, graph) if (pr := extract_pr_number(_task_text(member)))}
    return next(iter(found)) if len(found) == 1 else None


def _feature_branch(row: dict[str, Any], task: Optional[dict[str, Any]]) -> Optional[str]:
    for candidate in (row.get("git_branch"), None if task is None else task.get("branch_name")):
        branch = str(candidate or "").strip()
        if branch and branch.lower() not in _DEFAULT_BRANCHES:
            return branch
    return None


def _component_root_id(task_id: str, tasks: dict[str, dict[str, Any]], graph: _UnionFind) -> str:
    """Pick a stable representative: a component task with no in-component parent,
    then oldest ``created_at``, then smallest id."""
    members = _component_tasks(task_id, tasks, graph)
    component = graph.find(task_id)
    roots = [
        task for task in members
        if not any(graph.find(parent) == component for parent in task.get("parents") or ())
    ] or members
    roots.sort(key=lambda task: (task.get("created_at") or 0, task["id"]))
    return roots[0]["id"] if roots else task_id


def _cluster_title_for_kanban(root_id: str, tasks: dict[str, dict[str, Any]], members: list[dict[str, Any]]) -> str:
    root = tasks.get(root_id) or {}
    title = str(root.get("title") or "").strip()
    pr = next((extract_pr_number(row.get("title")) for row in members if extract_pr_number(row.get("title"))), None)
    if pr and title and f"#{pr}" not in title:
        return f"PR #{pr} · {title}"
    if title:
        return title
    if pr:
        return f"PR #{pr}"
    return root_id


def annotate_session_clusters(
    sessions: list[dict[str, Any]],
    *,
    kanban_paths: Optional[Iterable[Path]] = None,
) -> list[dict[str, Any]]:
    """Stamp ``cluster_key`` / ``cluster_title`` on *sessions* in place and return them.

    Keys shared by only one row in *sessions* are cleared so the UI can keep
    those rows unclustered.
    """
    paths = list(kanban_paths) if kanban_paths is not None else _kanban_db_paths()
    tasks, graph = _read_kanban_graph(paths)
    matched: list[Optional[dict[str, Any]]] = []
    session_prs: list[Optional[str]] = []
    component_prs: dict[str, set[str]] = {}

    for row in sessions:
        task = _match_task(row, tasks) if tasks else None
        pr = _session_pr(row)
        if pr is None and task is not None:
            pr = _component_pr(task, tasks, graph) or extract_pr_number(_task_text(task))
        matched.append(task)
        session_prs.append(pr)
        if task is not None and pr:
            component_prs.setdefault(graph.find(task["id"]), set()).add(pr)

    assigned: list[tuple[Optional[str], Optional[str]]] = []
    members_by_key: dict[str, list[dict[str, Any]]] = {}
    for row, task, pr in zip(sessions, matched, session_prs):
        if pr is None and task is not None:
            shared = component_prs.get(graph.find(task["id"]), set())
            if len(shared) == 1:
                pr = next(iter(shared))
        key: Optional[str] = None
        title: Optional[str] = None
        if pr:
            key = f"pr:{pr}"
            title = f"PR #{pr}"
        elif task is not None:
            root_id = _component_root_id(task["id"], tasks, graph)
            key = f"kanban:{root_id}"
        else:
            branch = _feature_branch(row, None)
            if branch:
                key = f"branch:{branch}"
                title = branch
        assigned.append((key, title))
        if key:
            members_by_key.setdefault(key, []).append(row)

    titles: dict[str, str] = {}
    for key, members in members_by_key.items():
        if key.startswith("kanban:"):
            titles[key] = _cluster_title_for_kanban(key.split(":", 1)[1], tasks, members)
        elif key.startswith("pr:"):
            titles[key] = f"PR #{key.split(':', 1)[1]}"
        else:
            titles[key] = key.split(":", 1)[1]

    for row, (key, _title) in zip(sessions, assigned):
        if key and len(members_by_key.get(key, ())) >= 2:
            row["cluster_key"] = key
            row["cluster_title"] = titles[key]
        else:
            row.pop("cluster_key", None)
            row.pop("cluster_title", None)
    return sessions
