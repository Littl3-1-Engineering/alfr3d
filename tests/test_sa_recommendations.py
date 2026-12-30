"""Recommendation cards (sa/recommendations.py): anything a predictor is more than 80 % sure of is
offered, accepting raises that habit's confidence and dismissing lowers it. No habit is special, an
answer is remembered per habit, and nothing here can reach a device."""

import inspect
import random
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from common import jsonutil
import pytest

from services.service_sa.sa import engine, outcomes, predictors, recommendations as rec
from services.service_sa.sa.learners.base import Profile

UTC = "UTC"
D0 = datetime(2026, 10, 14)
NOW = datetime(2026, 11, 18, 23, 10)  # a Wednesday; slot 23:00
SLOT = str(23 * 60)
A = rec.Answers


def _profile(entity="switch.a", action="switch_off", p=0.9, n=25, kind="weekday", fitted=None):
    cell = {"p": p, "n": n, "trust": 0.6, "because": "switched off on 23 of 25 weekdays"}
    return Profile(
        learner=rec.NAME,
        learner_version=rec.VERSION,
        subject_type="device",
        subject_id=entity,
        signal=rec.SIGNAL,
        params={"predictor": "switch_next_change", "actions": {action: {kind: {SLOT: cell}}}},
        fitted_to=fitted or NOW.date(),
    )


def _device(device_id=1, name="Lamp A", state="on"):
    return {"id": device_id, "name": name, "state": state}


def _recommend(profiles, devices, answers=None, now=NOW):
    return rec.recommend(profiles, devices, answers or {}, now, UTC)


OWNER, RESIDENT = (1, "owner"), (2, "resident")


def _row(action, days_ago=0.0, key="switch_off:1", detail=None, by=OWNER):
    if action == "accept":
        action, detail = "tapped", rec.ACCEPT_DETAIL
    return (key, action, detail, NOW - timedelta(days=days_ago), *by)


def _score(rows, p=0.9, n=25):
    return rec.confidence(p, n, rec.tally(rows, NOW).get(("switch_off", 1), A()))


class TestConfidence:
    def test_without_answers_it_is_the_predictors_own_probability(self):
        assert rec.confidence(0.87, 25) == pytest.approx(0.87)
        assert rec.confidence(0.87, 0) == 0.0  # nothing behind it

    def test_accepting_raises_it_and_dismissing_lowers_it(self):
        before = _score([])
        assert _score([_row("accept", 1)]) > before > _score([_row("dismissed", 1)])

    def test_not_useful_counts_for_more_than_a_dismissal(self):
        assert _score([_row("not_useful", 1)]) < _score([_row("dismissed", 1)])

    def test_got_it_and_a_tap_that_did_not_accept_change_nothing(self):
        assert _score([_row("acked", 1), _row("tapped", 2)]) == _score([])

    def test_a_few_dismissals_hide_even_a_perfect_habit(self):
        rows = [_row("dismissed", d) for d in range(1, 8)]
        assert _score(rows, p=1.0) < 0.8

    def test_a_long_record_of_accepts_does_not_drown_new_dismissals(self):
        accepts = [_row("accept", d) for d in range(10, 60)]
        assert _score(accepts + [_row("dismissed", d) for d in range(1, 5)], p=0.85) < 0.8

    def test_accepts_buy_tolerance_for_a_dismissal(self):
        no = [_row("dismissed", d) for d in (1, 2)]
        assert (
            _score(no, p=0.85) < 0.8 < _score(no + [_row("accept", d) for d in (3, 4, 5)], p=0.85)
        )

    def test_thin_history_moves_faster(self):
        rows = [_row("dismissed", 1)]
        assert _score(rows, n=5) < _score(rows, n=25)

    def test_an_answer_fades_so_a_turned_down_habit_can_return(self):
        fresh = [_row("dismissed", d) for d in (1, 2, 3)]
        old = [_row("dismissed", d) for d in (121, 122, 123)]
        assert _score(fresh, p=0.88) < 0.8 < _score(old, p=0.88)


class TestTally:
    def test_the_same_evening_on_two_surfaces_is_one_answer_and_the_no_wins(self):
        rows = [_row("accept", 1.0), _row("dismissed", 0.99)]
        got = rec.tally(rows, NOW)[("switch_off", 1)]
        assert (got.times_accepted, got.times_dismissed) == (0, 1)
        assert rec.tally(rows[::-1], NOW)[("switch_off", 1)] == got  # whatever the order

    def test_an_answer_to_a_grouped_card_is_credited_to_every_device(self):
        got = rec.tally([_row("accept", 1, key="switch_off:1,2,30")], NOW)
        assert set(got) == {("switch_off", 1), ("switch_off", 2), ("switch_off", 30)}

    def test_a_malformed_key_is_ignored(self):
        assert rec.tally([_row("accept", 1, key="")], NOW) == {}

    def test_the_key_does_not_depend_on_the_order(self):
        assert rec.subject_key("switch_on", [9, 2]) == "switch_on:2,9"


class TestRecommend:
    def test_over_the_bar_is_offered_and_at_the_bar_is_not(self):
        devices = {"switch.a": _device()}
        assert len(_recommend([_profile(p=0.81)], devices)) == 1
        assert _recommend([_profile(p=0.80)], devices) == []

    def test_no_kind_of_action_is_special(self):
        got = _recommend(
            [_profile("switch.a"), _profile("switch.b", action="switch_on")],
            {"switch.a": _device(), "switch.b": _device(2, "Heater", "off")},
        )
        made = {c["content"]: c["data"]["actions"][0]["command"] for c in rec.cards(got)}
        assert made == {"Turn off Lamp A?": "turn_off", "Turn on Heater?": "turn_on"}

    def test_nothing_to_do_is_not_offered(self):
        assert _recommend([_profile()], {"switch.a": _device(state="off")}) == []
        assert _recommend([_profile()], {"switch.a": _device(state="unavailable")}) == []
        assert _recommend([_profile()], {}) == []  # unreachable, or gone

    def test_another_hour_or_kind_of_day_is_not_offered(self):
        devices = {"switch.a": _device()}
        assert _recommend([_profile()], devices, now=NOW + timedelta(minutes=30)) == []
        assert _recommend([_profile(kind="offday")], devices) == []

    def test_a_learner_that_stopped_fitting_goes_silent(self):
        old = _profile(fitted=NOW.date() - timedelta(days=rec.MAX_FIT_AGE_DAYS + 1))
        assert _recommend([old], {"switch.a": _device()}) == []

    @pytest.mark.parametrize("action", ["accept", "dismissed", "not_useful", "acked"])
    def test_an_answer_lasts_the_night(self, action):
        answers = rec.tally([_row(action, 0.1)], NOW)
        assert _recommend([_profile(p=1.0)], {"switch.a": _device()}, answers) == []

    def test_a_residents_no_hides_it_for_them_and_leaves_the_owner_the_question(self):
        answers = rec.tally([_row("dismissed", 0.1, by=RESIDENT)], NOW)
        # 0.81 would fall below the bar if the no counted already
        (card,) = rec.cards(_recommend([_profile(p=0.81)], {"switch.a": _device()}, answers))
        assert card["hidden_for"] == [2]

    @pytest.mark.parametrize("action", ["accept", "dismissed"])
    def test_the_owner_settles_it_whatever_a_resident_said(self, action):
        for minutes in (0.05, 0.15):  # before or after the resident
            rows = [_row("dismissed", 0.1, by=RESIDENT), _row(action, minutes)]
            answers = rec.tally(rows, NOW)
            assert _recommend([_profile(p=1.0)], {"switch.a": _device()}, answers) == []
            got = answers[("switch_off", 1)]
            assert (got.times_accepted, got.times_dismissed) == (
                (1, 0) if action == "accept" else (0, 1)
            )

    def test_a_residents_yes_settles_it_because_it_has_been_done(self):
        answers = rec.tally([_row("accept", 0.1, by=RESIDENT)], NOW)
        assert _recommend([_profile(p=1.0)], {"switch.a": _device()}, answers) == []

    def test_a_residents_no_counts_once_the_night_is_over(self):
        rows = [_row("dismissed", d, by=RESIDENT) for d in (1, 2)]
        got = rec.tally(rows, NOW)[("switch_off", 1)]
        assert (got.times_dismissed, got.hidden_for) == (2, frozenset())

    def test_an_answer_from_before_people_were_recorded_counts_as_the_owners(self):
        assert rec.tally([_row("dismissed", 0.1, by=(None, None))], NOW)[
            ("switch_off", 1)
        ].settled_at

    def test_what_a_resident_said_no_to_is_asked_apart_from_the_rest(self):
        answers = rec.tally([_row("dismissed", 0.1, by=RESIDENT)], NOW)
        cards = rec.cards(
            _recommend(
                [_profile("switch.a"), _profile("switch.b")],
                {"switch.a": _device(1, "Lamp A"), "switch.b": _device(2, "Lamp B")},
                answers,
            )
        )
        assert {c["content"]: c["hidden_for"] for c in cards} == {
            "Turn off Lamp A?": [2],
            "Turn off Lamp B?": [],
        }

    def test_dismissals_on_past_evenings_take_the_card_away(self):
        devices = {"switch.a": _device()}
        answers = rec.tally([_row("dismissed", d) for d in (1, 2, 3)], NOW)
        assert _recommend([_profile(p=0.88)], devices)
        assert _recommend([_profile(p=0.88)], devices, answers) == []

    def test_the_slot_is_local_time(self):
        slot, kind, start = rec.current_slot(datetime(2026, 11, 21, 4, 47, 9), "America/Toronto")
        assert (slot, kind) == (23 * 60 + 30, "weekday")  # still Friday evening there
        assert start == datetime(2026, 11, 21, 4, 30)


class TestCards:
    def _found(self):
        return _recommend(
            [_profile("switch.a", p=0.95), _profile("switch.b", p=0.85)],
            {"switch.a": _device(1, "Lamp A"), "switch.b": _device(2, "Lamp B")},
            {("switch_off", 1): A((1.0,), 1, 0, NOW - timedelta(days=1))},
        )

    def test_one_question_for_what_is_done_the_same_way_at_once(self):
        (card,) = rec.cards(self._found())
        assert card["content"] == "Turn off Lamp A and Lamp B?"
        assert card["data"]["subject_key"] == "switch_off:1,2"
        assert [a["device_id"] for a in card["data"]["actions"]] == [1, 2]
        assert card["data"]["confidence"] == 0.85  # its least certain part
        assert "Lamp A: accepted 1, dismissed 0 so far" in card["data"]["because"]

    def test_the_card_identity_is_the_key_the_answers_are_read_by(self):
        (card,) = rec.cards(self._found())
        key = engine.SAEngine._card_subject_key("recommendation", card)
        assert set(rec.tally([_row("accept", 1, key=key)], NOW)) == {
            ("switch_off", 1),
            ("switch_off", 2),
        }

    def test_it_is_recorded_as_a_layer_3_proposal(self):
        rows = rec.inferences(self._found())
        assert {(r.layer, r.kind, r.signal) for r in rows} == {(3, "proposal", "switch_off")}
        assert rows[0].window_start == datetime(2026, 11, 18, 23, 0)
        jsonutil.dumps([r.evidence for r in rows])


class TestRegistry:
    def test_every_registered_predictor_and_action_type_can_make_a_card(self):
        assert set(rec.OUTLOOKS) == {p.key for p in predictors.REGISTRY}
        assert set(rec.ACTIONS) == set(outcomes.ACTION_TYPES)

    def test_the_module_cannot_reach_a_device(self):
        source = inspect.getsource(rec)
        for forbidden in ("ha_control_device", "ha_utils", "get_producer", "requests"):
            assert forbidden not in source


class TestFit:
    def _lamp(self, days):
        rng = random.Random(3)
        out = [(D0, "off")]
        for d in range(days):
            day = D0 + timedelta(days=d)
            out.append((day + timedelta(hours=17, minutes=rng.randint(5, 25)), "on"))
            out.append((day + timedelta(hours=23, minutes=rng.randint(5, 25)), "off"))
        return out

    def _fit(self, transitions, days):
        slots = {
            "switch.a": predictors.slots(transitions, D0 + timedelta(days=days), UTC),
            "switch." + "x" * 80: predictors.slots(transitions, D0 + timedelta(days=days), UTC),
        }
        with patch.object(rec.predictors, "load_slots", return_value=slots):
            return rec.fit("/lake")

    def test_a_regular_habit_goes_from_history_to_card(self):
        (profile,) = self._fit(self._lamp(35), 35)  # the id too long to store is skipped
        jsonutil.dumps(profile.params)
        assert set(profile.params["actions"]) == {"switch_on", "switch_off"}
        assert profile.fitted_to == date(2026, 11, 17)
        off = profile.params["actions"]["switch_off"]
        assert all(
            cell["p"] > 0.8 and cell["n"] >= rec.MIN_COMPARABLE_DAYS
            for cells in off.values()
            for cell in cells.values()
        )
        found = _recommend([profile], {"switch.a": _device()}, now=datetime(2026, 11, 18, 22, 40))
        assert [r.proposal.action_type for r in found] == ["switch_off"]

    def test_too_little_history_stores_nothing(self):
        assert self._fit(self._lamp(6), 6) == []


class TestTheRule:
    def _check(self, presence, profiles):
        frame = SimpleNamespace(now=NOW.replace(tzinfo=timezone.utc), person_presence=presence)
        conn = MagicMock()
        cursor = conn.cursor.return_value
        cursor.fetchall.side_effect = [
            [],
            [(1, "Lamp A", "switch.a", '{"state": "on"}'), (2, "New", "switch.n", None)],
        ]
        sa = engine.SAEngine()
        with patch.object(engine.pymysql, "connect", return_value=conn), patch.object(
            engine.inference_store, "load_profiles", return_value=profiles
        ), patch.object(sa, "_persist_inferences") as persist, patch(
            "services.service_sa.sa.silver.TIMEZONE", UTC
        ), patch(
            "sa.silver.TIMEZONE", UTC
        ):
            return sa.check_recommendation(frame), persist

    def test_a_resident_at_home_gets_the_card_and_it_is_recorded(self):
        got, persist = self._check([{"home": True, "user_type": "resident"}], [_profile()])
        assert [c["content"] for c in got] == ["Turn off Lamp A?"]
        persist.assert_called_once()

    @pytest.mark.parametrize(
        "presence",
        [None, [], [{"home": False, "user_type": "owner"}], [{"home": True, "user_type": "guest"}]],
    )
    def test_an_empty_house_or_only_guests_gets_none(self, presence):
        got, persist = self._check(presence, [_profile()])
        assert got is None and not persist.called

    def test_no_habits_learned_is_silent(self):
        assert self._check([{"home": True, "user_type": "owner"}], [])[0] is None
