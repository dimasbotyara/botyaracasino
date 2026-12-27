import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import app  # noqa: E402
from models import (  # noqa: E402
    create_user,
    get_admin_level,
    get_user_by_username,
    set_admin_status,
    set_user_balance,
)


def _unique_username():
    return "t" + uuid.uuid4().hex[:12]


def _make_logged_in_client(balance=10000):
    username = _unique_username()
    client = app.test_client()
    response = client.post(
        "/register",
        data={"username": username, "password": "pw12345"},
        follow_redirects=False,
    )
    assert response.status_code == 302

    user = get_user_by_username(username)
    assert user is not None
    set_user_balance(user["id"], balance)
    return client, username, user["id"]


def test_admin_level_does_not_grant_rights_for_localhost_ip():
    username = _unique_username()
    ok, _ = create_user(username, "pw12345")
    assert ok

    try:
        assert get_admin_level(username, "127.0.0.1") == "user"
        assert get_admin_level(username, "::1") == "user"
        assert get_admin_level("dimasbotyara", "127.0.0.1") == "owner"
        assert get_admin_level("dimasbotyara", "203.0.113.10") == "super_admin"

        set_admin_status(username, True)
        assert get_admin_level(username, "203.0.113.10") == "admin"
    finally:
        set_admin_status(username, False)


def test_normal_localhost_user_cannot_access_admin():
    client, _, _ = _make_logged_in_client()

    assert client.get("/admin/", follow_redirects=False).status_code == 302
    assert client.get("/admin/api/users", follow_redirects=False).status_code == 302


def test_blackjack_hit_and_stand_without_deal_do_not_500():
    client, _, _ = _make_logged_in_client()

    for path in ("/api/game/blackjack/hit", "/api/game/blackjack/stand"):
        response = client.post(path, json={})
        data = response.get_json(silent=True) or {}
        assert response.status_code == 200
        assert data.get("success") is False


def test_invalid_json_and_field_types_do_not_500():
    client, _, _ = _make_logged_in_client()

    response = client.post(
        "/api/game/slots", data="not json", content_type="application/json"
    )
    assert response.status_code == 200
    assert (response.get_json(silent=True) or {}).get("success") is False

    response = client.post("/api/deposit", data="{bad", content_type="application/json")
    assert response.status_code == 200

    response = client.post("/api/deposit", json={"amount": "abc"})
    assert response.status_code == 200
    assert (response.get_json(silent=True) or {}).get("success") is False

    cases = [
        ("/api/game/slots", {"bet": "abc"}),
        ("/api/game/dice", {"bet": 10, "guess": "exact", "target": "abc"}),
        ("/api/game/roulette", {"bet": 10, "bet_type": "number", "number": "abc"}),
        ("/api/game/mines/start", {"bet": 10, "mines": "abc"}),
        ("/api/game/races", {"bet": 10, "horse": "abc"}),
        ("/api/game/limbo", {"bet": 10, "target": "abc"}),
        ("/api/game/penalty", {"bet": 10, "kick": "abc"}),
        ("/api/game/keno", {"bet": 10, "numbers": ["a", 2, None, True]}),
        ("/api/chat/send", {"message": 123}),
    ]
    for path, payload in cases:
        response = client.post(path, json=payload)
        assert response.status_code == 200, (path, response.status_code)


def test_crash_ignores_client_supplied_multiplier():
    client, _, _ = _make_logged_in_client(balance=10000)

    with client.session_transaction() as sess:
        sess["crash_active"] = True
        sess["crash_bet"] = 100
        sess["crash_point"] = 10.0
        # A future timestamp makes the elapsed time deterministically zero,
        # so the server-derived multiplier is exactly 1.00 in this test.
        sess["crash_started_at"] = time.time() + 60

    response = client.post(
        "/api/game/crash/cashout",
        json={"bet": 100, "multiplier": 9.99, "crash_point": 10.0},
    )
    data = response.get_json(silent=True) or {}
    assert response.status_code == 200
    assert data.get("success") is True
    assert data.get("multiplier", 99) <= 1.01
    assert data.get("balance") == 10000


def test_crash_after_deadline_settles_loss():
    client, _, _ = _make_logged_in_client(balance=10000)

    with client.session_transaction() as sess:
        sess["crash_active"] = True
        sess["crash_bet"] = 100
        sess["crash_point"] = 2.0
        sess["crash_started_at"] = time.time() - 20

    response = client.post("/api/game/crash/cashout", json={"multiplier": 1.5})
    data = response.get_json(silent=True) or {}
    assert response.status_code == 200
    assert data.get("success") is False
    assert data.get("crashed") is True
    assert data.get("balance") == 9900


def test_new_crash_round_settles_abandoned_expired_round():
    client, _, _ = _make_logged_in_client(balance=10000)

    with client.session_transaction() as sess:
        sess["crash_active"] = True
        sess["crash_bet"] = 100
        sess["crash_point"] = 2.0
        sess["crash_started_at"] = time.time() - 20

    response = client.post("/api/game/crash/start", json={"bet": 100})
    data = response.get_json(silent=True) or {}
    assert response.status_code == 200
    assert data.get("success") is True

    balance = (client.get("/api/balance").get_json(silent=True) or {}).get("balance")
    assert balance == 9900

    with client.session_transaction() as sess:
        sess["crash_active"] = False


def test_admin_invalid_json_and_types_do_not_500():
    client, username, _ = _make_logged_in_client()
    set_admin_status(username, True)
    try:
        response = client.post(
            "/admin/api/set_balance", data="oops", content_type="application/json"
        )
        assert response.status_code == 200

        response = client.post("/admin/api/broadcast", json={"message": 123})
        assert response.status_code == 200
        assert (response.get_json(silent=True) or {}).get("success") is False
    finally:
        set_admin_status(username, False)
