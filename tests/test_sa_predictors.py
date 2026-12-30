"""Predictor registry and the proof predictor `switch_next_change` (sa/predictors.py). A habit must
be predicted at the moment it happens, an irregular switch must not be, and below the floors it must
say 'insufficient evidence' and nothing else. What a routine did, and an empty house, teach nothing.
Nothing here, or in the module, can reach a device."""

import random
from datetime import date, datetime, timedelta

import duckdb
import pytest

from services.service_sa.sa import predictors

UTC = "UTC"
D0 = datetime(2026, 10, 14)  # a Wednesday, clear of Thanksgiving (2026-10-12)


def _evenings(days, on=(17, 0), off=(23, 45), jitter=10, skip=0.0, off_days=None, seed=1):
    """A lamp that comes on around `on` and goes off around `off` each day (UTC = local here)."""
    rng = random.Random(seed)
    out = [(D0, "off")]
    for d in range(days):
        day = D0 + timedelta(days=d)
        if rng.random() < skip:
            continue
        hh, mm = off_days if off_days and predictors.day_kind(day.date()) == "offday" else off
        out.append((day + timedelta(hours=on[0], minutes=on[1] + rng.randint(0, jitter)), "on"))
        out.append((day + timedelta(hours=hh, minutes=mm + rng.randint(-jitter, jitter)), "off"))
    return out


def _slots(transitions, days, **kw):
    return predictors.slots(transitions, D0 + timedelta(days=days), UTC, **kw)


def _coin(days, seed=7):
    rng = random.Random(seed)
    return [
        (D0 + timedelta(days=d, hours=h, minutes=rng.randint(0, 59)), rng.choice(["on", "off"]))
        for d in range(days)
        for h in range(24)
    ]


def _at(rows, hour, minute=0, day=0):
    when = D0 + timedelta(days=day, hours=hour, minutes=minute)
    return next(r for r in rows if r.at == when)


class TestSlots:
    def test_a_slot_records_the_change_that_followed_inside_the_hour(self):
        tr = [(D0, "off"), (D0 + timedelta(hours=10, minutes=40), "on")]
        rows = _slots(tr, 1)
        assert _at(rows, 9, 30).changed_at is None  # 70 minutes ahead
        assert _at(rows, 10).changed_at == D0 + timedelta(hours=10, minutes=40)
        assert _at(rows, 10, 30).changed_at is not None
        assert _at(rows, 10).action == "switch_on" and _at(rows, 11).action == "switch_off"

    def test_the_series_starts_at_the_first_known_state_and_stops_at_the_last_closed_window(self):
        tr = [(D0 + timedelta(hours=5), "unavailable"), (D0 + timedelta(hours=6, minutes=5), "on")]
        rows = predictors.slots(tr, D0 + timedelta(hours=9), UTC)
        assert rows[0].at == D0 + timedelta(hours=6, minutes=30)  # nothing is invented before
        assert rows[-1].at == D0 + timedelta(hours=8)  # 08:30's hour is still open at 09:00
        assert predictors.slots([], D0, UTC) == []

    def test_a_state_ha_lost_is_unknown_not_unchanged(self):
        tr = [
            (D0, "on"),
            (D0 + timedelta(hours=10, minutes=30), "unavailable"),
            (D0 + timedelta(hours=12, minutes=15), "off"),
        ]
        rows = _slots(tr, 1)
        assert _at(rows, 9).status == "ok"
        assert _at(rows, 10).status == "unknown"  # lost inside the window
        assert _at(rows, 11).status == "unknown" and _at(rows, 11).action is None
        assert _at(rows, 13).status == "ok" and _at(rows, 13).action == "switch_on"

    def test_a_repeated_state_is_not_a_change(self):
        tr = [(D0, "on"), (D0 + timedelta(hours=3, minutes=10), "on")]
        assert all(r.changed_at is None for r in _slots(tr, 1))

    def test_local_time_and_day_follow_the_zone(self):
        tr = [(datetime(2026, 10, 17, 3, 0), "on")]  # Saturday 03:00 UTC = Friday 23:00 Toronto
        row = predictors.slots(tr, datetime(2026, 10, 17, 5), "America/Toronto")[0]
        assert (row.day, row.slot, row.kind) == (date(2026, 10, 16), 23 * 60, "weekday")

    def test_a_statutory_holiday_is_a_day_off(self):
        assert predictors.day_kind(date(2026, 12, 25)) == "offday"  # a Friday
        assert predictors.day_kind(date(2026, 12, 24)) == "weekday"
        assert predictors.day_kind(date(2026, 12, 27)) == "offday"  # a Sunday

    def test_an_empty_house_teaches_nothing(self):
        away = lambda at: at < D0 + timedelta(hours=8)  # noqa: E731 -- home until 08:00
        rows = _slots(_evenings(1), 1, home=away)
        assert _at(rows, 7).status == "ok" and _at(rows, 16, 30).status == "away"


class TestWhatARoutineDidIsNotAHabit:
    CMD = D0 + timedelta(hours=17)

    def _status(self, change, command, state="on"):
        rows = _slots([(D0, "off"), (change, "on")], 1, automated=[(command, state)])
        return _at(rows, 17).status

    def test_a_change_right_after_the_command_is_automated(self):
        assert self._status(self.CMD + timedelta(seconds=3), self.CMD) == "automated"

    def test_the_command_must_match_the_change_and_come_just_before_it(self):
        assert self._status(self.CMD + timedelta(seconds=3), self.CMD, "off") == "ok"
        assert self._status(self.CMD + timedelta(minutes=30), self.CMD) == "ok"
        assert self._status(self.CMD + timedelta(minutes=5), self.CMD + timedelta(hours=1)) == "ok"

    def test_a_lamp_a_routine_turns_on_is_still_the_households_to_turn_off(self):
        tr = _evenings(40)
        own = [(t - timedelta(seconds=2), s) for t, s in tr if s == "on"]
        rows = _slots(tr, 40, automated=own)
        on = predictors.evaluate(rows, "switch_on")
        assert on["status"] == "insufficient_evidence" and on["changes"] == 0
        assert predictors.evaluate(rows, "switch_off")["status"] == "scored"

    def test_commands_that_were_not_a_persons_are_read_from_the_lake(self, tmp_path):
        folder = tmp_path / "bronze" / "device_command_history" / "date=2026-10-01"
        folder.mkdir(parents=True)
        con = duckdb.connect()
        con.execute(
            "CREATE TABLE c AS SELECT * FROM (VALUES "
            "('switch.lamp','turn_on','routine',1,TIMESTAMP '2026-10-01 17:00:00'),"
            "('switch.lamp','turn_off','user',1,TIMESTAMP '2026-10-01 18:00:00'),"
            "('switch.lamp','turn_on','autonomy',0,TIMESTAMP '2026-10-01 19:00:00'),"
            "('switch.other','turn_off','autonomy',1,TIMESTAMP '2026-10-01 20:00:00'),"
            "('switch.other','turn_on','system',1,TIMESTAMP '2026-10-01 21:00:00'),"
            "('switch.lamp','toggle','routine',1,TIMESTAMP '2026-10-01 21:00:00')"
            ") t(entity_ref, command, origin, success, issued_at)"
        )
        con.execute(f"COPY c TO '{folder / 'part-0.parquet'}' (FORMAT PARQUET)")
        assert predictors.automated_commands(str(tmp_path)) == {
            "switch.lamp": [(datetime(2026, 10, 1, 17), "on")],
            "switch.other": [
                (datetime(2026, 10, 1, 20), "off"),
                (datetime(2026, 10, 1, 21), "on"),
            ],
        }
        assert predictors.automated_commands(str(tmp_path / "nothing")) == {}


class TestEvaluate:
    def test_a_regular_lamp_has_clear_skill_both_ways(self):
        rows = _slots(_evenings(40), 40)
        for action in ("switch_on", "switch_off"):
            score = predictors.evaluate(rows, action)
            assert score["status"] == "scored" and score["skill"] > 0.5, action
            assert score["brier"] < score["baseline_brier"]

    def test_an_irregular_lamp_has_no_skill_to_speak_of(self):
        rows = _slots(_coin(40), 40)
        for action in ("switch_on", "switch_off"):
            assert predictors.evaluate(rows, action)["skill"] < predictors.MIN_SKILL
            assert not predictors.ChangeModel(rows, "s", action).speaks

    @pytest.mark.parametrize("days, reason", [(8, "training days"), (14, "training days")])
    def test_too_few_days_is_insufficient_evidence_and_nothing_else(self, days, reason):
        got = predictors.evaluate(_slots(_evenings(days), days), "switch_off")
        assert got["status"] == "insufficient_evidence" and reason in got["reason"]
        assert "skill" not in got

    def test_one_change_in_several_slots_counts_once(self):
        tr = [(D0, "off")]
        for d in range(0, 40, 8):  # five evenings in forty days, two slots each
            tr += [(D0 + timedelta(days=d, hours=17, minutes=40), "on")]
            tr += [(D0 + timedelta(days=d, hours=22), "off")]
        got = predictors.evaluate(_slots(tr, 40), "switch_on")
        assert got["changes"] == 5 and "changes by the household" in got["reason"]

    def test_the_split_is_in_time_order_so_the_future_is_never_trained_on(self):
        # The habit moves in the last 30 % of days: trained on the old one, skill must collapse.
        cut = 28
        tr = [e for e in _evenings(40) if e[0] < D0 + timedelta(days=cut)]
        late = _evenings(40, on=(9, 0), off=(15, 0))
        tr += [e for e in late if e[0] >= D0 + timedelta(days=cut)]
        got = predictors.evaluate(_slots(tr, 40), "switch_off")
        assert got["skill"] < predictors.MIN_SKILL and got["stability"] < 0.5


class TestPredict:
    def _model(self, transitions, days, action="switch_off", **kw):
        return predictors.ChangeModel(_slots(transitions, days, **kw), "switch.lamp", action)

    def test_the_habit_is_predicted_when_it_happens_and_not_before(self):
        model = self._model(_evenings(40), 40)
        due, early = model.predict(23 * 60, "weekday"), model.predict(20 * 60, "weekday")
        assert due.probability > 0.8 and early.probability < 0.1
        assert (due.predictor, due.subject) == ("switch_next_change", "switch.lamp")
        assert due.because[0].startswith("switched off within the hour on ")
        assert "weekdays at 23:00, with someone home" in due.because[0]
        assert "held-out skill" in due.because[1]

    def test_a_lamp_that_comes_on_at_a_varying_minute_is_still_predicted(self):
        """`switch_usual_state` never proposed this one: by the hour the lamp was 'usually on', it
        was on already."""
        model = self._model(_evenings(40, on=(17, 5), jitter=30), 40, "switch_on")
        assert model.predict(17 * 60, "weekday").probability > 0.8

    def test_weekends_are_as_confident_as_their_own_history_allows(self):
        """A weekend is two days in seven. That is not missing data, and must not cap confidence
        under the card bar whatever the evidence."""
        model = self._model(_evenings(60), 60)
        weekend = model.predict(23 * 60, "offday")
        assert weekend.probability > 0.8 and weekend.confidence >= 0.3
        assert weekend.confidence < model.predict(23 * 60, "weekday").confidence  # fewer days

    def test_the_weekend_can_differ_from_the_weekday(self):
        model = self._model(_evenings(60, off=(22, 15), off_days=(26, 15)), 60)
        assert model.predict(21 * 60 + 30, "weekday").probability > 0.8
        assert model.predict(21 * 60 + 30, "offday").probability < 0.3

    def test_skill_decides_whether_to_speak_and_does_not_scale_confidence(self):
        clean, loose = self._model(_evenings(60), 60), self._model(_evenings(60, jitter=40), 60)
        assert loose.score["skill"] < clean.score["skill"] - 0.05
        got = [
            m.predict(23 * 60, "weekday").confidence / m.score["stability"] for m in (clean, loose)
        ]
        assert got[0] == pytest.approx(got[1], rel=0.05)

    def test_time_ha_did_not_know_the_state_lowers_confidence(self):
        tr = _evenings(40)
        gaps = [(D0 + timedelta(days=d, hours=h), s) for d in range(40) for h, s in
                ((2, "unavailable"), (14, "off"))]  # fmt: skip
        whole, patchy = self._model(tr, 40), self._model(tr + gaps, 40)
        a, b = (m.predict(23 * 60, "weekday").confidence for m in (whole, patchy))
        assert b < 0.7 * a

    def test_confidence_rises_with_evidence(self):
        small = self._model(_evenings(20), 20).predict(23 * 60, "weekday")
        large = self._model(_evenings(60), 60).predict(23 * 60, "weekday")
        assert 0.0 < small.confidence < large.confidence <= 1.0

    def test_no_skill_or_no_evidence_means_no_prediction(self):
        assert self._model(_coin(40), 40).predict(23 * 60, "weekday") is None
        assert self._model(_evenings(5), 5).predict(23 * 60, "weekday") is None


class TestRegistryAndSafety:
    def test_the_proof_predictor_is_registered_with_its_floors(self):
        (p,) = predictors.REGISTRY
        assert p.key == "switch_next_change"
        assert (p.min_train_days, p.min_test_slots, p.min_changes) == (10, 72, 10)

    def test_the_module_cannot_reach_a_device(self):
        import inspect

        source = inspect.getsource(predictors)
        for forbidden in (
            "device_control",
            "control_iot_device",
            "get_producer",
            "requests",
            "pymysql",
        ):
            assert forbidden not in source


class TestLake:
    def _lake(self, tmp_path, user_type="resident"):
        con = duckdb.connect()

        def put(path, select):
            path.parent.mkdir(parents=True)
            con.execute(f"COPY ({select}) TO '{path}' (FORMAT PARQUET)")

        put(
            tmp_path / "silver" / "presence_intervals" / "part-0.parquet",
            f"SELECT 1 AS user_id, '{user_type}' AS user_type, TIMESTAMP '2026-10-14 08:00:00' "
            "AS start_utc, TIMESTAMP '2026-10-14 10:00:00' AS end_utc, 90 AS sightings",
        )
        put(
            tmp_path / "gold" / "presence_grid" / "part-0.parquet",
            "SELECT 1 AS user_id, 'a' AS username, DATE '2026-10-14' AS date_local, 8 AS "
            "hour_local, 2 AS dow_local, 60 AS minutes_home, true AS observed, "
            "TIMESTAMP '2026-10-14 08:00:00' AS bucket_utc",
        )
        put(
            tmp_path / "bronze" / "ha_state_history" / "date=2026-10-14" / "part-0.parquet",
            "SELECT * FROM (VALUES ('switch.lamp', 'switch', 'off', TIMESTAMP '2026-10-14 07:00')"
            ", ('switch.lamp', 'switch', 'on', TIMESTAMP '2026-10-14 13:00:00')"
            ") t(entity_id, domain, state, last_changed)",
        )
        return str(tmp_path)

    def test_a_resident_is_home_until_the_live_lag_after_the_last_sighting(self, tmp_path):
        home = predictors.resident_home(self._lake(tmp_path))
        at = datetime(2026, 10, 14, 10)
        assert home(at) and home(at + timedelta(minutes=31))
        assert not home(at + timedelta(minutes=32)) and not home(at - timedelta(hours=3))

    def test_the_lakes_slots_are_conditioned_on_presence(self, tmp_path):
        rows = predictors.load_slots(self._lake(tmp_path), UTC)["switch.lamp"]
        assert {r.at.hour: r.status for r in rows} == {
            7: "away", 8: "ok", 9: "ok", 10: "ok", 11: "away", 12: "away"
        }  # fmt: skip

    def test_a_guest_alone_or_no_presence_history_is_no_evidence(self, tmp_path):
        assert predictors.load_slots(self._lake(tmp_path, "guest"), UTC) == {}

    def test_no_lake_is_an_empty_result_not_an_error(self, tmp_path):
        assert predictors.evaluate_lake(tmp_path) == {}
