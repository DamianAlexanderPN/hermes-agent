"""Auto-title writes through a Persistence handle even when the agent omitted ``persistence``."""

from types import SimpleNamespace
from unittest.mock import patch

from persistence.conversation.sessions import TitleSource
from tests.fixtures.storage_seed import seed_session
from tests.gateway.fixtures.storage_handles import close_storage_handles, storage_handle


def _agent(store, *, persistence):
    return SimpleNamespace(
        platform="tui",
        session_id="tui-1",
        model="test/model",
        provider="openrouter",
        base_url="https://openrouter.ai/api/v1",
        api_key="sk-x",
        api_mode="chat_completions",
        _session_db=store,
        persistence=persistence,
        _session_db_created=True,
    )


def _title(agent, message="Bitte den Login-Button auf Mobile reparieren"):
    from agent.turn_context import _maybe_title_session_at_turn_start

    with patch("agent.title_generator._auto_title_enabled", return_value=True), \
            patch("agent.title_generator._model_title_upgrade_enabled", return_value=False):
        _maybe_title_session_at_turn_start(agent, [{"role": "user", "content": message}])


def test_first_tui_message_titles_a_persistence_store_without_a_separate_writer(tmp_path):
    store = storage_handle(tmp_path)
    seed_session(store, "tui-1", "tui")

    _title(_agent(store, persistence=None))

    assert store.sessions.get_title("tui-1") == "Bitte den Login-Button auf Mobile reparieren"
    assert store.sessions.get_title_source("tui-1") is TitleSource.DERIVED


def test_existing_user_title_is_never_overwritten(tmp_path):
    store = storage_handle(tmp_path)
    seed_session(store, "tui-1", "tui", title="Kanban: Login reparieren")

    _title(_agent(store, persistence=store))

    assert store.sessions.get_title("tui-1") == "Kanban: Login reparieren"
    assert store.sessions.get_title_source("tui-1") is TitleSource.USER


def test_title_write_failure_leaves_the_session_untitled(tmp_path):
    store = storage_handle(tmp_path)
    seed_session(store, "tui-1", "tui")

    with patch("agent.title_generator.apply_instant_title", side_effect=RuntimeError("store down")):
        _title(_agent(store, persistence=store))

    assert store.sessions.get_title("tui-1") is None
