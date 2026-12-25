
import pytest

from tests.helpers.structlog_defaults import default_structlog  # noqa: F401
from tests.python.cplugs.owner import task_manager_on_unless_stored  # noqa: F401


@pytest.fixture(autouse=True)
def no_held_tells_between_tests():
    from src.plugins.taskmanager import send_queue

    send_queue.reset()
    yield
    send_queue.reset()


@pytest.fixture(autouse=True)
def plain_sessions_record_no_swarm_row(monkeypatch):
    from src.core.swarm import delivery

    async def plain(request, session_id, source_ref):
        return None

    monkeypatch.setattr(delivery, "record_for_paste", plain)


@pytest.fixture(autouse=True)
def forget_held_rows():
    from src.plugins.taskmanager import changes_view

    changes_view._SENT.clear()


@pytest.fixture(autouse=True)
def no_personal_addon_skills(monkeypatch):
    from src.plugins.taskmanager import mcp

    monkeypatch.setattr(mcp, "stale_extensions", lambda *args, **kwargs: [])


@pytest.fixture(autouse=True)
def no_stored_session_rows(monkeypatch):
    from src.plugins.host import session_rows

    monkeypatch.setattr(session_rows, "read", lambda keys: {})


@pytest.fixture(autouse=True)
def no_nested_projects(monkeypatch):
    from src.plugins.host import capabilities

    monkeypatch.setattr(capabilities.Projects, "enclosing", lambda self: {})


@pytest.fixture
def owner_prefs(monkeypatch):
    from src.core.owner_identity import identity, names

    state: dict = {}
    monkeypatch.setattr(identity, "os_account_full_name", lambda uid=None: None)
    names.install(lambda: {"values": dict(state)})
    yield state
    names.uninstall()


@pytest.fixture(autouse=True)
def owner_names_are_generic_by_default(owner_prefs):
    pass


@pytest.fixture
def owner_joe(owner_prefs):
    owner_prefs.update({"owner_display_name": "Joe", "owner_aliases": ["ccsliinc"]})
