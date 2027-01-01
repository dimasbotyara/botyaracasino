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


# ══════════════════════════════════════════════════════════════════
#  Регрессии после аудита (2027-01)
# ══════════════════════════════════════════════════════════════════

from datetime import datetime, timedelta  # noqa: E402

from models import (  # noqa: E402
    add_effect,
    clear_effects,
    get_chat_messages,
    get_db,
    get_setting,
    send_chat_message,
    set_setting,
    set_user_online,
)


def _login(client, username, password="pw12345"):
    return client.post(
        "/login", data={"username": username, "password": password}, follow_redirects=False
    )


def _balance(client):
    return (client.get("/api/balance").get_json(silent=True) or {}).get("balance")


# ─── Валидация параметров игр (раньше — 500 на ровном месте) ───

def test_coinflip_unknown_choice_does_not_500():
    client, _, _ = _make_logged_in_client(balance=5000)

    for bad in ("x", None, ["heads"], 123):
        response = client.post("/api/game/coinflip", json={"bet": 10, "choice": bad})
        assert response.status_code == 200, bad
        assert (response.get_json(silent=True) or {}).get("success") is False, bad

    assert _balance(client) == 5000


def test_tower_start_survives_unhashable_difficulty():
    client, _, _ = _make_logged_in_client(balance=5000)

    for bad in ([1, 2], {"a": 1}, "insane", None, 5):
        with client.session_transaction() as sess:
            sess["tower_active"] = False  # каждый раз — новый раунд
        response = client.post("/api/game/tower/start", json={"bet": 10, "difficulty": bad})
        assert response.status_code == 200, bad
        data = response.get_json(silent=True) or {}
        assert data.get("success") is True, bad
        assert data.get("difficulty") == "medium", bad
        assert data.get("doors") == 3, bad


def test_dice_and_roulette_reject_impossible_bets():
    client, _, _ = _make_logged_in_client(balance=5000)

    cases = [
        ("/api/game/dice", {"bet": 10, "guess": "exact", "target": 999}),
        ("/api/game/dice", {"bet": 10, "guess": "exact", "target": 1}),
        ("/api/game/dice", {"bet": 10, "guess": "banana"}),
        ("/api/game/roulette", {"bet": 10, "bet_type": "number", "number": 999}),
        ("/api/game/roulette", {"bet": 10, "bet_type": "number", "number": -3}),
        ("/api/game/roulette", {"bet": 10, "bet_type": "strange"}),
    ]
    for path, payload in cases:
        response = client.post(path, json=payload)
        assert response.status_code == 200, (path, payload)
        assert (response.get_json(silent=True) or {}).get("success") is False, (path, payload)

    assert _balance(client) == 5000


# ─── Испорченные настройки сервера не должны ронять игры ───

def test_corrupted_numeric_settings_do_not_break_games():
    client, _, _ = _make_logged_in_client(balance=5000)
    snapshot = {k: get_setting(k) for k in ("min_bet", "max_bet", "disabled_games")}
    try:
        set_setting("min_bet", "abc")
        set_setting("max_bet", {"evil": 1})
        set_setting("disabled_games", 5)

        response = client.post("/api/game/slots", json={"bet": 10})
        assert response.status_code == 200
        assert (response.get_json(silent=True) or {}).get("success") is True

        set_setting("disabled_games", "Слоты")
        response = client.post("/api/game/slots", json={"bet": 10})
        assert response.status_code == 200
        assert (response.get_json(silent=True) or {}).get("success") is False
    finally:
        for key, value in snapshot.items():
            set_setting(key, value)


def test_admin_update_settings_stores_safe_types():
    import models as models_module

    client, username, _ = _make_logged_in_client()
    keys = ("min_bet", "max_bet", "deposit_limit", "disabled_games")
    snapshot = {k: get_setting(k) for k in keys}
    original_owner = models_module.OWNER_USERNAME
    models_module.OWNER_USERNAME = username  # owner needed for /admin/settings api
    try:
        response = client.post(
            "/admin/api/update_settings",
            json={
                "min_bet": "abc",
                "max_bet": "oops",
                "deposit_limit": [1, 2],
                "disabled_games": {"not": "a list"},
                "secret_backdoor": "should be ignored",
            },
        )
        assert response.status_code == 200
        assert (response.get_json(silent=True) or {}).get("success") is True

        assert get_setting("min_bet") == 1
        assert get_setting("max_bet") == 0
        assert get_setting("deposit_limit") == 1000000
        assert get_setting("disabled_games") == []
        assert get_setting("secret_backdoor") is None

        # игры после этого живы
        assert (client.post("/api/game/slots", json={"bet": 10}).get_json(silent=True) or {}).get("success")
    finally:
        models_module.OWNER_USERNAME = original_owner
        for key, value in snapshot.items():
            set_setting(key, value)


# ─── Экономика: нельзя играть на деньги, которые ещё не списаны ───

def test_pending_rounds_reserve_their_stakes():
    client, _, _ = _make_logged_in_client(balance=10000)

    assert (client.post("/api/game/mines/start", json={"bet": 9000, "mines": 1}).get_json() or {}).get("success")

    for path, payload in (
        ("/api/game/hilo/start", {"bet": 9000}),
        ("/api/game/tower/start", {"bet": 9000}),
        ("/api/game/crash/start", {"bet": 9000}),
        ("/api/game/blackjack/deal", {"bet": 9000}),
        ("/api/game/slots", {"bet": 9000}),
    ):
        response = client.post(path, json=payload)
        data = response.get_json(silent=True) or {}
        assert response.status_code == 200, path
        assert data.get("success") is False, (path, data)

    assert _balance(client) == 10000

    # маленький бет тоже не проходит, пока 9000 в воздухе
    assert (client.post("/api/game/slots", json={"bet": 1500}).get_json() or {}).get("success") is False

    # после завершения раунда ставки снова доступны
    with client.session_transaction() as sess:
        sess["mines_active"] = False
    assert (client.post("/api/game/slots", json={"bet": 9000}).get_json() or {}).get("success") is True


# ─── Краш: клиент не знает точку краша заранее ───

def test_crash_start_does_not_reveal_crash_point():
    client, _, _ = _make_logged_in_client(balance=10000)

    start = client.post("/api/game/crash/start", json={"bet": 100})
    data = start.get_json(silent=True) or {}
    assert start.status_code == 200
    assert data.get("success") is True
    assert set(data) == {"success", "started_at"}, data

    # состояние раунда тоже не должно подсказывать клиенту точку краша:
    # фиксируем её сами, чтобы проверка не зависела от генератора случайного числа
    with client.session_transaction() as sess:
        sess["crash_point"] = 1.1
        sess["crash_started_at"] = time.time()

    state_data = client.get("/api/game/crash/state").get_json(silent=True) or {}
    assert state_data.get("success") is True
    assert state_data.get("crashed") is False
    assert "crash_point" not in state_data
    assert 1.0 <= state_data.get("multiplier", 0) <= 1.1


def test_crash_state_reveals_point_only_after_crash():
    client, _, _ = _make_logged_in_client(balance=10000)

    with client.session_transaction() as sess:
        sess["crash_active"] = True
        sess["crash_bet"] = 100
        sess["crash_point"] = 4.0
        sess["crash_started_at"] = time.time() - 60

    state_data = client.get("/api/game/crash/state").get_json(silent=True) or {}
    assert state_data.get("crashed") is True
    assert state_data.get("crash_point") == 4.0
    assert state_data.get("multiplier") == 4.0


def test_crash_state_without_active_round():
    client, _, _ = _make_logged_in_client(balance=10000)
    response = client.get("/api/game/crash/state")
    assert response.status_code == 200
    assert (response.get_json(silent=True) or {}).get("success") is False


# ─── Хай-Лоу больше не печатает деньги ───

def test_hilo_extreme_card_is_no_longer_a_guaranteed_win():
    client, _, _ = _make_logged_in_client(balance=10000)

    # На двойке «ниже» раньше выигрывала всегда (x2). Теперь такой ставки нет.
    with client.session_transaction() as sess:
        sess["hilo_active"] = True
        sess["hilo_card"] = {"rank": "2", "suit": "♠"}
        sess["hilo_bet"] = 1000
        sess["hilo_streak"] = 0
        sess["hilo_mult"] = 1.0

    response = client.post("/api/game/hilo/guess", json={"guess": "low"})
    assert response.status_code == 200
    assert (response.get_json(silent=True) or {}).get("success") is False
    assert _balance(client) == 10000

    # «Выше» на двойке почти наверняка попадает, но платит не x2, а ~x0.99.
    data = client.post("/api/game/hilo/guess", json={"guess": "high"}).get_json(silent=True) or {}
    assert data.get("success") is True
    if data.get("correct"):
        assert data.get("step_multiplier", 99) <= 1.0


def test_hilo_cashout_pays_the_stacked_multiplier():
    client, _, _ = _make_logged_in_client(balance=10000)

    # Детерминированное состояние: раунд 1000₽ с уже накопленным множителем x1.5
    with client.session_transaction() as sess:
        sess["hilo_active"] = True
        sess["hilo_card"] = {"rank": "8", "suit": "\u2660"}
        sess["hilo_bet"] = 1000
        sess["hilo_streak"] = 2
        sess["hilo_mult"] = 1.5

    data = client.post("/api/game/hilo/cashout", json={}).get_json(silent=True) or {}
    assert data.get("success") is True, data
    assert data.get("multiplier") == 1.5
    assert data.get("payout") == 1500
    assert data.get("balance") == 10500  # 10000 - 1000 (ставка) + 1500 (выплата)
    assert _balance(client) == 10500


def test_hilo_cashout_without_streak_is_refused():
    client, _, _ = _make_logged_in_client(balance=10000)

    assert (client.post("/api/game/hilo/start", json={"bet": 1000}).get_json() or {}).get("success")
    data = client.post("/api/game/hilo/cashout", json={}).get_json(silent=True) or {}
    assert data.get("success") is False
    assert _balance(client) == 10000


def test_hilo_win_matches_the_advertised_multiplier():
    client, _, _ = _make_logged_in_client(balance=10000)

    start = client.post("/api/game/hilo/start", json={"bet": 1000}).get_json(silent=True) or {}
    assert start.get("success") is True
    options = start.get("options") or {}

    won = None
    for guess in ("high", "low", "same", "high", "low", "same"):
        if not options.get(guess):
            continue
        data = client.post("/api/game/hilo/guess", json={"guess": guess}).get_json(silent=True) or {}
        if data.get("correct"):
            # множитель из ответа обязан совпасть с тем, что обещал /start
            assert data.get("step_multiplier") == options[guess], data
            assert data.get("multiplier") == round(options[guess], 2)
            assert data.get("current_payout") == round(1000 * data["multiplier"], 2)
            assert data.get("balance") is None  # ставка списывается только на кэшауте
            won = data
            break
        if data.get("push"):
            assert data.get("balance") == 10000, data
            return
        assert data.get("balance") < 10000, data  # проигрыш — ставка сгорела
        return

    assert won is not None, "не удалось поймать выигрышный шаг"
    cashout = client.post("/api/game/hilo/cashout", json={}).get_json(silent=True) or {}
    assert cashout.get("success") is True
    assert abs(cashout.get("balance", 0) - (9000 + cashout.get("payout", 0))) < 0.01


def test_hilo_invalid_guess_does_not_burn_the_bet():
    client, _, _ = _make_logged_in_client(balance=10000)

    assert (client.post("/api/game/hilo/start", json={"bet": 1000}).get_json() or {}).get("success")
    data = client.post("/api/game/hilo/guess", json={"guess": "banana"}).get_json(silent=True) or {}
    assert data.get("success") is False
    assert "balance" not in data
    assert _balance(client) == 10000


def test_session_round_cannot_be_restarted_and_lose_the_stake():
    client, _, _ = _make_logged_in_client(balance=10000)

    assert (client.post("/api/game/mines/start", json={"bet": 1000, "mines": 3}).get_json() or {}).get("success")
    first_field = None
    with client.session_transaction() as sess:
        first_field = list(sess["mines_field"])

    data = client.post("/api/game/mines/start", json={"bet": 2000, "mines": 24}).get_json(silent=True) or {}
    assert data.get("success") is False
    with client.session_transaction() as sess:
        assert list(sess["mines_field"]) == first_field
        assert sess["mines_bet"] == 1000
    assert _balance(client) == 10000

    assert (client.post("/api/game/hilo/start", json={"bet": 1000}).get_json() or {}).get("success")
    assert (client.post("/api/game/hilo/start", json={"bet": 1000}).get_json() or {}).get("success") is False

    assert (client.post("/api/game/tower/start", json={"bet": 1000}).get_json() or {}).get("success")
    assert (client.post("/api/game/tower/start", json={"bet": 1000}).get_json() or {}).get("success") is False

    first_hand = client.post("/api/game/blackjack/deal", json={"bet": 1000}).get_json(silent=True) or {}
    assert first_hand.get("player"), first_hand  # ответ блэкджека без флага success
    if first_hand.get("done"):
        # рука закрылась сразу (21/блэкджек) — моделируем недобранную руку
        with client.session_transaction() as sess:
            sess["bj_bet"] = 1000
            sess["bj_done"] = False
    second_hand = client.post("/api/game/blackjack/deal", json={"bet": 1000}).get_json(silent=True) or {}
    assert second_hand.get("success") is False, second_hand


# ─── Эффект «Заморозка» теперь действительно работает ───

def test_freeze_effect_blocks_bets_until_it_expires():
    client, _, uid = _make_logged_in_client(balance=5000)
    try:
        add_effect(uid, "freeze", charges=30, admin="test")
        data = client.post("/api/game/slots", json={"bet": 10}).get_json(silent=True) or {}
        assert data.get("success") is False
        assert "заморож" in (data.get("message") or "").lower()

        # просроченная заморозка снимается сама
        conn = get_db()
        try:
            conn.execute(
                "UPDATE user_effects SET created_at='2020-01-01 00:00:00' WHERE user_id=?",
                (uid,),
            )
            conn.commit()
        finally:
            conn.close()
        assert (client.post("/api/game/slots", json={"bet": 10}).get_json() or {}).get("success") is True
    finally:
        clear_effects(uid, "freeze")


# ─── Чат: порядок вставки и отсутствие дублей при одинаковом created_at ───

def test_chat_returns_messages_in_insertion_order():
    client, username, uid = _make_logged_in_client(balance=1000)
    send_chat_message(uid, username, "первое")
    send_chat_message(uid, username, "второе")
    send_chat_message(uid, username, "третье")

    conn = get_db()
    try:
        first_id = conn.execute(
            "SELECT id FROM chat_messages WHERE user_id=? ORDER BY id LIMIT 1", (uid,)
        ).fetchone()["id"]
        # created_at у CURRENT_TIMESTAMP точностью в секунду, поэтому сортировка
        # по нему путала клиента: инвертируем порядок намеренно
        conn.execute(
            "UPDATE chat_messages SET created_at='2099-01-01 00:00:00' WHERE id=?", (first_id,)
        )
        conn.commit()
    finally:
        conn.close()

    messages = get_chat_messages(limit=50, after_id=0)
    assert [m["id"] for m in messages] == sorted(m["id"] for m in messages)
    mine = [m for m in messages if m["user_id"] == uid]
    assert [m["message"] for m in mine] == ["первое", "второе", "третье"]

    payload = client.get("/api/chat/messages?after=0").get_json(silent=True) or []
    assert [m["id"] for m in payload] == sorted(m["id"] for m in payload)


# ─── Вход не блокируется навсегда «висячим» флагом is_online ───

def test_login_is_not_blocked_by_stale_online_flag():
    username = _unique_username()
    assert create_user(username, "pw12345")[0]
    uid = get_user_by_username(username)["id"]

    assert _login(app.test_client(), username).status_code == 302

    blocked = _login(app.test_client(), username)
    assert blocked.status_code == 200
    assert "Аккаунт уже используется" in blocked.get_data(as_text=True)

    # сессия «протухла» (закрытая вкладка / убитый процесс) — вход снова открыт
    conn = get_db()
    try:
        conn.execute(
            "UPDATE users SET last_active=? WHERE id=?",
            ((datetime.now() - timedelta(minutes=30)).isoformat(), uid),
        )
        conn.commit()
    finally:
        conn.close()

    assert _login(app.test_client(), username).status_code == 302
    set_user_online(uid, False)


# ─── Шаблоны ───

def test_admin_dashboard_keeps_usernames_out_of_inline_handlers():
    client, admin_name, _ = _make_logged_in_client()
    set_admin_status(admin_name, True)

    victim = ("q" + uuid.uuid4().hex[:3]) + "';alert(1);//"
    create_user(victim, "pw12345")
    victim_id = get_user_by_username(victim)["id"]
    set_user_online(victim_id, True)
    try:
        page = client.get("/admin/").get_data(as_text=True)
        assert 'data-action="kick"' in page
        assert "&#39;;alert(1);//" in page
        assert 'onclick="kickUser(' not in page
        assert 'onclick="banUser(' not in page
        assert 'onclick="deleteUser(' not in page
        assert "\');alert(1);//" not in page
    finally:
        set_admin_status(admin_name, False)
        set_user_online(victim_id, False)


def test_admin_settings_page_lists_every_game():
    from pathlib import Path

    html = (
        Path(__file__).resolve().parents[1] / "templates" / "admin_settings.html"
    ).read_text(encoding="utf-8")
    for game in ("Слоты", "Кости", "Рулетка", "Монетка", "Краш", "Блэкджек", "Мины",
                 "Хай-Лоу", "Скачки", "Колесо", "Башня", "Лимбо", "Пенальти", "Кено"):
        assert game in html, game


def test_client_side_html_injection_points_are_escaped():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "templates"
    leaderboard = (root / "leaderboard.html").read_text(encoding="utf-8")
    assert "escapeHtml(short)" in leaderboard
    assert "${l.username}" not in leaderboard

    dashboard = (root / "dashboard.html").read_text(encoding="utf-8")
    assert "escapeHtml(d.broadcast)" in dashboard
