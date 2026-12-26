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
