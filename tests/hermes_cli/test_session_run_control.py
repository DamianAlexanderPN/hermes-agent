"""Sidebar pause registry and run-state annotation."""

from pathlib import Path

from hermes_cli.session_run_control import (
    annotate_run_states,
    read_paused_ids,
    session_is_paused,
    set_session_paused,
)


def test_pause_file_round_trip(tmp_path):
    home = tmp_path / "profile"
    home.mkdir()
    set_session_paused(home, "sess-1", True)
    assert session_is_paused(home, "sess-1")
    assert read_paused_ids(home) == {"sess-1"}
    set_session_paused(home, "sess-1", False)
    assert not session_is_paused(home, "sess-1")


def test_annotate_prefers_paused_over_running(tmp_path):
    home = tmp_path / "default"
    home.mkdir()
    set_session_paused(home, "paused-1", True)
    rows = [
        {"id": "paused-1", "profile": "default"},
        {"id": "live-1", "profile": "default"},
        {"id": "idle-1", "profile": "default"},
    ]
    annotate_run_states(
        rows,
        homes_by_profile={"default": home},
        running_by_profile={"default": {"paused-1", "live-1"}},
    )
    assert rows[0]["run_state"] == "paused"
    assert rows[1]["run_state"] == "running"
    assert rows[2]["run_state"] == "idle"


def test_missing_pause_file_is_empty(tmp_path):
    assert read_paused_ids(tmp_path) == set()
    assert Path(tmp_path / "session_pauses.json").exists() is False


def test_running_kanban_run_marks_cross_profile_session(tmp_path, monkeypatch):
    """An active Kanban run on a non-default profile is running even when live session.list hides it."""
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("HERMES_KANBAN_HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    from hermes_cli import kanban_db as kb
    from hermes_cli import kanban_db_connect as kbc
    from hermes_cli.session_run_control import collect_running_by_profile

    kb.init_db()
    worker_home = tmp_path / "profiles" / "devin"
    worker_home.mkdir(parents=True)
    workspace = home / "kanban" / "workspaces" / "recheck"
    workspace.mkdir(parents=True)

    with kbc.connect_closing() as conn:
        task_id = kb.create_task(
            conn,
            title="Dev-Re-Check PR #592",
            assignee="devin",
            workspace_path=str(workspace),
        )
        conn.execute("UPDATE tasks SET status = 'ready' WHERE id = ?", (task_id,))
    with kbc.connect_closing() as conn:
        claimed = kb.claim_task(conn, task_id)
        assert claimed is not None
        kb._append_event(
            conn,
            task_id,
            "owner_admitted",
            {"session_id": "devin-recheck", "request_id": "kanban:test"},
            run_id=claimed.current_run_id,
        )

    rows = [
        {
            "id": "devin-recheck",
            "profile": "devin",
            "source": "kanban",
            "cwd": str(workspace),
            "title": "Dev-Re-Check PR #592",
        },
        {"id": "idle-cron", "profile": "default", "source": "cron", "title": "cron"},
    ]
    running = collect_running_by_profile(
        rows,
        homes_by_profile={"default": home, "devin": worker_home},
        kanban_paths=[home / "kanban.db"],
        gateway_running={"default": set(), "devin": set()},
    )
    annotate_run_states(
        rows,
        homes_by_profile={"default": home, "devin": worker_home},
        running_by_profile=running,
    )
    assert rows[0]["run_state"] == "running"
    assert rows[1]["run_state"] == "idle"


def test_running_kanban_workspace_matches_worker_cwd_without_owner_receipt(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("HERMES_KANBAN_HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    from hermes_cli import kanban_db as kb
    from hermes_cli import kanban_db_connect as kbc
    from hermes_cli.session_run_control import collect_running_by_profile

    kb.init_db()
    worker_home = tmp_path / "profiles" / "tim"
    worker_home.mkdir(parents=True)
    workspace = home / "kanban" / "workspaces" / "shopware"
    workspace.mkdir(parents=True)

    with kbc.connect_closing() as conn:
        task_id = kb.create_task(
            conn,
            title="Shopware service",
            assignee="tim",
            workspace_path=str(workspace),
        )
        conn.execute("UPDATE tasks SET status = 'ready' WHERE id = ?", (task_id,))
    with kbc.connect_closing() as conn:
        assert kb.claim_task(conn, task_id) is not None

    rows = [
        {
            "id": "tim-worker",
            "profile": "tim",
            "source": "kanban",
            "cwd": str(workspace / "src"),
            "title": "Shopware service",
        }
    ]
    running = collect_running_by_profile(
        rows,
        homes_by_profile={"tim": worker_home},
        kanban_paths=[home / "kanban.db"],
        gateway_running={"tim": set()},
    )
    annotate_run_states(rows, homes_by_profile={"tim": worker_home}, running_by_profile=running)
    assert rows[0]["run_state"] == "running"


def test_live_probe_attaches_as_the_target_profile_home(tmp_path, monkeypatch):
    """Cross-profile live probes must mint the ticket for the listed profile, not the launch home."""
    launch = tmp_path / "default"
    other = tmp_path / "devin"
    launch.mkdir()
    other.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(launch))

    seen = {}

    class _Discovery:
        endpoint = object()

    def _discover(home, timeout=0.6):
        seen["discover"] = str(home)
        return _Discovery()

    class _Client:
        async def rpc(self, method, **params):
            from hermes_constants import get_hermes_home

            seen["connect_home"] = str(get_hermes_home())
            seen["method"] = method
            return {"sessions": [{"session_id": "devin-live", "running": True}]}

    class _Conn:
        async def __aenter__(self):
            return _Client()

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr("hermes_cli.gateway_runtime.discover_gateway_endpoint", _discover)
    monkeypatch.setattr("hermes_cli.gateway_client.connect_gateway", lambda **kwargs: _Conn())

    from hermes_cli.session_run_control import probe_running_ids

    running = probe_running_ids({"devin": other})
    assert running["devin"] == {"devin-live"}
    assert seen["discover"] == str(other)
    assert seen["connect_home"] == str(other)
