"""Predictor registry (Layer 3 2/4, Phase 6b; todo/sa/todo_l3_outcomes_predictors.md).

Layer 3 anticipates: what happens next, what would help. A predictor is declared once, here, and
says what it predicts, from which history, and what evidence it needs before it may speak. It uses
conditional frequency counts (no black box), is validated on a time-ordered held-out block, carries
a probability, a confidence from the shared layer-1 contract (`sa/confidence.py`) and a `because`
list, and is scored on how often it was right. Below its floors it says "insufficient evidence"
and nothing else.

**Nothing here acts.** A prediction is data. No card is made from it, nothing reads it yet, and no
device command is issued: layer 3's executor is a later phase behind the owner's approval, and this
module has no import that could reach a device.

One proof predictor ships, `switch_next_change`: someone is home and this switch is on (or off)
right now; will the household change it within the next hour? It replaced `switch_usual_state`
(2026-12-28), which asked "is it usually on at this hour" and so could not see the moment a habit
happens, counted an empty house as the household's choice, learned Alfr3d's own Sunset routine back
as if it were a habit, and ranked holidays as working days.

What counts as evidence, per half-hour slot (`slots`):

- `ok`: the state was known and a resident was home. Either the household changed the switch inside
  the window or it did not; both teach.
- `automated`: the change was made by a routine, the system or Alfr3d's own autonomy. Something
  already acts at that time, so it says nothing about the household and is not trained on.
- `away`: no resident was home. A lamp left alone in an empty house is not a decision.
- `unknown`: Home Assistant did not know the state at the slot or lost it inside the window.

A wall switch or a Home Assistant automation leaves no command, so it counts as the household; state
history alone cannot tell those two apart.
"""

import bisect
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sa import confidence as confidence_contract
from sa import outcomes
from sa.learners import household_day, presence
from sa.sqlutil import sql_str

SLOT_MINUTES = 30
# Floors: below them the predictor reports "insufficient evidence" instead of a number.
MIN_TRAIN_DAYS = 10
MIN_TEST_SLOTS = 72
MIN_CHANGES = 10  # separate household changes; one change fills several overlapping slots
# A predictor must beat "always the usual rate" by a real margin on the held-out block, not by
# rounding noise: the same reasoning as the covariate engine's 10 % gain bar. It is a gate only:
# skill says whether to speak, and is not multiplied into the confidence.
MIN_SKILL = 0.10
TRAIN_FRACTION = 0.7
PRIOR_FRACTION = 0.4  # the earlier block that stability is measured against starts here
MIN_PRIOR_DAYS = 7
# A cell (slot x day kind) with this few comparable days borrows heavily from its parent.
PRIOR_WEIGHT = 2.0
# Confidence terms (sa/confidence.py): every one is required, none defaults to 1.0.
SOURCE_QUALITY = 0.8  # HA keeps true state changes (sub-second last_changed, assumed, not proven)
STABILITY_UNKNOWN = presence.STABILITY_UNKNOWN
WEEKDAY, OFFDAY = "weekday", "offday"
ON, OFF = "on", "off"
ACTION_FOR_STATE = {OFF: "switch_on", ON: "switch_off"}
TARGET_STATE = {"switch_on": ON, "switch_off": OFF}
OK, AUTOMATED, AWAY, UNKNOWN = "ok", "automated", "away", "unknown"
AUTOMATION_MATCH_SECONDS = 120  # a state change this soon after a matching command was its effect


@dataclass(frozen=True)
class Predictor:
    key: str
    description: str
    predicts: str  # what the probability is the probability OF
    history: str  # where the training signal comes from
    min_train_days: int = MIN_TRAIN_DAYS
    min_test_slots: int = MIN_TEST_SLOTS
    min_changes: int = MIN_CHANGES


REGISTRY = (
    Predictor(
        key="switch_next_change",
        description="With someone home, will the household switch this on (off) within the hour?",
        predicts="the household changes the switch's state within the next 60 minutes",
        history="Home Assistant state history of the switch, without changes a routine, the system "
        "or Alfr3d made, while a resident was home",
    ),
)


@dataclass(frozen=True)
class Slot:
    """One moment the question could be asked, and how it turned out."""

    at: datetime  # naive UTC
    day: date  # local
    slot: int  # minutes after local midnight
    kind: str
    action: str  # the change still possible from the state at `at`; None when that is unknown
    status: str
    changed_at: datetime = None  # when the change came, inside the window


@dataclass
class Prediction:
    predictor: str
    subject: str
    action: str
    slot: int
    day_kind: str
    probability: float
    confidence: float
    because: list
    n_days: int


def window_of(action):
    return timedelta(minutes=outcomes.ACTION_TYPES[action].window_minutes)


def day_kind(local_date):
    """Weekends and Ontario statutory holidays are one kind, as for every other learner."""
    return OFFDAY if presence.is_offday(local_date) else WEEKDAY


def slot_label(slot):
    return f"{slot // 60:02d}:{slot % 60:02d}"


def _collapse(transitions):
    """[(time, 'on'|'off'|None)] in time order without repeats; None is a state HA did not know."""
    out = []
    for at, state in sorted(transitions, key=lambda e: e[0]):
        state = state if state in (ON, OFF) else None
        if not out or out[-1][1] != state:
            out.append((at, state))
    return out


def slots(transitions, end, zone, automated=(), home=None):
    """[Slot] for one switch, one per half hour from its first known state until the last moment
    whose window has closed by `end` (naive UTC).

    `transitions`: [(time, state)] in naive UTC, any order. `automated`: [(time, 'on'|'off')] of the
    commands that were not the household's. `home`: a function of a naive UTC time, True when a
    resident is home; None does not condition on presence."""
    events = _collapse(transitions)
    while events and events[0][1] is None:
        events.pop(0)
    if not events:
        return []
    tz = ZoneInfo(zone) if isinstance(zone, str) else zone
    times = [t for t, _ in events]
    own = sorted(automated)
    step = timedelta(minutes=SLOT_MINUTES)
    first = times[0].replace(minute=0, second=0, microsecond=0)
    at = first + step * math.ceil((times[0] - first) / step)
    out = []
    while at <= end:
        i = bisect.bisect_right(times, at)
        state = events[i - 1][1]
        action = ACTION_FOR_STATE.get(state)
        window = window_of(action) if action else step
        if at + window > end:
            break
        status, changed_at = OK, None
        if action is None:
            status = UNKNOWN
        else:
            nxt = events[i] if i < len(events) and times[i] <= at + window else None
            if nxt and nxt[1] is None:
                status = UNKNOWN
            elif nxt:
                changed_at = nxt[0]
                if _was_automated(changed_at, nxt[1], own):
                    status = AUTOMATED
            if home is not None and status != UNKNOWN and not home(at):
                status = AWAY
        local = at.replace(tzinfo=timezone.utc).astimezone(tz)
        out.append(
            Slot(
                at=at,
                day=local.date(),
                slot=local.hour * 60 + local.minute,
                kind=day_kind(local.date()),
                action=action,
                status=status,
                changed_at=changed_at,
            )
        )
        at += step
    return out


def _was_automated(at, state, commands):
    return any(
        s == state and 0 <= (at - t).total_seconds() <= AUTOMATION_MATCH_SECONDS
        for t, s in commands
    )


def _fit(rows):
    """Counts [changed, asked] by (slot, day kind), by slot, and overall."""
    cell, slot, total = defaultdict(lambda: [0, 0]), defaultdict(lambda: [0, 0]), [0, 0]
    for r in rows:
        for counts in (cell[(r.slot, r.kind)], slot[r.slot], total):
            counts[0] += r.changed_at is not None
            counts[1] += 1
    return dict(cell), dict(slot), total


def _p(model, slot, kind):
    """Smoothed P(change): the (slot, day kind) cell pulled toward the slot, pulled toward the
    overall rate, so a cell with few comparable days cannot claim certainty."""
    cell, by_slot, total = model
    overall = total[0] / total[1] if total[1] else 0.0
    s = by_slot.get(slot, [0, 0])
    p_slot = (s[0] + PRIOR_WEIGHT * overall) / (s[1] + PRIOR_WEIGHT)
    c = cell.get((slot, kind), [0, 0])
    return (c[0] + PRIOR_WEIGHT * p_slot) / (c[1] + PRIOR_WEIGHT)


def _block_score(train, test):
    """(brier, baseline brier, skill) of a model fitted on `train`, judged on `test`; the baseline
    always predicts the training rate. Skill is 0.0 when the baseline has no error to reduce."""
    model = _fit(train)
    overall = model[2][0] / model[2][1]
    brier = base = 0.0
    for r in test:
        y = 1.0 if r.changed_at is not None else 0.0
        brier += (y - _p(model, r.slot, r.kind)) ** 2
        base += (y - overall) ** 2
    brier, base = brier / len(test), base / len(test)
    return brier, base, (1.0 - brier / base if base > 0 else 0.0)


def evaluate(rows, action, predictor=REGISTRY[0]):
    """Time-blocked held-out score for one switch and action, as a dict: {"status": "scored" |
    "insufficient_evidence", "reason", "train_days", "test_slots", "changes", "brier",
    "baseline_brier", "skill", "stability"}. Fitted on the first 70 % of days, judged on the rest.

    `stability` is 1.0 while the held-out skill is no worse than the skill one block earlier, and
    falls by as much as the skill fell: a habit that is breaking up lowers it."""
    used = [r for r in rows if r.status == OK and r.action == action]
    days = sorted({r.day for r in used})
    cut = int(len(days) * TRAIN_FRACTION)
    train_days = set(days[:cut])
    train = [r for r in used if r.day in train_days]
    test = [r for r in used if r.day not in train_days]
    changes = len({r.changed_at for r in used if r.changed_at is not None})
    out = {"train_days": len(train_days), "test_slots": len(test), "changes": changes}
    for have, need, what in (
        (len(train_days), predictor.min_train_days, "training days"),
        (len(test), predictor.min_test_slots, "held-out half hours"),
        (changes, predictor.min_changes, "changes by the household"),
    ):
        if have < need:
            return {
                **out,
                "status": "insufficient_evidence",
                "reason": f"only {have} {what} (need {need})",
            }
    brier, base, skill = _block_score(train, test)
    early = set(days[: int(len(days) * PRIOR_FRACTION)])
    stability = STABILITY_UNKNOWN
    if len(early) >= MIN_PRIOR_DAYS:
        middle = [r for r in train if r.day not in early]
        prior_skill = _block_score([r for r in train if r.day in early], middle)[2]
        stability = max(0.0, min(1.0, 1.0 - (max(0.0, prior_skill) - skill)))
    return {
        **out,
        "status": "scored",
        "brier": round(brier, 4),
        "baseline_brier": round(base, 4),
        "skill": round(skill, 4),
        "stability": round(stability, 4),
    }


class ChangeModel:
    """One switch and action, validated then fitted on all of `rows`. `speaks` is False when the
    held-out score is insufficient evidence or shows less than MIN_SKILL over the usual rate, and
    then `predict` returns None: a predictor that does not beat that rate has nothing to say."""

    def __init__(self, rows, subject, action, predictor=REGISTRY[0]):
        self.subject, self.action, self.predictor = subject, action, predictor
        self.score = evaluate(rows, action, predictor)
        self.speaks = self.score["status"] == "scored" and self.score["skill"] >= MIN_SKILL
        if not self.speaks:
            return
        self._model = _fit([r for r in rows if r.status == OK and r.action == action])
        # Share of the half hours on days of each kind in which HA knew the state. Measured within
        # a kind: weekends are two days in seven, which is not a gap in the record.
        known = defaultdict(lambda: [0, 0])
        for r in rows:
            known[r.kind][0] += r.status != UNKNOWN
            known[r.kind][1] += 1
        self._coverage = {k: have / total for k, (have, total) in known.items()}

    def predict(self, slot, kind):
        if not self.speaks:
            return None
        changed, asked = self._model[0].get((slot, kind), [0, 0])
        conf = confidence_contract.Confidence(
            sufficiency=confidence_contract.sufficiency(asked),
            coverage=self._coverage.get(kind, 0.0),
            source_quality=SOURCE_QUALITY,
            stability=self.score["stability"],
        )
        verb = f"switched {TARGET_STATE[self.action]}"
        return Prediction(
            predictor=self.predictor.key,
            subject=self.subject,
            action=self.action,
            slot=slot,
            day_kind=kind,
            probability=round(_p(self._model, slot, kind), 4),
            confidence=round(conf.value, 4),
            because=[
                f"{verb} within the hour on {changed} of {asked} comparable {kind}s at "
                f"{slot_label(slot)}, with someone home",
                f"held-out skill {self.score['skill']:.2f} over the usual rate (Brier "
                f"{self.score['brier']} against {self.score['baseline_brier']}, "
                f"{self.score['test_slots']} half hours)",
            ],
            n_days=asked,
        )


# --- Reading the lake (read-only) ------------------------------------------------------------


def _bronze(lake_dir, table):
    """The glob of a bronze table, or None when the lake has none."""
    import glob
    import os

    pattern = os.path.join(lake_dir, "bronze", table, "date=*", "*.parquet")
    return pattern if glob.glob(pattern) else None


def automated_commands(lake_dir):
    """{entity: [(time, 'on'|'off')]} of successful commands that were not a person's (origin
    `routine`, `system` or `autonomy`), from the lake's `device_command_history` (naive UTC)."""
    import duckdb

    pattern = _bronze(lake_dir, "device_command_history")
    if pattern is None:
        return {}
    con = duckdb.connect()
    try:
        rows = con.execute(
            f"SELECT entity_ref, command, issued_at FROM read_parquet({sql_str(pattern)}, "
            f"union_by_name=true) WHERE origin <> 'user' AND CAST(success AS INTEGER) = 1 "
            f"AND command IN ('turn_on', 'turn_off') ORDER BY entity_ref, issued_at"
        ).fetchall()
    finally:
        con.close()
    out = defaultdict(list)
    for entity, command, at in rows:
        out[entity].append((at.replace(tzinfo=None), ON if command == "turn_on" else OFF))
    return dict(out)


def resident_home(lake_dir):
    """A function of a naive UTC time: was any resident home, as the live state would have read it
    (home until LIVE_OFFLINE_LAG_MINUTES after the last sighting)? None when the lake has no
    presence history, and then no slot may be called occupied."""
    _grid, intervals, users = presence.load_gold(lake_dir)
    lag = timedelta(minutes=presence.LIVE_OFFLINE_LAG_MINUTES)
    residents = []
    for uid, spans in intervals.items():
        if users[uid][1] not in household_day.HOME_USER_TYPES:
            continue
        spans = sorted(spans)
        residents.append(([s for s, _e, _n in spans], [e + lag for _s, e, _n in spans]))
    if not residents:
        return None

    def home(at):
        for starts, ends in residents:
            i = bisect.bisect_right(starts, at)
            if i and at <= ends[i - 1]:
                return True
        return False

    return home


def load_switch_history(lake_dir):
    """({entity: [(time, state)]}, end) from the lake's HA switch state history (naive UTC), or
    ({}, None) when there is none. `end` is the last observation, truncated to the hour. Read-only.
    """
    import duckdb

    pattern = _bronze(lake_dir, "ha_state_history")
    if pattern is None:
        return {}, None
    con = duckdb.connect()
    try:
        rows = con.execute(
            f"SELECT entity_id, last_changed, state FROM read_parquet({sql_str(pattern)}, "
            f"union_by_name=true) WHERE domain = 'switch' ORDER BY entity_id, last_changed"
        ).fetchall()
        end = con.execute(
            f"SELECT MAX(last_changed) FROM read_parquet({sql_str(pattern)}, union_by_name=true)"
        ).fetchall()[0][0]
    finally:
        con.close()
    by_entity = defaultdict(list)
    for entity, at, state in rows:
        by_entity[entity].append((at.replace(tzinfo=None), state))
    return dict(by_entity), end.replace(tzinfo=None, minute=0, second=0, microsecond=0)


def load_slots(lake_dir, zone=None):
    """{switch entity: [Slot]} over the lake. Empty without switch history or presence history."""
    from sa import silver

    by_entity, end = load_switch_history(lake_dir)
    home = resident_home(lake_dir) if by_entity else None
    if home is None:
        return {}
    own = automated_commands(lake_dir)
    zone = zone or silver.TIMEZONE
    return {
        entity: slots(trs, end, zone, own.get(entity, ()), home)
        for entity, trs in sorted(by_entity.items())
    }


def evaluate_lake(lake_dir, zone=None, predictor=REGISTRY[0]):
    """{switch entity: {action: score dict}} over the lake. Read-only."""
    return {
        entity: {action: evaluate(rows, action, predictor) for action in TARGET_STATE}
        for entity, rows in load_slots(lake_dir, zone).items()
    }


def main(argv=None):
    import argparse
    import json
    import os

    parser = argparse.ArgumentParser(description="Proof predictor scores over the lake (read-only)")
    parser.add_argument("--lake", default=os.environ.get("SA_LAKE_DIR", "/lake"))
    args = parser.parse_args(argv)
    print(json.dumps(evaluate_lake(args.lake), indent=2, default=str))


if __name__ == "__main__":
    main()
