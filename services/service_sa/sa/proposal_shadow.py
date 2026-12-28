"""Shadow proposals (Layer 3, step 2 of the order in todo/sa/todo_l3_executor_spec.md).

What would Layer 3 have proposed, and how would it have turned out? This replays the proof
predictor (`sa/predictors.py`, `switch_next_change`) over the past: for each recent day it fits the
predictor only on what was known when that day began, and every half hour a resident is home asks
whether the household is about to change the switch. Each would-be proposal is then labelled by
`sa/outcomes.label_action` against what happened in the next hour, and the counts go through
`sa/proposals.recommend` exactly as a real promotion screen would see them.

It is a **retrospective, read-only replay**: no card is made, nothing is stored, no command is
issued, and the module imports nothing that can reach a device. It exists because a new visible
card needs the Deck and the web frontend to render it, and the evidence about whether proposals are
worth showing at all is available now without either.

The honest comparison is the base rate. A proposal "was acted on" if the lamp turned on within the
hour, but a lamp turns on within the hour often anyway; the report gives that rate for the same
half hours so the lift (or its absence) is visible. A change that a routine made after a proposal is
counted as Alfr3d's own, never as the household agreeing.
"""

import argparse
import json
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sa import outcomes, predictors, proposals

# A proposal should be expected to meet the bar a promotion is judged by (`proposals.recommend`,
# min_acceptance), so it is made only at that probability or above. The same bar for on and off.
PROPOSE_AT = 0.8
MIN_CONFIDENCE = 0.3  # the same bar as a card (learners/presence.MIN_CARD_CONFIDENCE)
COOLDOWN_HOURS = 3  # no repeat of the same proposal for the same switch inside this many hours
DEFAULT_DAYS = 14


def _day_start_utc(day, tz):
    local = datetime(day.year, day.month, day.day, tzinfo=tz)
    return local.astimezone(timezone.utc).replace(tzinfo=None)


def replay_switch(entity, rows, end, zone, days=DEFAULT_DAYS):
    """The shadow replay for one switch from its `predictors.slots`: {"entity", "status",
    "days_the_predictor_spoke", "evidence", "recommendation", "proposed", "baseline"}. `status` is
    `no_proposals` when nothing was proposed, else `replayed`."""
    tz = ZoneInfo(zone) if isinstance(zone, str) else zone
    eval_days = sorted({r.day for r in rows})[-days:]
    labelled, proposed = [], []
    spoke = {action: 0 for action in predictors.TARGET_STATE}
    base = {action: [0, 0] for action in predictors.TARGET_STATE}
    last_at = {}
    for day in eval_days:
        began = _day_start_utc(day, tz)
        # Only what was known when the day began: a window still open then is not known yet.
        train = [
            r
            for r in rows
            if r.at + (predictors.window_of(r.action) if r.action else timedelta(0)) <= began
        ]
        models = {a: predictors.ChangeModel(train, entity, a) for a in predictors.TARGET_STATE}
        for action, model in models.items():
            spoke[action] += model.speaks
        for r in (r for r in rows if r.day == day):
            if r.status not in (predictors.OK, predictors.AUTOMATED):
                continue  # nobody home, or no way to know how it turned out
            action = r.action
            by_household = r.status == predictors.OK and r.changed_at is not None
            base[action][0] += 1
            base[action][1] += by_household
            prediction = models[action].predict(r.slot, r.kind)
            if (
                prediction is None
                or prediction.confidence < MIN_CONFIDENCE
                or prediction.probability < PROPOSE_AT
            ):
                continue
            if action in last_at and r.at - last_at[action] < timedelta(hours=COOLDOWN_HOURS):
                continue
            last_at[action] = r.at
            expected = predictors.TARGET_STATE[action]
            label, cause, _basis = outcomes.label_action(
                action,
                r.at,
                expected,
                [(r.changed_at, expected)] if r.changed_at else [],
                end,
                performed_by="alfr3d" if r.status == predictors.AUTOMATED else None,
            )
            labelled.append((label, cause))
            proposed.append(
                {
                    "at": r.at.isoformat(),
                    "local": f"{r.day.isoformat()} {predictors.slot_label(r.slot)}",
                    "day_kind": r.kind,
                    "action": action,
                    "p": prediction.probability,
                    "confidence": prediction.confidence,
                    "label": label,
                    "cause": cause,
                }
            )
    evidence = outcomes.evidence_from_labels(labelled)
    return {
        "entity": entity,
        "status": "replayed" if evidence["proposals"] else "no_proposals",
        "days_the_predictor_spoke": spoke,
        "evidence": evidence,
        "recommendation": proposals.recommend(evidence),
        "proposed": proposed,
        "baseline": {
            action: {
                "half_hours": asked,
                "happened_anyway": hit,
                "rate": round(hit / asked, 4) if asked else None,
            }
            for action, (asked, hit) in base.items()
        },
    }


def replay_lake(lake_dir, zone=None, days=DEFAULT_DAYS):
    """{"switches": [...], "total": evidence summed, "note": ...} over the lake. Read-only."""
    from sa import silver

    zone = zone or silver.TIMEZONE
    end = predictors.load_switch_history(lake_dir)[1]
    switches = [
        replay_switch(entity, rows, end, zone, days)
        for entity, rows in predictors.load_slots(lake_dir, zone).items()
    ]
    keys = ("proposals", "acted_on", "acted_on_alfr3d", "undone", "rejected", "ignored")
    total = {k: sum(s["evidence"][k] for s in switches) for k in keys}
    return {
        "window_days": days,
        "switches": switches,
        "total": total,
        "recommendation": proposals.recommend(total),
        "note": "a retrospective replay: nothing was shown, stored or commanded. Compare the "
        "acted-on share with each switch's baseline rate before reading it as skill.",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Shadow proposals over the lake (read-only)")
    parser.add_argument("--lake", default=os.environ.get("SA_LAKE_DIR", "/lake"))
    parser.add_argument("--days", type=int, default=DEFAULT_DAYS)
    args = parser.parse_args(argv)
    report = replay_lake(args.lake, days=args.days)
    print(json.dumps(report, indent=2, default=str))
    return report


if __name__ == "__main__":
    main()
