"""Auth and dataset routes: login, /me, ownership and cascade delete, with one error shape."""

import uuid

from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.api.security import hash_password
from tests.conftest import login
from tests.fixtures.synthetic import OWNER_EMAIL, PASSWORD, SyntheticIds


def _assert_error(response, status: int) -> None:
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message", "details"}
    assert body["error"]["code"] == status


def test_login_success_and_me(client: TestClient, synthetic: SyntheticIds) -> None:
    headers = login(client, OWNER_EMAIL, PASSWORD)
    me = client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json() == {
        "user_id": synthetic.owner_user_id,
        "email": OWNER_EMAIL,
        "read_only": False,
    }


def test_login_failure(client: TestClient, synthetic: SyntheticIds) -> None:
    wrong_password = client.post("/api/auth/login", json={"email": OWNER_EMAIL, "password": "nope"})
    _assert_error(wrong_password, 401)
    unknown_user = client.post(
        "/api/auth/login", json={"email": "nobody@example.test", "password": PASSWORD}
    )
    _assert_error(unknown_user, 401)
    assert wrong_password.json()["error"]["message"] == unknown_user.json()["error"]["message"]


def test_me_without_token_is_401(client: TestClient) -> None:
    _assert_error(client.get("/api/auth/me"), 401)
    _assert_error(client.get("/api/auth/me", headers={"Authorization": "Bearer junk"}), 401)


def test_list_datasets_shows_only_own(
    client: TestClient, synthetic: SyntheticIds, owner_headers, other_headers
) -> None:
    own = {d["dataset_id"] for d in client.get("/api/datasets", headers=owner_headers).json()}
    assert {synthetic.a, synthetic.b} <= own
    other = client.get("/api/datasets", headers=other_headers).json()
    assert synthetic.a not in {d["dataset_id"] for d in other}


def test_get_own_dataset(client: TestClient, synthetic: SyntheticIds, owner_headers) -> None:
    response = client.get(f"/api/datasets/{synthetic.a}", headers=owner_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["capabilities"]["refunds"] == "unknown"
    assert "owner_user_id" not in body


def test_other_users_dataset_is_404(
    client: TestClient, synthetic: SyntheticIds, other_headers
) -> None:
    _assert_error(client.get(f"/api/datasets/{synthetic.a}", headers=other_headers), 404)
    _assert_error(client.delete(f"/api/datasets/{synthetic.a}", headers=other_headers), 404)
    _assert_error(client.get("/api/datasets/999999999", headers=other_headers), 404)


def test_dataset_routes_require_auth(client: TestClient, synthetic: SyntheticIds) -> None:
    _assert_error(client.get("/api/datasets"), 401)
    _assert_error(client.get(f"/api/datasets/{synthetic.a}"), 401)


def test_delete_dataset_removes_core_rows(client: TestClient, engines: dict[str, Engine]) -> None:
    email = f"{uuid.uuid4().hex}@example.test"
    with engines["app"].begin() as conn:
        user_id = conn.execute(
            text(
                "INSERT INTO meta.users (email, password_hash) VALUES (:e, :h) " "RETURNING user_id"
            ),
            {"e": email, "h": hash_password("pw-delete")},
        ).scalar_one()
        ds = conn.execute(
            text(
                "INSERT INTO meta.datasets (owner_user_id, name, status) "
                "VALUES (:u, 'to-delete', 'ready') RETURNING dataset_id"
            ),
            {"u": user_id},
        ).scalar_one()
        conn.execute(text(f"SET LOCAL app.dataset_id = {ds}"))
        conn.execute(
            text("INSERT INTO core.customers (dataset_id, customer_id) VALUES (:d, 'x')"), {"d": ds}
        )
        conn.execute(
            text(
                "INSERT INTO core.orders (dataset_id, order_id, customer_id, status, ordered_at) "
                "VALUES (:d, 'o', 'x', 'delivered', now())"
            ),
            {"d": ds},
        )
        conn.execute(
            text("INSERT INTO core.products (dataset_id, product_id) VALUES (:d, 'p')"), {"d": ds}
        )
        conn.execute(
            text(
                "INSERT INTO core.order_items (dataset_id, order_id, line_number, product_id, "
                "quantity, unit_price, shipping_amount) VALUES (:d, 'o', 1, 'p', 1, 1, 0)"
            ),
            {"d": ds},
        )

    headers = login(client, email, "pw-delete")
    assert client.delete(f"/api/datasets/{ds}", headers=headers).status_code == 204
    _assert_error(client.get(f"/api/datasets/{ds}", headers=headers), 404)

    with engines["app"].begin() as conn:
        conn.execute(text(f"SET LOCAL app.dataset_id = {ds}"))
        for table in ("customers", "orders", "order_items", "products"):
            count = conn.execute(text(f"SELECT count(*) FROM core.{table}")).scalar_one()
            assert count == 0, table
