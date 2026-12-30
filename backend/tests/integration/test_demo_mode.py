"""Public demo: password-free view-only entry, question limits, and the login limit."""

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.api.ask import llm_provider
from app.api.limits import client_address
from app.api.security import create_token, decode_token, visitor_id
from app.config import get_settings
from app.llm.fake import FakeLLM
from app.main import app
from tests.fixtures.synthetic import OTHER_EMAIL, OWNER_EMAIL, PASSWORD, SyntheticIds


@pytest.fixture
def demo(monkeypatch: pytest.MonkeyPatch, synthetic: SyntheticIds) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "demo_mode", True)
    monkeypatch.setattr(settings, "demo_email", OWNER_EMAIL)


@pytest.fixture
def fake_llm() -> Iterator[None]:
    reply = {"intent": "unsupported", "missing_data": "profit"}
    app.dependency_overrides[llm_provider] = lambda: lambda: FakeLLM({"Intent": [reply]})
    yield
    app.dependency_overrides.pop(llm_provider, None)


def visitor(user_id: int) -> tuple[str, dict[str, str]]:
    name = uuid.uuid4().hex
    return name, {"Authorization": f"Bearer {create_token(user_id, name)}"}


def ask(client: TestClient, dataset_id: int, headers: dict[str, str]):
    return client.post(
        f"/api/datasets/{dataset_id}/ask", json={"question": "Profit?"}, headers=headers
    )


def test_demo_is_off_by_default(client: TestClient, synthetic: SyntheticIds) -> None:
    assert client.get("/api/auth/options").json() == {"demo": False}
    assert client.post("/api/auth/demo").status_code == 404
    # A demo token stops working when the demo is switched off.
    _, headers = visitor(synthetic.owner_user_id)
    assert client.get("/api/auth/me", headers=headers).status_code == 401


def test_a_visitor_can_look_around(client: TestClient, demo, synthetic: SyntheticIds) -> None:
    assert client.get("/api/auth/options").json() == {"demo": True}
    token = client.post("/api/auth/demo").json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/auth/me", headers=headers).json()["read_only"] is True
    assert client.get(f"/api/datasets/{synthetic.a}", headers=headers).status_code == 200
    data = decode_token(token)
    assert data is not None and "testclient" not in (data.visitor or "")  # a hash, not the address


def test_a_visitor_cannot_change_anything(
    client: TestClient, demo, synthetic: SyntheticIds
) -> None:
    _, headers = visitor(synthetic.owner_user_id)
    base = f"/api/datasets/{synthetic.a}"
    file = {"files": ("x.csv", b"a,b\n1,2\n", "text/csv")}
    responses = [
        client.post("/api/datasets", headers=headers, files=file, data={"name": "x"}),
        client.post("/api/datasets/preview", headers=headers, files=file),
        client.post(f"{base}/retry", headers=headers),
        client.post(f"{base}/forecast/train", headers=headers),
        client.delete(base, headers=headers),
    ]
    assert [r.status_code for r in responses] == [403] * 5
    assert client.get(base, headers=headers).status_code == 200


def test_every_changing_route_is_closed_to_visitors() -> None:
    """A new POST/PUT/PATCH/DELETE route must be added here or refuse demo visitors."""
    from app.api.deps import full_user

    read_or_public = {
        "/api/auth/login", "/api/auth/demo", "/api/datasets/{dataset_id}/ask",
        "/api/datasets/{dataset_id}/rca",
    }  # fmt: skip

    def uses_full_user(dependant) -> bool:
        return dependant.call is full_user or any(uses_full_user(d) for d in dependant.dependencies)

    def walk(routes):
        for route in routes:
            if hasattr(route, "dependant") and hasattr(route, "methods"):
                yield route
            else:
                inner = getattr(route, "original_router", None) or getattr(route, "routes", None)
                yield from walk(getattr(inner, "routes", inner) or [])

    changing = [r for r in walk(app.routes) if r.methods & {"POST", "PUT", "PATCH", "DELETE"}]
    assert len(changing) >= 9
    open_routes = {r.path for r in changing if not uses_full_user(r.dependant)}
    assert open_routes == read_or_public


def test_uploads_need_a_sign_in_before_the_body_is_read(client: TestClient) -> None:
    for path in ("/api/datasets", "/api/datasets/preview"):
        assert client.post(path, content=b"x" * 100).status_code == 401


def test_question_limit_per_visitor(
    client: TestClient, demo, fake_llm, synthetic: SyntheticIds, monkeypatch
) -> None:
    monkeypatch.setattr(get_settings(), "demo_questions_per_visitor", 2)
    monkeypatch.setattr(get_settings(), "demo_questions_per_day", 10_000)
    _, first = visitor(synthetic.owner_user_id)
    _, second = visitor(synthetic.owner_user_id)
    codes = [ask(client, synthetic.a, first).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    assert ask(client, synthetic.a, second).status_code == 200


def test_question_limit_for_the_whole_demo(
    client: TestClient, demo, fake_llm, synthetic: SyntheticIds, engines: dict[str, Engine],
    monkeypatch,
) -> None:  # fmt: skip
    with engines["app"].connect() as conn:
        used = conn.execute(
            text("SELECT count(*) FROM meta.audit_runs WHERE visitor IS NOT NULL")
        ).scalar_one()
    monkeypatch.setattr(get_settings(), "demo_questions_per_day", used + 1)
    assert ask(client, synthetic.a, visitor(synthetic.owner_user_id)[1]).status_code == 200
    assert ask(client, synthetic.a, visitor(synthetic.owner_user_id)[1]).status_code == 429


def test_the_owner_has_no_question_limit(
    client: TestClient, demo, fake_llm, synthetic: SyntheticIds, owner_headers, monkeypatch
) -> None:
    monkeypatch.setattr(get_settings(), "demo_questions_per_visitor", 0)
    monkeypatch.setattr(get_settings(), "demo_questions_per_day", 0)
    assert ask(client, synthetic.a, owner_headers).status_code == 200


def test_visitors_do_not_see_each_other(
    client: TestClient, demo, fake_llm, synthetic: SyntheticIds, owner_headers
) -> None:
    _, first = visitor(synthetic.owner_user_id)
    _, second = visitor(synthetic.owner_user_id)
    run_id = ask(client, synthetic.a, first).json()["run_id"]
    base = f"/api/datasets/{synthetic.a}"
    assert client.get(f"{base}/runs", headers=first).json()["total"] == 1
    assert client.get(f"{base}/conversations", headers=first).json()["total"] == 1
    assert client.get(f"{base}/runs", headers=second).json()["total"] == 0
    assert client.get(f"{base}/conversations", headers=second).json()["total"] == 0
    assert client.get(f"/api/runs/{run_id}", headers=first).status_code == 200
    assert client.get(f"/api/runs/{run_id}", headers=second).status_code == 404
    assert client.get(f"/api/runs/{run_id}", headers=owner_headers).status_code == 200


def test_login_stops_after_too_many_wrong_passwords(
    client: TestClient, synthetic: SyntheticIds, monkeypatch
) -> None:
    monkeypatch.setattr(get_settings(), "login_max_failures", 3)
    wrong = {"email": OTHER_EMAIL, "password": "nope"}
    assert [client.post("/api/auth/login", json=wrong).status_code for _ in range(4)] == [
        401, 401, 401, 429,
    ]  # fmt: skip
    right = {"email": OTHER_EMAIL, "password": PASSWORD}
    assert client.post("/api/auth/login", json=right).status_code == 429


@pytest.mark.parametrize(
    ("hops", "expected"), [(0, "10.0.0.9"), (1, "3.3.3.3"), (2, "2.2.2.2"), (4, "10.0.0.9")]
)
def test_forwarded_addresses_are_trusted_only_as_configured(
    monkeypatch, hops: int, expected: str
) -> None:
    from starlette.requests import Request

    monkeypatch.setattr(get_settings(), "trusted_proxy_hops", hops)
    request = Request({
        "type": "http", "client": ("10.0.0.9", 1),
        "headers": [(b"x-forwarded-for", b"1.1.1.1, 2.2.2.2, 3.3.3.3")],
    })  # fmt: skip
    assert client_address(request) == expected


def test_visitor_id_is_stable_and_hides_the_address() -> None:
    assert visitor_id("203.0.113.7") == visitor_id("203.0.113.7") != visitor_id("203.0.113.8")
    assert "203.0.113.7" not in visitor_id("203.0.113.7")
