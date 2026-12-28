"""Owner-first cards: who sees a card, in what order, and who may answer (common/card_audience.py),
and that every way out of the API (REST, /ws, the event stream) applies it."""

import asyncio
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# `app` has to be the API's, not another service's (conftest.py puts them all on the path).
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "service_api"))
for _name, _value in {
    "MYSQL_DATABASE": "test_host",
    "MYSQL_USER": "root",
    "MYSQL_PSWD": "testrootpassword",
    "MYSQL_NAME": "test_alfr3d_db",
    "KAFKA_BOOTSTRAP_SERVERS": "localhost:9092",
    "ALFR3D_ENV_NAME": "test_env",
    "ALFR3D_SECRETS_KEY": "8pS1sOe6r8kM2v3z1Q5X0jz3n5aQ6l1V9j0k3m0zQeM=",  # noqa: E501  # pragma: allowlist secret
}.items():
    os.environ.setdefault(_name, _value)

from auth import jwt_utils  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from common import card_audience as ca  # noqa: E402
from services.service_sa.sa.context_frame import ContextFrame  # noqa: E402
from services.service_sa.sa.engine import SAEngine  # noqa: E402

ME, PARTNER, GUEST, COOWNER = 1, 2, 3, 4
VIEWERS = {
    "me": ca.viewer_for(ME, "technoking"),
    "coowner": ca.viewer_for(COOWNER, "owner"),
    "partner": ca.viewer_for(PARTNER, "resident"),
    "guest": ca.viewer_for(GUEST, "guest"),
    "kitchen": ca.SHARED_SCREEN,
}


def _card(rule_id, priority=3, **extra):
    card = {"rule_id": rule_id, "mode": rule_id, "content": rule_id, "priority": priority, **extra}
    frame = ContextFrame()
    frame.account_people = {"primary_owner": ME, "google": ME}
    SAEngine._stamp_audience(rule_id, card, frame)
    return card


def _rules(cards, who):
    return [c["rule_id"] for c in ca.personal_view(cards, VIEWERS[who])]


def _who_sees(card):
    return {who for who, viewer in VIEWERS.items() if ca.can_see(card, viewer)}


class TestAudiences:
    def test_every_rule_has_one(self):
        assert set(ca.RULE_AUDIENCES) == {rule[0] for rule in SAEngine.DISPLAY_RULES}

    @pytest.mark.parametrize(
        "rule_id, expected",
        [
            ("email", {"me"}),
            ("travel", {"me"}),
            ("device_health", {"me", "coowner"}),
            ("presence_deviation", {"me", "coowner", "partner"}),
            ("guest_overstay_advisory", {"me", "coowner", "partner", "kitchen"}),
            ("recommendation", {"me", "coowner", "partner", "kitchen"}),
            ("weather", set(VIEWERS)),
            ("a_rule_nobody_thought_about", {"me", "coowner"}),
        ],
    )
    def test_who_sees_it(self, rule_id, expected):
        assert _who_sees(_card(rule_id)) == expected

    def test_an_urgent_owner_card_reaches_residents_but_not_guests_or_the_kitchen(self):
        card = _card("system_health", urgent=True)
        assert _who_sees(card) == {"me", "coowner", "partner"}

    def test_a_phone_card_is_for_the_person_whose_phone_it_is(self):
        assert _who_sees(_card("attention_focus", audience_user_id=PARTNER)) == {"partner"}

    def test_a_card_about_nobody_known_is_for_nobody(self):
        assert _who_sees(_card("attention_focus", audience_user_id=None)) == set()

    def test_a_card_about_a_persons_own_device_stays_off_shared_screens(self):
        card = _card("rhythm_break_anomaly", audience=ca.RESIDENTS)
        assert _who_sees(card) == {"me", "coowner", "partner"}

    def test_asking_to_be_a_shared_screen_never_shows_more(self):
        assert ca.viewer_for(GUEST, "guest", True) == VIEWERS["guest"]
        kitchen = ca.viewer_for(ME, "owner", True)
        assert not ca.can_see(_card("email"), kitchen)
        assert not ca.can_see(_card("disk_health", urgent=True), kitchen)
        assert ca.can_see(_card("recommendation"), kitchen)


class TestViews:
    CARDS = [
        _card("time", 1),
        _card("household_composition", 2.3, urgent=True),
        _card("recommendation", 2.45),
        _card("travel", 2.5),
        _card("focus_needed", 3.5),
        _card("email", 4),
    ]

    def test_the_owners_time_bound_cards_go_above_the_house(self):
        assert _rules(self.CARDS, "me") == [
            "household_composition", "time", "travel", "focus_needed", "recommendation", "email",
        ]  # fmt: skip
        assert _rules(self.CARDS, "partner") == ["household_composition", "time", "recommendation"]

    def test_putting_a_card_away_is_personal_unless_it_is_urgent(self):
        cards = [_card("weather", hidden_for=[ME]), _card("system_health", urgent=True)]
        assert _rules(cards, "me") == ["system_health"]
        assert _rules(cards, "partner") == ["system_health", "weather"]
        assert _rules(cards, "kitchen") == ["weather"]

    def test_only_owners_and_residents_on_their_own_screens_can_answer(self):
        for who, expected in dict(
            me=True, coowner=True, partner=True, guest=False, kitchen=False
        ).items():
            (card,) = ca.personal_view([_card("weather")], VIEWERS[who])
            assert (card["can_answer"], card["position"]) == (expected, 0), who

    def test_nobody_is_told_who_else_a_card_is_for_or_who_dismissed_it(self):
        cards = [_card("weather", hidden_for=[PARTNER])]
        for view in (ca.personal_view(cards, VIEWERS["me"]), ca.house_view(cards)):
            assert all(not {"audience", "audience_user_id", "hidden_for"} & set(c) for c in view)

    def test_before_switching_over_one_dismissal_still_hides_it_for_the_house(self):
        cards = [_card("weather", hidden_for=[ME]), _card("email")]
        assert [c["rule_id"] for c in ca.house_view(cards)] == ["email"]


def test_the_engine_logs_each_persons_view_only_when_it_changes(caplog):
    frame = ContextFrame()
    frame.person_presence = [{"user_id": PARTNER, "username": "sam", "user_type": "resident"}]
    engine = SAEngine()
    with caplog.at_level("INFO", logger="SALog"):
        for _ in range(2):
            engine._log_views([_card("email"), _card("weather")], frame)
    assert caplog.messages.count("Card view for sam: weather") == 1


# --- the API ---------------------------------------------------------------------------------

CALENDAR_EVENT = {"id": "c1", "subject_type": "calendar_event", "message": "New: dentist"}
OTHER_EVENT = {"id": "e1", "message": "hello"}


@pytest.fixture()
def api(monkeypatch):
    monkeypatch.delenv("ALFR3D_OPEN_READS", raising=False)
    monkeypatch.setenv("ALFR3D_CARD_VIEWS", "on")
    import card_views
    import dependencies
    from app import app

    monkeypatch.setattr(card_views, "_calendar_person", lambda: ME)
    monkeypatch.setattr(
        dependencies, "recent_sa", [_card("email"), _card("recommendation"), _card("weather")]
    )
    monkeypatch.setattr("routes.events.recent_sa", dependencies.recent_sa)
    monkeypatch.setattr("routes.events.recent_events", [CALENDAR_EVENT, OTHER_EVENT])
    return TestClient(app)


def _as(user_id, user_type, **headers):
    token = jwt_utils.create_access_token(user_id, user_type)
    return {"Authorization": f"Bearer {token}", **headers}


SHARED = {"X-Alfr3d-Screen": "shared"}


@pytest.mark.parametrize(
    "headers, rules, events",
    [
        (_as(ME, "owner"), ["recommendation", "weather", "email"], ["c1", "e1"]),
        (_as(PARTNER, "resident"), ["recommendation", "weather"], ["e1"]),
        (_as(GUEST, "guest"), ["weather"], ["e1"]),
        (_as(ME, "owner", **SHARED), ["recommendation", "weather"], ["e1"]),
    ],
)
def test_each_screen_reads_its_own(api, headers, rules, events):
    cards = api.get("/api/situational-awareness", headers=headers).json()
    assert sorted(c["rule_id"] for c in cards) == sorted(rules)
    assert [e["id"] for e in api.get("/api/events", headers=headers).json()] == events


def test_an_open_reads_visitor_is_a_shared_screen(api, monkeypatch):
    monkeypatch.setenv("ALFR3D_OPEN_READS", "true")
    cards = api.get("/api/situational-awareness").json()
    assert {c["rule_id"] for c in cards} == {"recommendation", "weather"}
    assert not any(c["can_answer"] for c in cards)


def test_the_calendar_is_only_for_its_owner(api):
    with patch("routes.environment.db_connection") as connection:
        for headers in (_as(PARTNER, "resident"), _as(GUEST, "guest"), _as(ME, "owner", **SHARED)):
            got = api.get("/api/calendar/events", headers=headers).json()
            assert got["events"] == []
        connection.assert_not_called()


def test_until_it_is_switched_on_everyone_gets_the_one_list(api, monkeypatch):
    monkeypatch.delenv("ALFR3D_CARD_VIEWS")
    cards = api.get("/api/situational-awareness", headers=_as(GUEST, "guest")).json()
    assert [c["rule_id"] for c in cards] == ["email", "recommendation", "weather"]
    assert len(api.get("/api/events", headers=_as(GUEST, "guest")).json()) == 2


def test_a_shared_screen_cannot_answer(api):
    with patch("routes.context.db_connection") as connection:
        body = {"rule_id": "weather", "action": "dismissed"}
        path = "/api/context/card-interaction"
        assert api.post(path, json=body, headers=_as(ME, "owner", **SHARED)).status_code == 403
        connection.assert_not_called()
        assert api.post(path, json=body, headers=_as(ME, "owner")).status_code == 200


def test_every_socket_is_sent_its_own_view(api, monkeypatch):
    """The viewer comes from the real handshake (token and ?screen=); each then gets its own."""
    from dependencies import manager

    met = []
    accept = manager.connect

    async def connect(websocket, subprotocol, viewer):
        met.append(viewer)
        await accept(websocket, subprotocol, viewer)

    monkeypatch.setattr(manager, "connect", connect)
    for user_id, user_type, query in (
        (ME, "owner", ""),
        (GUEST, "guest", ""),
        (ME, "owner", "?screen=shared"),
    ):
        token = jwt_utils.create_access_token(user_id, user_type)
        with api.websocket_connect(f"/ws{query}", subprotocols=["alfr3d.bearer", token]):
            pass
    assert [(v.user_id, v.user_type, v.shared) for v in met] == [
        (ME, "owner", False),
        (GUEST, "guest", False),
        (ME, "owner", True),
    ]

    class Socket:
        async def send_json(self, message):
            self.got = {c["rule_id"] for c in message["data"]}

    cards = [_card("email"), _card("recommendation"), _card("weather")]
    sockets = [Socket() for _ in met]
    monkeypatch.setattr(manager, "active_connections", sockets)
    monkeypatch.setattr(manager, "_viewers", dict(zip(sockets, met)))
    asyncio.run(
        manager.broadcast_views("situational_awareness", lambda v: ca.personal_view(cards, v))
    )
    assert [s.got for s in sockets] == [
        {"email", "recommendation", "weather"},
        {"weather"},
        {"recommendation", "weather"},
    ]


def test_a_socket_that_left_is_forgotten():
    from dependencies import ConnectionManager

    manager, socket = ConnectionManager(), MagicMock()
    socket.accept = MagicMock(side_effect=lambda **_: asyncio.sleep(0))
    asyncio.run(manager.connect(socket, None, VIEWERS["me"]))
    manager.disconnect(socket)
    assert (manager.active_connections, manager._viewers) == ([], {})
