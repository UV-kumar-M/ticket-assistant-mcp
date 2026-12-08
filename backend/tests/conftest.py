"""Shared pytest fixtures for assistant tests and the scenario log hook."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

os.environ.setdefault(
    "SECRET_KEY", "test-only-secret-key-at-least-32-bytes-long"
)

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.auth import hash_password
from app.database import Base, get_db
from app.main import app
from app.models import User

ASSISTANT_PASSWORD = "assistant-pass-2026"
_SCENARIO_REPORTS: dict[str, str] = {}
_SCENARIO_OBSERVED: dict[str, str] = {}


class FakeCompletions:
    """Scripted ``chat.completions`` replacement that never uses the network."""

    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if not self.responses:
            raise AssertionError("No scripted fake provider response remaining")
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        if callable(item):
            return item(kwargs)
        return item


class FakeProvider:
    """Minimal AsyncOpenAI-shaped provider exposing only chat completions."""

    def __init__(self, responses: list[Any]) -> None:
        self.completions = FakeCompletions(responses)
        self.chat = SimpleNamespace(completions=self.completions)

    @property
    def calls(self) -> list[dict[str, Any]]:
        return self.completions.calls


def make_tool_call(
    name: str,
    arguments: dict[str, Any] | str,
    *,
    call_id: str = "call_1",
) -> SimpleNamespace:
    """Build an OpenAI-shaped tool call for a scripted provider response."""
    raw = arguments if isinstance(arguments, str) else json.dumps(arguments)
    return SimpleNamespace(
        id=call_id,
        type="function",
        function=SimpleNamespace(name=name, arguments=raw),
    )


def make_response(
    content: str | None = None,
    *,
    tool_calls: list[Any] | None = None,
) -> SimpleNamespace:
    """Build an OpenAI-shaped chat completion response."""
    message = SimpleNamespace(content=content, tool_calls=tool_calls)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)])


@pytest.fixture()
def install_fake_provider(monkeypatch: pytest.MonkeyPatch):
    """Return a factory that installs a scripted provider at the agent seam."""

    def _install(responses: list[Any]) -> FakeProvider:
        provider = FakeProvider(responses)
        monkeypatch.setattr(
            "app.ai.assistant.agent.get_ai_client", lambda: provider
        )
        return provider

    return _install


@pytest.fixture()
def assistant_support() -> SimpleNamespace:
    """Expose scripted provider response builders to tests."""
    return SimpleNamespace(
        make_response=make_response,
        make_tool_call=make_tool_call,
        password=ASSISTANT_PASSWORD,
    )


@pytest.fixture()
def assistant_engine(tmp_path: Path) -> Iterator[Engine]:
    """Create an isolated file-backed SQLite engine with foreign keys enabled."""
    database_path = tmp_path / "assistant_tests.db"
    engine = create_engine(
        f"sqlite+pysqlite:///{database_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture()
def assistant_session_factory(
    assistant_engine: Engine,
) -> sessionmaker[Session]:
    return sessionmaker(bind=assistant_engine, autocommit=False, autoflush=False)


@pytest.fixture()
def assistant_client(
    assistant_session_factory: sessionmaker[Session],
) -> Iterator[TestClient]:
    """Return a TestClient bound to the isolated assistant database."""

    def override_get_db():
        db = assistant_session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.fixture()
def assistant_actor_factory(
    assistant_client: TestClient,
    assistant_session_factory: sessionmaker[Session],
):
    """Create employee (via API) or agent (bootstrapped) actors."""

    def _create(
        *,
        email: str,
        name: str = "Assistant Test User",
        role: str = "employee",
    ) -> dict[str, Any]:
        if role == "agent":
            with assistant_session_factory() as db:
                user = User(
                    name=name,
                    email=email,
                    password_hash=hash_password(ASSISTANT_PASSWORD),
                    role="agent",
                )
                db.add(user)
                db.commit()
                db.refresh(user)
                user_id = user.id
        else:
            response = assistant_client.post(
                "/auth/register",
                json={
                    "name": name,
                    "email": email,
                    "password": ASSISTANT_PASSWORD,
                },
            )
            assert response.status_code == 201, response.text
            user_id = response.json()["id"]

        token_response = assistant_client.post(
            "/auth/token",
            data={"username": email, "password": ASSISTANT_PASSWORD},
        )
        assert token_response.status_code == 200, token_response.text
        token = token_response.json()["access_token"]
        return {
            "id": user_id,
            "email": email,
            "name": name,
            "token": token,
            "headers": {"Authorization": f"Bearer {token}"},
        }

    return _create


@pytest.fixture()
def assistant_create_ticket(assistant_client: TestClient):
    """Create a ticket for an actor, optionally patching status as an agent."""

    def _create(
        actor: dict[str, Any],
        *,
        title: str = "Laptop won't boot",
        description: str = "The laptop powers on but the screen stays black.",
        priority: str = "medium",
        category: str = "general",
        status: str = "open",
        agent: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        response = assistant_client.post(
            "/tickets",
            headers=actor["headers"],
            json={
                "title": title,
                "description": description,
                "priority": priority,
                "category": category,
            },
        )
        assert response.status_code == 201, response.text
        ticket = response.json()
        if status != ticket["status"]:
            assert agent is not None, "an agent is required to change status"
            patched = assistant_client.patch(
                f"/tickets/{ticket['id']}",
                headers=agent["headers"],
                json={"status": status},
            )
            assert patched.status_code == 200, patched.text
            ticket = patched.json()
        return ticket

    return _create


@pytest.fixture()
def scenario_recorder(request: pytest.FixtureRequest):
    """Record the observed behavior for the scenario log."""

    def _record(observed: str) -> None:
        request.node._scenario_observed = observed

    return _record


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo):
    report = yield
    if item.get_closest_marker("scenario") and report.when == "call":
        _SCENARIO_REPORTS[item.nodeid] = report.outcome
        _SCENARIO_OBSERVED[item.nodeid] = getattr(
            item, "_scenario_observed", ""
        )
    return report


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Write the deterministic scenario log after the suite finishes."""
    scenario_items = [
        item for item in session.items if item.get_closest_marker("scenario")
    ]
    if not scenario_items:
        return

    lines = [
        "# Assistant Scenario Log",
        "",
        "Generated by `backend/tests/conftest.py` from the eight marked",
        "`@pytest.mark.scenario` tests. Do not edit by hand; regenerate with:",
        "",
        "```powershell",
        "cd backend",
        "uv run python -m pytest tests/test_assistant_scenarios.py -v -m scenario",
        "```",
        "",
        "| # | Scenario | Key input | Observed behavior | Result |",
        "| --- | --- | --- | --- | --- |",
    ]
    for index, item in enumerate(scenario_items, start=1):
        marker = item.get_closest_marker("scenario")
        args = marker.args if marker is not None else ()
        name = args[0] if len(args) > 0 else item.name
        key_input = args[1] if len(args) > 1 else ""
        observed = _SCENARIO_OBSERVED.get(item.nodeid) or "No observation recorded."
        outcome = _SCENARIO_REPORTS.get(item.nodeid, "not run")
        result = "PASS" if outcome == "passed" else outcome.upper()
        lines.append(
            f"| {index} | {name} | {key_input} | {observed} | {result} |"
        )

    destination = (
        Path(__file__).resolve().parents[2]
        / "specs"
        / "003-mcp-ticket-assistant"
        / "scenario-log.md"
    )
    destination.write_text("\n".join(lines) + "\n", encoding="utf-8")
