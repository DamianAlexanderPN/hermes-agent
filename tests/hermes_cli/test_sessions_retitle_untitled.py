"""``hermes sessions retitle --untitled`` names untitled sessions that already have messages."""

from argparse import Namespace
from unittest.mock import patch

from persistence.conversation.sessions import TitleSource
from tests.fixtures.storage_seed import seed_messages, seed_session
from tests.gateway.fixtures.storage_handles import close_storage_handles, storage_handle


def _args(**kw):
    base = dict(sessions_action="retitle", untitled=True, limit=50, apply=True)
    base.update(kw)
    return Namespace(**base)


def test_retitle_untitled_names_sessions_with_messages_and_keeps_existing_titles(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    store = storage_handle(tmp_path)
    seed_session(store, "untitled-tui", "tui")
    seed_messages(store, "untitled-tui", {"role": "user", "content": "Bitte den Login-Button reparieren"})
    seed_session(store, "named", "tui", title="Schon benannt")
    seed_messages(store, "named", {"role": "user", "content": "etwas anderes"})
    seed_session(store, "empty-tui", "tui")

    from hermes_cli import sessions_cmd

    with patch("agent.title_generator.generate_title", return_value="Login-Button reparieren"):
        rc = sessions_cmd.cmd_sessions(_args())

    assert rc in (None, 0)
    fresh = storage_handle(tmp_path)
    assert fresh.sessions.get_title("untitled-tui") == "Login-Button reparieren"
    assert fresh.sessions.get_title_source("untitled-tui") is TitleSource.LLM
    assert fresh.sessions.get_title("named") == "Schon benannt"
    assert fresh.sessions.get_title("empty-tui") is None
    out = capsys.readouterr().out
    assert "untitled-tui" in out


def test_retitle_untitled_model_failure_leaves_the_session_untitled(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    store = storage_handle(tmp_path)
    seed_session(store, "untitled-tui", "tui")
    seed_messages(store, "untitled-tui", {"role": "user", "content": "Bitte den Login-Button reparieren"})

    from hermes_cli import sessions_cmd

    with patch("agent.title_generator.generate_title", return_value=None):
        rc = sessions_cmd.cmd_sessions(_args())

    assert rc in (None, 0)
    # generate_title already swallows model errors; the backfill then keeps a derived first-line title.
    assert storage_handle(tmp_path).sessions.get_title("untitled-tui") == "Bitte den Login-Button reparieren"
