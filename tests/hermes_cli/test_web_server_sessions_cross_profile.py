"""GET /api/sessions?profile=all lists every profile and keeps single-profile mode."""

from pathlib import Path

import pytest


@pytest.fixture
def profiles_on_disk(tmp_path, monkeypatch, _isolate_hermes_home):
    from hermes_cli import profiles
    from hermes_constants import get_hermes_home

    default_home = get_hermes_home()
    profiles_root = default_home / "profiles"
    worker_home = profiles_root / "tim"
    for home in (default_home, worker_home):
        home.mkdir(parents=True, exist_ok=True)
        (home / "config.yaml").write_text("{}\n", encoding="utf-8")

    monkeypatch.setattr(profiles, "_get_default_hermes_home", lambda: default_home)
    monkeypatch.setattr(profiles, "_get_profiles_root", lambda: profiles_root)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    return {"default": default_home, "tim": worker_home}


@pytest.fixture
def client(profiles_on_disk):
    try:
        from starlette.testclient import TestClient
    except ImportError:
        pytest.skip("fastapi/starlette not installed")

    from hermes_cli.web_server import _SESSION_HEADER_NAME, _SESSION_TOKEN, app

    test_client = TestClient(app)
    test_client.headers[_SESSION_HEADER_NAME] = _SESSION_TOKEN
    return test_client


def _seed(home, session_id, title, source="cli"):
    from persistence_assembly import open_persistence, profile_scope
    from tests.fixtures.storage_seed import seed_messages, seed_session

    with open_persistence(profile_scope(home=home)) as db:
        seed_session(db, session_id, source, title=title)
        seed_messages(db, session_id, {"role": "user", "content": title})


def test_single_profile_listing_stays_scoped(client, profiles_on_disk):
    _seed(profiles_on_disk["default"], "default-chat", "Default chat")
    _seed(profiles_on_disk["tim"], "tim-chat", "Tim chat")

    payload = client.get("/api/sessions", params={"limit": 20, "order": "recent"}).json()
    ids = {row["id"] for row in payload["sessions"]}
    assert "default-chat" in ids
    assert "tim-chat" not in ids
    assert all(row["profile"] == "default" for row in payload["sessions"])


def test_profile_all_lists_sessions_from_every_profile(client, profiles_on_disk):
    _seed(profiles_on_disk["default"], "default-chat", "Default chat")
    _seed(profiles_on_disk["tim"], "tim-chat", "Tim chat")

    payload = client.get(
        "/api/sessions", params={"limit": 20, "order": "recent", "profile": "all"}
    ).json()
    by_id = {row["id"]: row for row in payload["sessions"]}
    assert set(by_id) >= {"default-chat", "tim-chat"}
    assert by_id["default-chat"]["profile"] == "default"
    assert by_id["tim-chat"]["profile"] == "tim"
    assert payload["total"] >= 2


def test_profile_all_clusters_shared_pr_titles(client, profiles_on_disk):
    _seed(profiles_on_disk["default"], "finish", "VPIM PR #591 Finish")
    _seed(profiles_on_disk["tim"], "review", "VPIM PR #591 Dev-Review")

    payload = client.get(
        "/api/sessions", params={"limit": 20, "order": "recent", "profile": "all"}
    ).json()
    clustered = [row for row in payload["sessions"] if row["id"] in {"finish", "review"}]
    assert len(clustered) == 2
    assert clustered[0]["cluster_key"] == clustered[1]["cluster_key"] == "pr:591"
    assert clustered[0]["cluster_title"] == "PR #591"
    assert all(row.get("run_state") in {"idle", "running", "paused"} for row in payload["sessions"])


def test_pause_and_resume_round_trip(client, profiles_on_disk):
    _seed(profiles_on_disk["tim"], "tim-live", "Tim live work")

    paused = client.post("/api/sessions/tim-live/pause", params={"profile": "tim"})
    assert paused.status_code == 200
    assert paused.json()["run_state"] == "paused"

    listed = client.get(
        "/api/sessions", params={"limit": 20, "order": "recent", "profile": "all"}
    ).json()
    row = next(item for item in listed["sessions"] if item["id"] == "tim-live")
    assert row["run_state"] == "paused"
    assert row["profile"] == "tim"

    resumed = client.post("/api/sessions/tim-live/resume", params={"profile": "tim"})
    assert resumed.status_code == 200
    listed = client.get(
        "/api/sessions", params={"limit": 20, "order": "recent", "profile": "tim"}
    ).json()
    row = next(item for item in listed["sessions"] if item["id"] == "tim-live")
    assert row["run_state"] == "idle"
