"""The shadow replay of layer-3 proposals (sa/proposal_shadow.py): what the proof predictor would
have proposed, labelled against what the household did, with the base rate beside it. It must
fit only on days before the one it judges, stay silent for an irregular lamp or one the executor
runs, and never be able to reach a device."""

import inspect
import random
from datetime import datetime, timedelta

from services.service_sa.sa import predictors, proposal_shadow, proposals

UTC = "UTC"
D0 = datetime(2026, 10, 14)


def _lamp(days, skip_last=False, seed=3):
    """A lamp that comes on a little after 17:00 and goes off a little after 23:00 every day."""
    rng = random.Random(seed)
    out = [(D0, "off")]
    for d in range(days):
        if skip_last and d == days - 1:
            continue  # the routine breaks on the last day: the lamp never comes on
        day = D0 + timedelta(days=d)
        out.append((day + timedelta(hours=17, minutes=rng.randint(5, 25)), "on"))
        out.append((day + timedelta(hours=23, minutes=rng.randint(5, 25)), "off"))
    return out


def _replay(transitions, history_days, days=7, end=None, **kw):
    end = end or D0 + timedelta(days=history_days)
    rows = predictors.slots(transitions, end, UTC, **kw)
    return proposal_shadow.replay_switch("switch.lamp", rows, end, UTC, days)


class TestShadowReplay:
    def test_a_regular_lamp_gets_proposals_that_the_household_acts_on(self):
        got = _replay(_lamp(30), 30)
        assert got["status"] == "replayed"
        evidence = got["evidence"]
        assert evidence["proposals"] == 14 and evidence["acted_on"] == 14  # on and off, 7 days
        assert evidence["acted_on_alfr3d"] == 0  # nothing here was done by Alfr3d

    def test_weekends_get_proposals_too(self):
        got = _replay(_lamp(40), 40, days=14)
        assert {p["day_kind"] for p in got["proposed"]} == {"weekday", "offday"}

    def test_the_proposal_is_made_in_the_hour_before_the_change(self):
        got = _replay(_lamp(30), 30)
        when = {(p["action"], p["local"].split()[1]) for p in got["proposed"]}
        assert when == {("switch_on", "16:30"), ("switch_off", "22:30")}

    def test_the_base_rate_is_reported_beside_it(self):
        base = _replay(_lamp(30), 30)["baseline"]["switch_on"]
        assert base["half_hours"] > 0 and 0 < base["rate"] < 0.2  # most half hours see no change

    def test_an_irregular_lamp_gets_no_proposals(self):
        rng = random.Random(9)
        tr, state = [], "off"
        for h in range(30 * 24):
            if rng.random() < 0.3:
                state = "on" if state == "off" else "off"
                tr.append((D0 + timedelta(hours=h, minutes=rng.randint(0, 59)), state))
        got = _replay(tr, 30)
        assert got["status"] == "no_proposals" and got["evidence"]["proposals"] == 0

    def test_too_little_history_is_silent(self):
        got = _replay(_lamp(6), 6)
        assert got["status"] == "no_proposals"
        assert got["recommendation"]["recommend"] is False

    def test_it_judges_a_day_only_from_the_days_before_it(self):
        # the lamp never comes on during the last day: a proposal for that day (made from the
        # earlier days) must be labelled ignored, not spared by looking at the day itself
        got = _replay(_lamp(30, skip_last=True), 30)
        day = (D0 + timedelta(days=29)).date().isoformat()
        last = [p for p in got["proposed"] if p["local"].startswith(day)]
        assert last and all(p["label"] == "ignored" for p in last)

    def test_nothing_is_proposed_to_an_empty_house(self):
        gone = D0 + timedelta(days=28)
        tr = [e for e in _lamp(30) if e[0] < gone]
        got = _replay(tr, 30, home=lambda at: at < gone)
        assert got["proposed"] and all(p["at"] < gone.isoformat() for p in got["proposed"])

    def test_a_lamp_a_routine_runs_does_not_produce_proposals(self):
        tr = _lamp(30)
        got = _replay(tr, 30, automated=[(t - timedelta(seconds=2), s) for t, s in tr])
        assert got["status"] == "no_proposals"

    def test_a_routine_that_got_there_first_is_not_the_household_agreeing(self):
        tr = _lamp(30)
        cut = D0 + timedelta(days=26)  # a new routine takes over the switching on
        own = [(t - timedelta(seconds=2), s) for t, s in tr if s == "on" and t >= cut]
        got = _replay(tr, 30, automated=own)
        late = [p for p in got["proposed"] if p["at"] >= cut.isoformat()]
        assert {p["cause"] for p in late if p["action"] == "switch_on"} == {"alfr3d"}
        assert got["evidence"]["acted_on_alfr3d"] == 4

    def test_a_proposal_whose_outcome_is_not_knowable_yet_is_not_counted(self):
        end = D0 + timedelta(days=29, hours=17)  # the last evening is still under way
        got = _replay(_lamp(30), 30, end=end)
        assert all(datetime.fromisoformat(p["at"]) + timedelta(hours=1) <= end
                   for p in got["proposed"])  # fmt: skip
        assert "pending" not in {p["label"] for p in got["proposed"]}

    def test_the_recommendation_is_the_real_one_from_the_contract(self):
        got = _replay(_lamp(30), 30)
        assert got["recommendation"] == proposals.recommend(got["evidence"])

    def test_the_bar_to_propose_is_the_bar_a_promotion_is_judged_by(self):
        default = inspect.signature(proposals.recommend).parameters["min_acceptance"].default
        assert proposal_shadow.PROPOSE_AT == default

    def test_an_empty_lake_is_an_empty_report(self, tmp_path):
        got = proposal_shadow.replay_lake(str(tmp_path))
        assert got["switches"] == [] and got["total"]["proposals"] == 0


class TestItCannotAct:
    def test_the_module_cannot_reach_a_device_or_a_network(self):
        source = inspect.getsource(proposal_shadow)
        for forbidden in (
            "device_control",
            "control_iot_device",
            "ha_control_device",
            "get_producer",
            "requests",
            "pymysql",
            "subprocess",
            "def execute",
        ):
            assert forbidden not in source
