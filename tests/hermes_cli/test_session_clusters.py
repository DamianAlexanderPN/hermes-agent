"""Dashboard session clustering: Kanban components, PR numbers, and branches."""

from pathlib import Path

from hermes_cli.session_clusters import annotate_session_clusters, extract_pr_number


def _session(session_id, title, **extra):
    row = {"id": session_id, "title": title, "cwd": extra.pop("cwd", None), "git_branch": extra.pop("git_branch", None)}
    row.update(extra)
    return row


def test_extract_pr_number_from_common_titles():
    assert extract_pr_number("VPIM PR #591 Finish: slice") == "591"
    assert extract_pr_number("review #589") == "589"
    assert extract_pr_number("no pull request here") is None


def test_pr_titles_share_a_cluster_key():
    rows = [
        _session("a", "VPIM PR #591 Finish"),
        _session("b", "VPIM PR #591 Dev-Review"),
        _session("c", "unrelated chat"),
    ]
    annotate_session_clusters(rows, kanban_paths=[])
    assert rows[0]["cluster_key"] == rows[1]["cluster_key"] == "pr:591"
    assert rows[0]["cluster_title"] == "PR #591"
    assert "cluster_key" not in rows[2]


def test_singleton_pr_stays_unclustered():
    rows = [_session("a", "VPIM PR #591 Finish")]
    annotate_session_clusters(rows, kanban_paths=[])
    assert "cluster_key" not in rows[0]


def test_feature_branch_clusters_when_no_pr():
    rows = [
        _session("a", "implement slice", git_branch="feat/shopware-slice-1"),
        _session("b", "review slice", git_branch="feat/shopware-slice-1"),
        _session("c", "other", git_branch="main"),
    ]
    annotate_session_clusters(rows, kanban_paths=[])
    assert rows[0]["cluster_key"] == rows[1]["cluster_key"] == "branch:feat/shopware-slice-1"
    assert "cluster_key" not in rows[2]


def test_kanban_connected_component_beats_pr_fallback(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("HERMES_KANBAN_HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    from hermes_cli import kanban_db as kb
    from hermes_cli import kanban_db_connect as kbc

    kb.init_db()
    with kbc.connect_closing() as conn:
        parent = kb.create_task(conn, title="Shopware Slice 1", session_id="tim-impl")
        child = kb.create_task(conn, title="Dev-Review", parents=(parent,))
        conn.execute("UPDATE tasks SET session_id = ? WHERE id = ?", ("devin-review", child))

    rows = [
        _session("tim-impl", "implementing"),
        _session("devin-review", "reviewing"),
        _session("other", "VPIM PR #591 Finish"),
    ]
    annotate_session_clusters(rows, kanban_paths=[home / "kanban.db"])
    assert rows[0]["cluster_key"] == rows[1]["cluster_key"]
    assert rows[0]["cluster_key"] == f"kanban:{parent}"
    assert "Shopware Slice 1" in rows[0]["cluster_title"]
    assert "cluster_key" not in rows[2]


def test_kanban_workspace_cwd_links_worker_session(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("HERMES_KANBAN_HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    from hermes_cli import kanban_db as kb
    from hermes_cli import kanban_db_connect as kbc

    kb.init_db()
    with kbc.connect_closing() as conn:
        task_id = kb.create_task(conn, title="Security-Review")
        workspace = home / "kanban" / "workspaces" / task_id
        conn.execute("UPDATE tasks SET workspace_path = ? WHERE id = ?", (str(workspace), task_id))

    rows = [
        _session("worker", "worker run", cwd=str(workspace)),
        _session("chat", "follow-up", cwd=str(workspace / "src")),
    ]
    annotate_session_clusters(rows, kanban_paths=[home / "kanban.db"])
    assert rows[0]["cluster_key"] == rows[1]["cluster_key"]
    assert rows[0]["cluster_title"] == "Security-Review"
