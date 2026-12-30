"""Tests for the learners that replace the legacy baselines (device rhythm, household day) and the
shadow runner that compares them with the legacy rules (sa/shadow.py)."""

import random
from datetime import date, datetime, timedelta
from unittest.mock import MagicMock


from services.service_sa.sa import shadow
from services.service_sa.sa.learners import device_rhythm, household_day, rates, scalar

REF = date(2026, 10, 9)  # a Friday


def _rows(days, online_when):
    """(date, hour, dow, minutes_online, observed) rows for `days` days ending at REF."""
    rows, d = [], REF - timedelta(days=days - 1)
    while d <= REF:
        for h in range(24):
            rows.append((d, h, d.weekday(), 60.0 if online_when(d, h) else 0.0, True))
        d += timedelta(days=1)
    return rows


def _sessions(days, minutes_fn):
    out, d = [], REF - timedelta(days=days - 1)
    while d <= REF:
        out.append((d, minutes_fn(d), datetime.combine(d, datetime.min.time())))
        d += timedelta(days=1)
    return out


class TestDeviceRhythm:
    def _profile(self):
        rows = _rows(40, lambda d, h: 8 <= h < 22)
        # on 08:00-22:00 local (UTC-4), so each session ends 02:00 UTC the next day
        sessions = [
            (
                d,
                840.0 + (d.day % 5) * 10,
                datetime.combine(d, datetime.min.time()) + timedelta(hours=26),
            )
            for d in (REF - timedelta(days=i) for i in range(39, -1, -1))
        ]
        return device_rhythm.DeviceRhythmLearner().fit_device(7, "Lamp", rows, sessions, REF, None)

    def _camera_profile(self, gaps_minutes):
        """An always-on device whose sessions are separated by the given offline gaps (minutes),
        oldest first, each session an hour long; the newest ends at REF 12:00 UTC."""
        end = datetime.combine(REF, datetime.min.time()) + timedelta(hours=12)
        sessions = []
        for gap in reversed(gaps_minutes + [0]):
            sessions.append((end.date(), 60.0, end))
            end = end - timedelta(minutes=60 + gap)
        sessions.reverse()
        rows = _rows(40, lambda d, h: True)
        return device_rhythm.DeviceRhythmLearner().fit_device(9, "C200", rows, sessions, REF, None)

    def _camera_profile_for_shadow(self):
        return self._camera_profile([10, 20, 30, 15, 25, 20, 10, 30, 15, 20, 25])

    def test_the_profile_learns_the_longest_ordinary_offline_stretch(self):
        profile = self._camera_profile([10, 20, 30, 15, 25, 20, 10, 30, 15, 20, 500])
        assert profile is not None
        assert profile.params["offline_gap_minutes"] is not None

    def test_health_fires_past_the_floor_for_a_device_that_barely_drops(self):
        profile = self._camera_profile([10, 20, 30, 15, 25, 20, 10, 30, 15, 20, 25])
        learner, now = device_rhythm.DeviceRhythmLearner(), datetime(2026, 10, 10, 7, 0)
        local = datetime(2026, 10, 10, 3, 0)

        assert (
            learner.score_health(profile, {"offline_minutes": 90, "local_dt": local}, now) is None
        )
        inf = learner.score_health(profile, {"offline_minutes": 130, "local_dt": local}, now)
        assert inf.signal == device_rhythm.SIGNAL_HEALTH
        assert inf.expected["threshold_minutes"] == device_rhythm.HEALTH_FLOOR_MINUTES

    def test_health_waits_longer_for_a_device_that_ordinarily_sleeps_long(self):
        # nightly eight-hour sleeps: 'much longer than it sleeps' is 1.5 x that, not two hours
        profile = self._camera_profile([480] * 11)
        learner, now = device_rhythm.DeviceRhythmLearner(), datetime(2026, 10, 10, 7, 0)
        local = datetime(2026, 10, 10, 3, 0)

        assert (
            learner.score_health(profile, {"offline_minutes": 600, "local_dt": local}, now) is None
        )
        inf = learner.score_health(profile, {"offline_minutes": 800, "local_dt": local}, now)
        assert inf is not None and inf.expected["threshold_minutes"] == 720.0

    def test_health_ignores_a_device_that_is_online(self):
        profile = self._camera_profile([480] * 11)
        learner = device_rhythm.DeviceRhythmLearner()
        local = datetime(2026, 10, 10, 3, 0)
        assert (
            learner.score_health(
                profile, {"offline_minutes": None, "local_dt": local}, datetime(2026, 10, 10, 7)
            )
            is None
        )

    def _school_break_profile(self):
        """Out 09-15 on weekdays for months, then home on weekdays for the last 10 days (a break);
        weekends never changed."""

        def online(d, h):
            if d.weekday() < 5 and 9 <= h < 15 and d < REF - timedelta(days=9):
                return False
            return 7 <= h < 23

        rows = _rows(90, online)
        sessions = [
            (
                d,
                900.0 + (d.day % 5) * 10,
                datetime.combine(d, datetime.min.time()) + timedelta(hours=27),
            )
            for d in (REF - timedelta(days=i) for i in range(89, -1, -1))
        ]
        return device_rhythm.DeviceRhythmLearner().fit_device(7, "Phone", rows, sessions, REF, None)

    def test_a_weekday_change_does_not_lower_the_weekend_stability(self):
        profile = self._school_break_profile()
        by_type = profile.params["stability_daytype"]
        assert by_type["offday"] > 0.95
        assert by_type["weekday"] < 0.6
        # the pooled number is dragged down by the weekday change; that is the bug this fixes
        assert profile.stability < by_type["offday"]

    def test_availability_confidence_uses_the_stability_of_that_days_own_kind(self):
        profile, learner = self._school_break_profile(), device_rhythm.DeviceRhythmLearner()
        now = datetime(2026, 10, 14, 7, 0)

        def flag(local_dt):
            return learner.score(
                profile, {"online": True, "offline_minutes": None, "local_dt": local_dt}, now
            )

        weekday, weekend = flag(datetime(2026, 10, 13, 3, 0)), flag(datetime(2026, 10, 10, 3, 0))
        assert weekday is not None and weekend is not None
        assert (
            weekday.evidence["terms"]["stability"] == profile.params["stability_daytype"]["weekday"]
        )
        assert (
            weekend.evidence["terms"]["stability"] == profile.params["stability_daytype"]["offday"]
        )
        assert weekend.confidence > weekday.confidence

    def test_a_profile_fitted_before_daytype_stability_falls_back_to_the_pooled_number(self):
        profile, learner = self._school_break_profile(), device_rhythm.DeviceRhythmLearner()
        del profile.params["stability_daytype"]
        inf = learner.score(
            profile,
            {"online": True, "offline_minutes": None, "local_dt": datetime(2026, 10, 10, 3, 0)},
            datetime(2026, 10, 10, 7, 0),
        )
        assert inf.evidence["terms"]["stability"] == profile.stability

    def test_a_device_with_no_recent_sessions_gets_no_profile(self):
        rows = _rows(40, lambda d, h: False)
        assert device_rhythm.DeviceRhythmLearner().fit_device(7, "x", rows, [], REF, None) is None

    def test_on_in_the_small_hours_is_unusual_hour(self):
        profile = self._profile()
        now = datetime(2026, 10, 10, 7, 0)
        inf = device_rhythm.DeviceRhythmLearner().score(
            profile,
            {"online": True, "offline_minutes": None, "local_dt": datetime(2026, 10, 10, 3, 0)},
            now,
        )
        assert inf is not None and inf.signal == "device.online"
        assert inf.expected["p_online"] < 0.15 and inf.surprise >= 3

    def test_off_when_normally_on_is_expected_absent_but_only_after_an_hour(self):
        profile, learner = self._profile(), device_rhythm.DeviceRhythmLearner()
        local = datetime(2026, 10, 10, 14, 0)
        now = datetime(2026, 10, 10, 18, 0)
        assert (
            learner.score(profile, {"online": False, "offline_minutes": 20, "local_dt": local}, now)
            is None
        )
        inf = learner.score(
            profile, {"online": False, "offline_minutes": 90, "local_dt": local}, now
        )
        assert inf.observed["state"] == "offline"

    def test_the_minimum_offline_time_is_learned_from_the_devices_own_flickers(self):
        """A PC that naps for ~3 h on most afternoons is only worth a card when it is off longer."""

        rows = _rows(60, lambda d, h: 8 <= h < 22)
        sessions = []
        for i in range(40):
            day = REF - timedelta(days=i)
            # on 09:00-12:00, off 12:00-15:00 (the flicker), on 15:00-21:00, local = UTC-4
            for start_h, end_h in ((13, 16), (19, 25)):
                begin = datetime(day.year, day.month, day.day) + timedelta(hours=start_h)
                sessions.append(
                    (day, (end_h - start_h) * 60.0, begin + timedelta(hours=end_h - start_h))
                )
        learner = device_rhythm.DeviceRhythmLearner()
        profile = learner.fit_device(7, "PC", rows, sessions, REF, None)

        flicker = profile.params["offline_flicker_minutes"]
        assert flicker is not None and 150 <= flicker <= 210
        local, now = datetime(2026, 10, 10, 14, 0), datetime(2026, 10, 10, 18, 0)
        short = {"online": False, "offline_minutes": 90, "local_dt": local}
        long_ = {"online": False, "offline_minutes": flicker + 60, "local_dt": local}
        assert learner.score(profile, short, now) is None
        assert learner.score(profile, long_, now) is not None

    def test_too_few_flickers_leave_the_fixed_minimum_in_place(self):
        profile = self._profile()  # one session a day: nothing starts an unexpected gap

        assert profile.params["offline_flicker_minutes"] is None

    def test_a_device_offline_for_days_or_retired_is_not_late(self):
        profile, learner = self._profile(), device_rhythm.DeviceRhythmLearner()
        local, now = datetime(2026, 10, 10, 14, 0), datetime(2026, 10, 10, 18, 0)
        state = {"online": False, "offline_minutes": 5 * 24 * 60, "local_dt": local}
        assert learner.score(profile, state, now) is None
        rows = _rows(40, lambda d, h: 8 <= h < 22)
        old = [(d, m, end - timedelta(days=30)) for d, m, end in _sessions(40, lambda d: 840)]
        assert learner.fit_device(7, "Old", rows, old, REF, None) is None

    def test_normal_state_is_quiet(self):
        profile = self._profile()
        inf = device_rhythm.DeviceRhythmLearner().score(
            profile,
            {"online": True, "offline_minutes": None, "local_dt": datetime(2026, 10, 10, 14, 0)},
            datetime(2026, 10, 10, 18, 0),
        )
        assert inf is None

    def test_a_session_far_longer_than_any_past_one_fires(self):
        profile, learner = self._profile(), device_rhythm.DeviceRhythmLearner()
        now = datetime(2026, 10, 10, 18, 0)
        local = datetime(2026, 10, 10, 14, 0)
        assert learner.score_duration(profile, {"minutes_on": 850, "local_dt": local}, now) is None
        inf = learner.score_duration(profile, {"minutes_on": 3000, "local_dt": local}, now)
        assert inf is not None and inf.observed["minutes_on"] == 3000 and inf.probability < 0.02

    def test_hours_with_no_session_load_as_zero_minutes_online(self, tmp_path):
        """2026-10-31: the hourly SQL's LEAST/GREATEST skipped the LEFT JOIN's NULLs, so every hour
        without a session loaded as a full hour online and every device's profile came out ~96%
        available at every hour of every day. Runs the real query against real parquet files."""
        import duckdb

        silver_dir, gold_dir = tmp_path / "silver/device_sessions", tmp_path / "gold/presence_grid"
        silver_dir.mkdir(parents=True)
        gold_dir.mkdir(parents=True)
        con = duckdb.connect()
        con.execute(
            f"""COPY (SELECT 7 AS device_id, 'Laptop' AS name,
                        TIMESTAMP '2026-10-23 12:30:00' AS start_utc,
                        TIMESTAMP '2026-10-23 20:00:00' AS end_utc,
                        TIMESTAMP '2026-10-23 08:30:00' AS start_local)
                TO '{silver_dir}/part-0.parquet' (FORMAT PARQUET)"""
        )
        con.execute(
            f"""COPY (SELECT unnest(generate_series(TIMESTAMP '2026-10-23 00:00:00',
                                                    TIMESTAMP '2026-10-25 23:00:00',
                                                    INTERVAL 1 HOUR)) AS bucket_utc,
                        true AS observed)
                TO '{gold_dir}/part-0.parquet' (FORMAT PARQUET)"""
        )
        con.close()

        rows = device_rhythm.load_gold(str(tmp_path), tz="UTC")["rows"][7]
        minutes = {(d.day, h): m for d, h, _dow, m, _ok in rows}

        assert minutes[(23, 12)] == 30  # the session starts at :30
        assert minutes[(23, 15)] == 60  # inside it
        assert minutes[(23, 20)] == 0  # ends on the hour: nothing after
        assert minutes[(24, 3)] == 0 and minutes[(25, 18)] == 0  # the weekend: no session, offline
        assert sum(m for m in minutes.values()) == 450  # exactly 7.5 h online, nowhere else

    def test_survival_is_smoothed_away_from_zero_and_one(self):
        d = [(100.0, 1.0)] * 10
        assert 0 < device_rhythm.survival(d, 10_000) < 0.1
        assert device_rhythm.survival(d, 0) < 1


class TestHouseholdDay:
    def _days(self, n=170, share=lambda d: 0.75, first=lambda d: 230.0, home=None):
        """A long history: an empirical tail cannot be smaller than about 1 / (days + 1), so the
        rule's bar is only reachable with a few months of days, as in production."""
        out, d = [], REF - timedelta(days=n - 1)
        rnd = random.Random(3)
        while d <= REF:
            day = {
                "date": d,
                "devices": 26,
                "device_share": share(d) + rnd.choice([-0.03, 0, 0, 0.03]),
                "first_minute": first(d) + rnd.choice([-10, 0, 10]),
            }
            if home:
                day["home_minutes"] = home(d) + rnd.choice([-60, 0, 60])
            out.append(day)
            d += timedelta(days=1)
        return out

    def _score(self, profile, share, first, home=None):
        state = {
            "device_share": share,
            "first_minute": first,
            "home_minutes": home,
            "local_dt": datetime(
                2026, 10, 13, 18, 0
            ),  # a Tuesday: holidays have few comparable days
        }
        return household_day.HouseholdDayLearner().score(
            profile, state, datetime(2026, 10, 13, 22, 0)
        )

    def test_too_little_history_gives_no_profile(self):
        assert household_day.HouseholdDayLearner().fit_days(self._days(10), REF) is None

    def test_a_normal_day_is_quiet(self):
        profile = household_day.HouseholdDayLearner().fit_days(self._days(), REF)
        assert self._score(profile, 0.75, 230) is None

    def test_a_day_odd_on_both_features_is_a_layer_2_deviation_with_its_parents(self):
        profile = household_day.HouseholdDayLearner().fit_days(self._days(), REF)
        inf = self._score(profile, 0.3, 700)
        assert inf.layer == 2 and inf.signal == "household.day"
        assert {p["feature"] for p in inf.evidence["parents"]} == {"device_share", "first_minute"}
        assert inf.surprise >= profile.params["calibration"]["bar_bits"] and 0 < inf.confidence <= 1

    def test_the_bar_is_learned_from_the_households_own_days(self):
        learner = household_day.HouseholdDayLearner()
        days = self._days()
        profile = learner.fit_days(days, REF)
        calibration = profile.params["calibration"]

        assert calibration["days"] >= household_day.MIN_CALIBRATION_DAYS
        assert calibration["target_rate"] == round(household_day.TARGET_FLAG_RATE, 4)
        weights = {d["date"]: 1.0 for d in days}
        bits = household_day.loo_bits(days, list(profile.params["features"]), weights)
        share = sum(b >= calibration["bar_bits"] for b in bits) / len(bits)
        # about one day in fourteen reaches the bar (ties in a discrete history widen it a little)
        assert 0.02 <= share <= household_day.TARGET_FLAG_RATE + 0.07

    def test_a_different_household_gets_a_different_bar(self):
        steady = household_day.HouseholdDayLearner().fit_days(self._days(), REF)
        erratic = household_day.HouseholdDayLearner().fit_days(
            self._days(share=lambda d: 0.4 + 0.1 * (d.toordinal() % 5)), REF
        )

        assert steady.params["calibration"]["bar_bits"] != erratic.params["calibration"]["bar_bits"]

    def test_with_too_little_history_there_is_no_bar_and_nothing_is_flagged(self):
        profile = household_day.HouseholdDayLearner().fit_days(self._days(25), REF)

        assert profile.params["calibration"]["bar_bits"] is None
        assert self._score(profile, 0.05, 900) is None

    def test_event_streams_are_learned_as_features_when_they_vary_and_have_history(self):
        days = self._days()
        for i, day in enumerate(days):
            day["event:audio/track/play_start"] = float(40 + (i % 7))  # varies
            day["event:info/constant"] = 5.0  # never changes
            if i > len(days) - 10:
                day["event:new/stream/seen"] = float(i % 4)  # only ten days of history
        profile = household_day.HouseholdDayLearner().fit_days(days, REF)

        assert "event:audio/track/play_start" in profile.params["features"]
        assert "event:info/constant" not in profile.params["features"]
        assert "event:new/stream/seen" not in profile.params["features"]

    def test_an_odd_event_count_can_be_what_makes_the_day_unusual(self):
        days = self._days()
        for i, day in enumerate(days):
            day["event:audio/track/play_start"] = float(40 + (i % 7))
        learner = household_day.HouseholdDayLearner()
        profile = learner.fit_days(days, REF)
        state = {
            "device_share": 0.75,
            "first_minute": 230,
            "event:audio/track/play_start": 400.0,
            "local_dt": datetime(2026, 10, 13, 18, 0),
        }
        inf = learner.score(profile, state, datetime(2026, 10, 13, 22, 0))

        assert inf is not None
        assert inf.observed["event:audio/track/play_start"] == 400.0
        assert any("audio track play_start events" in line for line in household_day.explain(inf))

    def test_home_minutes_is_a_third_feature(self):
        learner = household_day.HouseholdDayLearner()
        profile = learner.fit_days(self._days(home=lambda d: 2600.0), REF)

        assert set(profile.params["features"]) == set(household_day.FEATURES)
        assert self._score(profile, 0.75, 230, home=2600) is None  # an ordinary day
        inf = self._score(profile, 0.3, 700, home=900)
        assert {p["feature"] for p in inf.evidence["parents"]} == set(household_day.FEATURES)
        assert inf.observed["home_minutes"] == 900

    def test_a_v1_profile_without_home_minutes_still_scores(self):
        profile = household_day.HouseholdDayLearner().fit_days(self._days(), REF)

        assert "home_minutes" not in profile.params["features"]
        assert self._score(profile, 12, 700, home=900) is not None

    def test_home_minutes_uses_silvers_stay_rule(self):
        t = datetime(2026, 10, 12, 8, 0)
        sightings = {
            1: [t + timedelta(minutes=m) for m in (0, 20, 40, 60)]  # one stay, 60 min
            + [t + timedelta(minutes=300)],  # a lone sighting later: zero length
            2: [t - timedelta(minutes=20), t + timedelta(minutes=20)],  # starts before window
        }
        window = (t, t + timedelta(hours=10))

        assert household_day.home_minutes(sightings, *window) == 60 + 20

    def test_a_gap_longer_than_the_stay_rule_splits_the_stay(self):
        t = datetime(2026, 10, 12, 8, 0)
        sightings = {1: [t, t + timedelta(minutes=30), t + timedelta(minutes=120)]}

        assert household_day.home_minutes(sightings, t, t + timedelta(hours=5)) == 30

    def test_empirical_tail_handles_a_bimodal_feature_a_gaussian_z_cannot(self):
        # First activity: a nightly reconnect at ~231 min on 60 % of days, an earlier phone nap on
        # the rest. 7 minutes is unusual but not 7 sigma from the 231 median.
        samples = [(231.0, 1.0)] * 60 + [(v, 1.0) for v in (5, 36, 70, 83, 87, 131, 140, 150) * 5]

        assert 0.05 < household_day.empirical_p(samples, 7.0) < 0.3
        assert household_day.empirical_p(samples, 231.0) == 1.0
        assert household_day.empirical_p(samples, -1000.0) < 0.05  # beyond all history

    def test_a_short_history_cannot_claim_certainty(self):
        assert household_day.empirical_p([(1.0, 1.0)] * 4, 99.0) >= 1.0 / 5.0

    def test_fisher_combines_mild_evidence(self):
        assert household_day.fisher_p([0.05, 0.05], [1, 1]) < 0.05
        assert household_day.fisher_p([0.5, 0.5], [1, 1]) > 0.5
        # low confidence weights the evidence down
        assert household_day.fisher_p([0.001, 0.001], [0.1, 0.1]) > household_day.fisher_p(
            [0.001, 0.001], [1, 1]
        )


class TestLiveRates:
    STREAM = "event:notification/sender/messaged"

    def _profile(self):
        pts = []
        for i in range(14 * 24):
            t = datetime(2026, 9, 1) + timedelta(hours=i)
            n = 3 if 9 <= t.hour < 17 else 0
            pts.append({"date": t.date(), "hour": t.hour, "n": n + (i % 3 == 0), "t": t})
        return rates.fit_stream(self.STREAM, "hour", pts, date(2026, 9, 14), {})

    def _runner(self, counts):
        cursor = MagicMock()
        cursor.fetchall.return_value = counts
        db = MagicMock()
        db.cursor.return_value = cursor
        persisted = []
        runner = shadow.ShadowRunner(lambda: db, persisted.extend)
        runner.profiles = lambda name: [self._profile()]
        return runner, persisted

    def _frame(self, minute=5):
        from types import SimpleNamespace
        from datetime import timezone

        # 14:05 Toronto on a Tuesday = 18:05 UTC: the hour that just ended is 13:00-14:00 local.
        return SimpleNamespace(
            now=datetime(2026, 10, 13, 18, minute, tzinfo=timezone.utc),
            local_dt=datetime(2026, 10, 13, 14, minute),
        )

    def test_an_unusual_burst_in_the_hour_that_just_ended_is_flagged_and_persisted(self):
        runner, persisted = self._runner([("notification", "sender", "messaged", 40)])

        found = runner.live_rates(self._frame())

        assert len(found) == 1 and persisted == found
        assert found[0].observed["direction"] == "high"
        assert found[0].window_start == datetime(2026, 10, 13, 17, 0)  # 13:00 local, UTC

    def test_a_normal_hour_is_quiet_and_a_missing_stream_counts_as_zero(self):
        runner, persisted = self._runner([("notification", "sender", "messaged", 3)])

        assert runner.live_rates(self._frame()) == [] and persisted == []

    def test_each_hour_is_scored_once_and_not_before_the_events_have_landed(self):
        runner, _ = self._runner([("notification", "sender", "messaged", 40)])

        assert runner.live_rates(self._frame(minute=1)) == []  # too early
        assert len(runner.live_rates(self._frame(minute=5))) == 1
        assert runner.live_rates(self._frame(minute=20)) == []  # already scored this hour


class TestShadowRunner:
    def _runner(self):
        persisted = []
        return shadow.ShadowRunner(MagicMock(), persisted.extend), persisted

    def test_logs_only_when_the_pair_changes(self, caplog):
        runner, _ = self._runner()
        caplog.set_level("INFO", logger="SALog")
        runner.record("climate_deviation", "quiet", [])
        runner.record("climate_deviation", "quiet", [])
        assert sum("SHADOW" in r.message for r in caplog.records) == 1
        runner.record("climate_deviation", "climate_deviation:", [])
        assert "DIFFER" in caplog.records[-1].message

    def test_findings_are_persisted_and_marked_agree_when_both_fire(self, caplog):
        runner, persisted = self._runner()
        caplog.set_level("INFO", logger="SALog")
        pts = [
            {
                "t": datetime(2026, 9, 1) + timedelta(hours=i),
                "date": (
                    date(2026, 9, 1) + timedelta(hours=i // 24 * 24 // 24)
                    if False
                    else (datetime(2026, 9, 1) + timedelta(hours=i)).date()
                ),
                "hour": (i % 24),
                "value": 20.0 + (i % 5) * 0.1,
                "coverage": 1.0,
            }
            for i in range(24 * 10)
        ]
        profile = scalar.fit_points("s", pts, pts[-1]["date"])
        inf = scalar.ScalarLearner().score(
            profile,
            {
                "value": 40.0,
                "recent": [(lag, (24 - lag) % 24, 20.2) for lag in range(1, 25)],
                "local_dt": datetime(2026, 9, 11, 3, 0),
            },
            datetime(2026, 9, 11, 3, 0),
        )
        assert inf is not None
        runner.record("climate_deviation", "climate_deviation:", [inf])
        assert persisted == [inf] and "AGREE" in caplog.records[-1].message

    def test_an_exception_in_a_comparison_never_escapes(self, caplog):
        runner, _ = self._runner()
        runner.climate = MagicMock(side_effect=RuntimeError("db down"))
        runner.run(MagicMock(), {"climate_deviation": None})
        assert any("SHADOW climate_deviation failed" in r.message for r in caplog.records)

    def test_only_rules_the_engine_ran_are_compared(self):
        runner, _ = self._runner()
        runner.climate = MagicMock(return_value=[])
        runner.run(MagicMock(), {"time": None})
        runner.climate.assert_not_called()

    def _stay_profile(self):
        from sa.learners import stay

        ivs = []
        for i in range(60):
            start = datetime(2026, 10, 8) - timedelta(days=i) + timedelta(hours=13)
            ivs.append((start, start + timedelta(hours=2 + i % 2), 100))
        return stay.StayLearner().fit_user(1, "athos", sorted(ivs), REF, 0.95, 0.8, 1.0)

    def _departure_runner(self, stay_start, user_type="owner", busy_event=None):
        from sa.learners import stay

        runner, _ = self._runner()
        profile = self._stay_profile()
        runner.profiles = lambda name: [profile] if name == stay.NAME else []
        cursor = MagicMock()
        # A phone seen every 30 minutes up to 23:00 UTC; the frame below is 23:30, inside the
        # live offline lag, so the person is still home on this evidence.
        cursor.fetchall.return_value = [
            (stay_start + timedelta(minutes=30 * i),) for i in range(21)
        ]
        cursor.fetchone.return_value = busy_event
        runner._connect = lambda: MagicMock(cursor=lambda: cursor)
        frame = MagicMock()
        frame.person_presence = [
            {"user_id": 1, "home": True, "user_type": user_type, "last_online": None}
        ]
        frame.local_dt = datetime(2026, 10, 9, 20, 0)
        frame.now = datetime(2026, 10, 9, 23, 30)  # 19:30 local; the stay began at 09:00 local
        return runner, frame

    def test_departure_flags_a_resident_whose_stay_is_far_longer_than_usual(self):
        runner, frame = self._departure_runner(datetime(2026, 10, 9, 13, 0))

        findings = runner.departure(frame)

        assert findings and findings[0].observed["state"] == "home"
        assert runner._stay_starts["1"] == datetime(2026, 10, 9, 13, 0)

    def test_arrival_before_the_new_sighting_is_logged_does_not_score_the_previous_stay(self):
        """device_history logs the previous last_online, so right after an arrival user.state is
        online while the newest readable sighting is the last stay's. That used to be scored as one
        ~24 h stay (parity check, 2026-11-19: user 9, 11-05 13:45 left, 20:28 back)."""
        from sa.learners import stay

        runner, frame = self._departure_runner(datetime(2026, 10, 9, 13, 0))
        previous = datetime(2026, 10, 8, 13, 0)  # yesterday's stay, last seen 2026-10-09 09:45
        sightings = [(previous + timedelta(minutes=30 * i),) for i in range(40)]
        cursor = MagicMock()
        cursor.fetchall.return_value = sightings
        cursor.fetchone.return_value = None
        runner._connect = lambda: MagicMock(cursor=lambda: cursor)
        runner.profiles = lambda name: [self._stay_profile()] if name == stay.NAME else []
        frame.now = sightings[-1][0] + timedelta(hours=10)  # user.state: home; sighting 10 h old

        assert runner._stay_start(1, frame.now) is None
        assert runner.departure(frame) == []

    def test_the_next_sighting_after_an_arrival_starts_a_fresh_stay(self):
        runner, frame = self._departure_runner(datetime(2026, 10, 9, 13, 0))
        runner.departure(frame)  # caches the old stay (last sighting 23:00)
        arrival = datetime(2026, 10, 10, 6, 0)
        cursor = MagicMock()
        cursor.fetchall.return_value = [(arrival,)]
        runner._connect = lambda: MagicMock(cursor=lambda: cursor)

        assert runner._stay_start(1, arrival + timedelta(minutes=2)) == arrival

    def test_departure_stays_quiet_while_a_calendar_event_covers_the_moment(self):
        runner, frame = self._departure_runner(datetime(2026, 10, 9, 13, 0), busy_event=(1,))

        assert runner.departure(frame) == []

    def test_departure_does_not_look_at_guests(self):
        runner, frame = self._departure_runner(datetime(2026, 10, 9, 13, 0), user_type="guest")

        assert runner.departure(frame) == []

    def test_departure_forgets_the_stay_when_the_person_leaves(self):
        runner, frame = self._departure_runner(datetime(2026, 10, 9, 13, 0))
        runner.departure(frame)
        frame.person_presence[0]["home"] = False

        runner.departure(frame)

        assert runner._stay_starts == {}

    def test_a_walk_longer_than_the_persons_bridge_starts_a_new_live_stay(self):
        from sa.learners import bridge, stay

        runner, frame = self._departure_runner(datetime(2026, 10, 9, 13, 0))
        quiet = bridge.profiles_from_rows([(1, 15, "quiet_phone", 1, 28)])
        stay_profile = self._stay_profile()
        runner.profiles = lambda name: (
            quiet if name == bridge.NAME else [stay_profile] if name == stay.NAME else []
        )
        start = datetime(2026, 10, 9, 13, 0)
        first = MagicMock()
        first.fetchall.return_value = [(start,), (start + timedelta(minutes=5),)]
        first.fetchone.return_value = None
        runner._connect = lambda: MagicMock(cursor=lambda: first)
        runner.departure(frame)
        assert runner._stay_starts["1"] == start
        # 20 minutes unseen, then the phone is back. user.state never flipped to offline.
        back = runner._stay_seen["1"] + timedelta(minutes=20)
        cursor = MagicMock()
        cursor.fetchall.return_value = [(back,), (back + timedelta(minutes=1),)]
        runner._connect = lambda: MagicMock(cursor=lambda: cursor)

        assert runner._stay_start(1, back + timedelta(minutes=2)) == back
        assert runner._stay_starts["1"] == back

    def test_the_same_walk_is_bridged_for_a_phone_that_naps(self):
        from sa.learners import bridge

        runner, frame = self._departure_runner(datetime(2026, 10, 9, 13, 0))
        napper = bridge.profiles_from_rows([(1, 45, "naps", 90, 28)])
        original = runner.profiles
        runner.profiles = lambda name: napper if name == bridge.NAME else original(name)
        start = datetime(2026, 10, 9, 13, 0)
        first = MagicMock()
        first.fetchall.return_value = [(start,), (start + timedelta(minutes=5),)]
        first.fetchone.return_value = None
        runner._connect = lambda: MagicMock(cursor=lambda: first)
        runner.departure(frame)
        back = runner._stay_seen["1"] + timedelta(minutes=20)
        cursor = MagicMock()
        cursor.fetchall.return_value = [(back,)]
        runner._connect = lambda: MagicMock(cursor=lambda: cursor)

        assert runner._stay_start(1, back + timedelta(minutes=2)) == datetime(2026, 10, 9, 13, 0)

    def test_rhythm_ignores_an_offline_row_replaced_by_an_online_row_of_the_same_name(self):
        runner, _ = self._runner()
        profile = TestDeviceRhythm()._profile()
        profile.subject_id = "4"
        runner.profiles = lambda name: [profile]
        now = datetime(2026, 10, 10, 18, 0)
        cursor = MagicMock()
        cursor.fetchall.return_value = [
            (4, "offline", now - timedelta(hours=14), "Phone", None),
            (137, "online", now - timedelta(minutes=1), "Phone", None),
        ]
        runner._connect = lambda: MagicMock(cursor=lambda: cursor)
        frame = MagicMock()
        frame.local_dt, frame.now = datetime(2026, 10, 10, 14, 0), now
        assert runner.rhythm(frame) == []


class TestDeviceHealthShadow:
    """Household hardware (owned by the infrastructure user) gets device_health, not a rhythm."""

    def _runner(self, rows, now):
        runner = shadow.ShadowRunner(MagicMock(), MagicMock())
        profile = TestDeviceRhythm()._camera_profile_for_shadow()
        profile.subject_id = "4"
        runner.profiles = lambda name: [profile]
        cursor = MagicMock()
        cursor.fetchall.return_value = rows
        runner._connect = lambda: MagicMock(cursor=lambda: cursor)
        frame = MagicMock()
        frame.local_dt, frame.now = datetime(2026, 10, 10, 3, 0), now
        return runner, frame

    def test_infrastructure_device_offline_for_long_gets_a_health_finding_and_no_rhythm(self):
        now = datetime(2026, 10, 10, 7, 0)
        rows = [(4, "offline", now - timedelta(hours=6), "C200", "alfr3d")]
        runner, frame = self._runner(rows, now)

        assert [f.signal for f in runner.device_health(frame)] == ["device.offline_long"]
        assert runner.rhythm(frame) == []

    def test_a_health_finding_has_no_probability_and_its_comparison_is_still_saved(self):
        now = datetime(2026, 10, 10, 7, 0)
        rows = [(4, "offline", now - timedelta(hours=6), "C200", "alfr3d")]
        runner, frame = self._runner(rows, now)
        runner._save_comparison = MagicMock()
        findings = runner.device_health(frame)

        runner.record("device_health", "quiet", findings)

        assert findings[0].probability is None
        saved = runner._save_comparison.call_args.args
        assert saved[:3] == ("device_health", "DIFFER", "quiet")
        assert "p=" not in saved[3] and "conf=" in saved[3]

    def test_a_residents_device_is_not_a_health_finding(self):
        now = datetime(2026, 10, 10, 7, 0)
        rows = [(4, "offline", now - timedelta(hours=6), "Laptop", "athos")]
        runner, frame = self._runner(rows, now)

        assert runner.device_health(frame) == []

    def test_an_online_infrastructure_device_is_not_a_health_finding(self):
        now = datetime(2026, 10, 10, 7, 0)
        rows = [(4, "online", now - timedelta(minutes=1), "C200", "alfr3d")]
        runner, frame = self._runner(rows, now)

        assert runner.device_health(frame) == []


class TestHouseholdDayAsRule:
    def _rows(self, share, first, home=None):
        learner = household_day.HouseholdDayLearner()
        days = TestHouseholdDay()._days(home=(lambda d: 2600.0) if home is not None else None)
        profile = learner.fit_days(days, REF)
        state = {
            "device_share": share,
            "first_minute": first,
            "home_minutes": home,
            "local_dt": datetime(2026, 10, 13, 18, 0),
        }
        return learner.score_features(profile, state, datetime(2026, 10, 13, 22, 0))

    def test_features_are_layer_one_state_rows_each_in_its_own_family(self):
        from services.service_sa.sa import layer2

        rows = self._rows(0.75, 230)  # an unremarkable day still yields rows

        assert {r.evidence["feature"] for r in rows} == {"device_share", "first_minute"}
        assert all(r.layer == 1 and r.kind == "state" and 0 < r.probability <= 1 for r in rows)
        assert len({layer2.family_of(r) for r in rows}) == 2

    def test_the_rule_flags_two_odd_features_and_matches_the_learner(self):
        from services.service_sa.sa import layer2

        rows = self._rows(0.3, 700)
        out = layer2.run_rules([household_day.RULE], rows, {}, datetime(2026, 10, 12, 22, 0))

        assert len(out) == 1 and out[0].layer == 2 and out[0].signal == "household.day"
        assert out[0].surprise >= rows[0].context["bar_bits"]
        assert out[0].observed == {"device_share": 0.3, "first_minute": 700}

    def test_a_normal_day_is_quiet_and_so_is_any_day_without_a_learned_bar(self):
        import copy

        from services.service_sa.sa import layer2

        now = datetime(2026, 10, 12, 22, 0)
        assert layer2.run_rules([household_day.RULE], self._rows(0.75, 230), {}, now) == []
        odd = copy.deepcopy(self._rows(0.3, 700))
        for row in odd:
            row.context["bar_bits"] = None
        assert layer2.run_rules([household_day.RULE], odd, {}, now) == []

    def test_every_row_fits_the_sa_inferences_columns(self):
        """Regression: subject_type 'household_feature' (17 chars) overflowed VARCHAR(16), so
        every household row failed to persist in production and the verdict never ran."""
        from services.service_sa.sa import layer2

        rows = self._rows(0.3, 700)
        out = layer2.run_rules([household_day.RULE], rows, {}, datetime(2026, 10, 12, 22, 0))

        for inference in [*rows, *out]:
            assert len(inference.subject_type) <= 16 and len(inference.signal) <= 48
            assert len(inference.subject_id) <= 64 and len(inference.learner) <= 48
            assert len(inference.learner_version) <= 16

    def test_the_live_day_is_measured_by_sightings_and_identities_like_the_fitted_days(self):
        """Regression: the live count used raw history rows (every state change writes one), so
        78 'devices' were scored against a profile of ~21 and every evening looked unusual."""
        tests = TestHouseholdDay()
        profile = household_day.HouseholdDayLearner().fit_days(tests._days(), REF)
        cursor = MagicMock()
        cursor.fetchone.side_effect = [(26, datetime(2026, 10, 12, 7, 50)), (30,)]
        cursor.fetchall.return_value = []
        persisted = []
        runner = shadow.ShadowRunner(lambda: MagicMock(cursor=lambda: cursor), persisted.extend)
        runner.profiles = lambda name: [profile]
        frame = MagicMock()
        frame.now = datetime(2026, 10, 12, 22, 5)
        frame.local_dt = datetime(2026, 10, 12, 18, 5)
        frame.person_presence = [
            {"user_id": 1, "user_type": "owner"},
            {"user_id": 9, "user_type": "guest"},
        ]

        rows = runner.household(frame)

        sql, params = cursor.execute.call_args_list[0].args
        assert "last_online AS ts" in sql and "CONCAT('p', user_id" in sql
        assert 1 in params and 9 in params  # every person's rows merge by name, not just residents
        inventory_sql = cursor.execute.call_args_list[1].args[0]
        assert "COUNT(DISTINCT CASE WHEN user_id IN" in inventory_sql
        by_feature = {r.evidence["feature"]: r for r in rows}
        assert by_feature["device_share"].observed["value"] == round(26 / 30, 2)
        assert by_feature["first_minute"].observed["value"] == 230.0

    def test_household_rows_are_refreshed_before_each_persist(self):
        """Regression: cached rows were re-persisted with their creation time, so layer 2 (which
        reads rows refreshed in the last five minutes) stopped seeing them after five minutes."""
        persisted = []
        runner = shadow.ShadowRunner(MagicMock(), persisted.extend)
        rows = self._rows(0.3, 700)
        stale = datetime(2026, 1, 1)
        for row in rows:
            row.computed_at = stale
        runner.household = lambda frame: rows

        runner.household_features(MagicMock())

        assert persisted == rows and all(r.computed_at > stale for r in rows)

    def test_after_the_cutover_the_rule_has_no_legacy_card_to_compare_with(self):
        assert not hasattr(household_day.RULE, "legacy_rule")

    def test_the_card_explains_only_the_features_that_were_off(self):
        from services.service_sa.sa import layer2

        rows = self._rows(0.3, 700)
        now = datetime(2026, 10, 12, 22, 0)
        out = layer2.run_rules([household_day.RULE], rows, {}, now)[0]

        lines = household_day.explain(out)

        assert any(line.startswith("30% of the household's devices") for line in lines)
        assert any(line.startswith("first device online at 11:40") for line in lines)
        assert len(lines) == 2 and all("typically" in line for line in lines)


class TestShadowComparisonIsKept:
    """The comparison outlives the container log (sa_shadow_comparison, migration 048)."""

    def _runner(self):
        cursor = MagicMock()
        db = MagicMock()
        db.cursor.return_value = cursor
        return shadow.ShadowRunner(lambda: db, lambda inferences: None), cursor

    def _rows(self, cursor):
        return [
            c.args[1] for c in cursor.execute.call_args_list if "sa_shadow_comparison" in c.args[0]
        ]

    def test_a_change_of_outcome_is_saved_once(self):
        runner, cursor = self._runner()

        runner.record("climate_deviation", "quiet", [])
        runner.record("climate_deviation", "quiet", [])

        rows = self._rows(cursor)
        assert len(rows) == 1
        assert rows[0][0] == "climate_deviation"
        assert rows[0][2:] == ("AGREE", "quiet", "quiet", 0)

    def test_a_disagreement_is_saved_as_differ(self):
        runner, cursor = self._runner()
        finding = MagicMock(probability=0.01, confidence=0.5, expected={}, observed={})
        finding.evidence = {"series": "x"}

        runner.record("climate_deviation", "quiet", [finding])

        assert self._rows(cursor)[0][2] == "DIFFER"
        assert self._rows(cursor)[0][5] == 1

    def test_a_failed_save_does_not_break_the_cycle(self):
        runner, cursor = self._runner()
        cursor.execute.side_effect = RuntimeError("table missing")

        runner.record("climate_deviation", "quiet", [])
