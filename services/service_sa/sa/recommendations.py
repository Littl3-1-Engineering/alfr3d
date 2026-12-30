"""Recommendation cards (todo/sa/todo_l3_recommendation_cards.md): one rule for every predictor.

Whatever a registered predictor (`sa/predictors.REGISTRY`) expects the household to do next becomes
a card when Alfr3d is more than 80 % sure of it. The rule knows nothing about lamps, evenings or
any other habit: a new predictor adds an entry to `OUTLOOKS`, a new kind of action adds one to
`ACTIONS`, and both inherit the bar, the feedback and the card.

**The number.** One recommendation confidence, "how likely is it that you would agree":

    confidence = (p * W + accepted) / (W + accepted + dismissed)

- `p` is the predictor's own probability for this half hour and kind of day, and `W` the comparable
  days behind it, at most `MAX_HISTORY_WEIGHT`, so a thinly evidenced habit moves faster.
- accepting adds 1 to `accepted`; dismissing adds 1 to `dismissed`; "not useful" adds 2.
- the owner's answer counts over a resident's to the same question, and settles it for the house;
  a resident's no hides it for that resident, and is not counted until the night is over, so that
  the owner can still say yes.
- answers fade (half after `HALF_LIFE_DAYS`), so a habit that was turned down can come back.
- answers together weigh at most half of `W`, the newest first, so a long record of accepts cannot
  drown new dismissals, and dismissals can always hide a card (a perfect p of 1.0 falls to 0.67).
- `p` must clear the bar by itself too. Accepts protect a habit from a few dismissals; they do not
  open new half hours, or a run of accepts at 23:30 would bring the card forward to 23:00, when
  people are not ready (it did, in the replay).

This is deliberately not `sa/confidence.py`. That value says how far the DATA can be trusted, tops
out at SOURCE_QUALITY (0.8) and so could never pass this bar; it stays a separate floor here, the
same one the shadow replay uses.

**Nothing here acts.** A card carries `data.actions`; the client sends them to the ordinary device
control endpoint when a person accepts, so the command is that person's own (`origin = "user"`).
No autonomy level changes, and this module imports nothing that can reach a device.
"""

import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta, timezone
from zoneinfo import ZoneInfo

from common import jsonutil  # noqa: E402
from common.card_audience import OWNER_TYPES

from sa import predictors, proposals
from sa.learners.base import Inference, Profile
from sa.proposal_shadow import MIN_CONFIDENCE, PROPOSE_AT

logger = logging.getLogger("SALog")

RULE_ID = "recommendation"
NAME = "habit_outlook"
VERSION = "1"
SIGNAL = "next_action"
PRIORITY = 2.45

MAX_HISTORY_WEIGHT = 20
MAX_ANSWER_SHARE = 0.5  # answers weigh at most this share of the history weight
HALF_LIFE_DAYS = 30
ANSWER_WINDOW_DAYS = 180  # six half-lives: an older answer weighs under 2 %
# One question, one answer: answers this close together count once, and an answered recommendation
# is not asked again for as long, so "not tonight" lasts the night.
ANSWER_QUIET_HOURS = 12
ACCEPT_DETAIL = "accept"  # `detail` of the `tapped` row an accept reports
ANSWER_ACTIONS = ("tapped", "dismissed", "not_useful", "acked")
# Comparable days behind a half hour. Fewer, and its probability is mostly borrowed from other days.
MIN_COMPARABLE_DAYS = 5
MAX_FIT_AGE_DAYS = 3  # a learner that stopped fitting must not go on recommending
MAX_SUBJECT_CHARS = 64  # sa_profiles.subject_id


@dataclass(frozen=True)
class ActionCard:
    """How one action type is offered: what a person's accept sends, and from which state."""

    command: str
    label: str
    from_state: str  # the live state in which it makes sense
    cost_of_being_wrong: str
    reversibility: str


ACTIONS = {
    "switch_on": ActionCard("turn_on", "Turn on", predictors.OFF, "trivial", "undoable"),
    "switch_off": ActionCard("turn_off", "Turn off", predictors.ON, "trivial", "undoable"),
}


# --- Nightly fit (sa-learner) ----------------------------------------------------------------


def switch_outlook(lake_dir):
    """{entity: {"fitted_from", "fitted_to", "actions": {action: {day kind: {slot: cell}}}}} of
    every switch the predictor speaks for. A cell is {"p", "n", "trust", "because"}."""
    out = {}
    for entity, rows in predictors.load_slots(lake_dir).items():
        actions = {}
        for action in predictors.TARGET_STATE:
            cells = _switch_cells(rows, entity, action)
            if cells:
                actions[action] = cells
        if actions:
            out[entity] = {
                "fitted_from": min(r.day for r in rows),
                "fitted_to": max(r.day for r in rows),
                "actions": actions,
            }
    return out


def _switch_cells(rows, entity, action):
    model = predictors.ChangeModel(rows, entity, action)
    cells = defaultdict(dict)
    asked = {(r.slot, r.kind) for r in rows if r.status == predictors.OK and r.action == action}
    for slot, kind in sorted(asked):
        got = model.predict(slot, kind)
        if (
            got
            and got.probability > PROPOSE_AT
            and got.confidence >= MIN_CONFIDENCE
            and got.n_days >= MIN_COMPARABLE_DAYS
        ):
            cells[kind][str(slot)] = {
                "p": got.probability,
                "n": got.n_days,
                "trust": got.confidence,
                "because": got.because[0],
            }
    return dict(cells)


# Every registered predictor, by key. A test fails when a predictor is registered without one.
OUTLOOKS = {"switch_next_change": switch_outlook}


def fit(lake_dir):
    """[Profile], one per (subject, predictor) that has at least one half hour worth offering."""
    profiles = []
    for key, outlook in OUTLOOKS.items():
        for subject, found in outlook(lake_dir).items():
            if len(subject) > MAX_SUBJECT_CHARS:
                logger.warning(f"no recommendations for {subject}: id too long to store")
                continue
            profiles.append(
                Profile(
                    learner=NAME,
                    learner_version=VERSION,
                    subject_type="device",
                    subject_id=subject,
                    signal=SIGNAL,
                    params={"predictor": key, "actions": found["actions"]},
                    fitted_from=found["fitted_from"],
                    fitted_to=found["fitted_to"],
                )
            )
    return profiles


def run_fit(lake_dir, conn):
    """Fit and store; a subject that no longer qualifies loses its profile."""
    from sa import inference_store

    profiles = fit(lake_dir)
    inference_store.save_profiles(conn, profiles)
    removed = inference_store.delete_profiles_except(conn, NAME, [p.subject_id for p in profiles])
    return {"profiles": len(profiles), "removed": removed}


# --- Feedback --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Answers:
    votes: tuple = ()  # faded weights, newest first; negative for a dismissal
    times_accepted: int = 0
    times_dismissed: int = 0
    settled_at: object = None  # naive UTC of the last answer that settles it for the house
    hidden_for: frozenset = frozenset()  # who has put tonight's question away for themselves only


def subject_key(action, device_ids):
    """The card's identity: the action and the devices it covers, so that an answer to a grouped
    card can be credited to each of them."""
    return f"{action}:{','.join(str(i) for i in sorted(device_ids))}"


def _parse_key(key):
    action, _, ids = key.partition(":")
    return [(action, int(i)) for i in ids.split(",") if i.isdigit()]


def _vote(action, detail):
    """+1, -1, -2, or 0 for an answer that settles tonight's question without judging it ("got
    it", or a tap that did not accept)."""
    if action == "tapped":
        return 1 if detail == ACCEPT_DETAIL else 0
    return {"dismissed": -1, "not_useful": -2}.get(action, 0)


def tally(rows, now):
    """{(action type, device id): Answers} from `card_interactions` rows (subject_key, action,
    detail, occurred_at, user id, user type) in any order; times are naive UTC. Rows with no user
    predate the API recording who answered and count as the owner's.

    Answers inside ANSWER_QUIET_HOURS of each other are one answer. An owner's replaces a
    resident's; between equals it is the most negative one, since two surfaces show the same card
    and a no must never be lost."""
    quiet = timedelta(hours=ANSWER_QUIET_HOURS)
    clusters = defaultdict(list)  # habit -> [[first at, vote, whether an owner's]]
    settled, put_away = {}, defaultdict(set)
    for key, action, detail, at, user_id, user_type in sorted(rows, key=lambda r: r[3]):
        vote = _vote(action, detail)
        by_owner = user_id is None or user_type in OWNER_TYPES
        for habit in _parse_key(key):
            clusters[habit]  # an answer without a vote still makes an entry
            if by_owner or vote > 0:  # whoever accepts has had it done, which settles it too
                settled[habit] = at
            elif now - at < quiet:
                put_away[habit].add(user_id)
            if not vote:
                continue
            last = clusters[habit][-1] if clusters[habit] else None
            if last is None or at - last[0] >= quiet:
                clusters[habit].append([at, vote, by_owner])
            elif by_owner and not last[2]:
                last[1:] = vote, True
            elif by_owner == last[2]:
                last[1] = min(last[1], vote)
    out = {}
    for habit, answers in clusters.items():
        votes = tuple(
            vote * 0.5 ** ((now - at) / timedelta(days=HALF_LIFE_DAYS))
            for at, vote, by_owner in reversed(answers)
            if by_owner or vote > 0 or now - at >= quiet
        )
        out[habit] = Answers(
            votes,
            sum(v > 0 for v in votes),
            sum(v < 0 for v in votes),
            settled.get(habit),
            frozenset(put_away[habit]),
        )
    return out


def confidence(p, n, answers=Answers()):
    """The recommendation confidence (see the module docstring)."""
    weight = min(n, MAX_HISTORY_WEIGHT)
    if weight <= 0:
        return 0.0
    room = weight * MAX_ANSWER_SHARE
    yes = no = 0.0
    for vote in answers.votes:
        size = min(abs(vote), room)
        room -= size
        if vote > 0:
            yes += size
        else:
            no += size
    return (p * weight + yes) / (weight + yes + no)


# --- Live (sa-awareness) ---------------------------------------------------------------------


@dataclass
class Recommendation:
    proposal: proposals.Proposal
    device_id: int
    device_name: str
    confidence: float
    answers: Answers


def current_slot(now_utc, zone):
    """(slot in minutes after local midnight, day kind, naive UTC slot start) for `now_utc`."""
    local = now_utc.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(zone))
    past = local.minute % predictors.SLOT_MINUTES
    start = now_utc.replace(second=0, microsecond=0) - timedelta(minutes=past)
    return local.hour * 60 + local.minute - past, predictors.day_kind(local.date()), start


def recommend(profiles, devices, answers, now_utc, zone):
    """[Recommendation] above the bar right now, most confident first. `devices`: {entity: {"id",
    "name", "state"}} of what is reachable. The caller has checked that a resident is home, which
    every stored probability is conditioned on."""
    slot, kind, start = current_slot(now_utc, zone)
    found = []
    for profile in profiles:
        device = devices.get(profile.subject_id)
        if device is None or profile.fitted_to is None:
            continue
        if (now_utc.date() - profile.fitted_to).days > MAX_FIT_AGE_DAYS:
            continue
        for action, kinds in profile.params["actions"].items():
            card, cell = ACTIONS.get(action), kinds.get(kind, {}).get(str(slot))
            if card is None or cell is None or device["state"] != card.from_state:
                continue
            answer = answers.get((action, device["id"]), Answers())
            if answer.settled_at and now_utc - answer.settled_at < timedelta(
                hours=ANSWER_QUIET_HOURS
            ):
                continue
            score = confidence(cell["p"], cell["n"], answer)
            if score <= PROPOSE_AT:
                continue
            proposal = proposals.Proposal(
                action_type=action,
                subject=profile.subject_id,
                target_state=predictors.TARGET_STATE[action],
                because=[cell["because"]],
                probability=cell["p"],
                confidence=cell["trust"],
                cost_of_being_wrong=card.cost_of_being_wrong,
                reversibility=card.reversibility,
                predictor=profile.params["predictor"],
                created_at=start,
                expires_at=start + timedelta(minutes=predictors.SLOT_MINUTES),
            )
            problems = proposals.validate_proposal(proposal, ACTIONS)
            if problems:
                logger.error(f"Recommendation for {profile.subject_id} dropped: {problems}")
                continue
            found.append(Recommendation(proposal, device["id"], device["name"], score, answer))
    return sorted(found, key=lambda r: (-r.confidence, r.device_id))


def _names(names):
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _history(answers):
    if not (answers.times_accepted or answers.times_dismissed):
        return []
    return [f"accepted {answers.times_accepted}, dismissed {answers.times_dismissed} so far"]


def cards(found):
    """One card per action type: things to do the same way at the same moment are one question. Its
    confidence is that of its least certain part. Something a resident has already said no to
    tonight gets a card of its own, so that it can stay hidden for them and nobody else."""
    groups = defaultdict(list)
    for r in found:
        groups[r.proposal.action_type, r.answers.hidden_for].append(r)
    out = []
    for (action, hidden_for), group in groups.items():
        offer = ACTIONS[action]
        group.sort(key=lambda r: r.device_id)  # a stable text, whatever the scores do
        names = [r.device_name for r in group]
        out.append(
            {
                "mode": RULE_ID,
                "content": f"{offer.label} {_names(names)}?",
                "priority": PRIORITY,
                "hidden_for": sorted(hidden_for),
                "data": {
                    "action_type": action,
                    "subject_key": subject_key(action, [r.device_id for r in group]),
                    "confidence": round(min(r.confidence for r in group), 4),
                    "accept_label": offer.label,
                    "accept_detail": ACCEPT_DETAIL,
                    "actions": [
                        {
                            "kind": "device_control",
                            "device_id": r.device_id,
                            "command": offer.command,
                        }
                        for r in group
                    ],
                    "because": [
                        f"{r.device_name}: {line}"
                        for r in group
                        for line in r.proposal.because + _history(r.answers)
                    ],
                },
            }
        )
    return out


def inferences(found):
    """The same recommendations as layer-3 `proposal` rows for sa_inferences, one per half hour."""
    return [
        Inference(
            kind="proposal",
            subject_type="device",
            subject_id=r.proposal.subject,
            signal=r.proposal.action_type,
            learner=NAME,
            learner_version=VERSION,
            window_start=r.proposal.created_at,
            window_end=r.proposal.expires_at,
            expected={"state": r.proposal.target_state},
            probability=r.proposal.probability,
            confidence=r.proposal.confidence,
            evidence={
                "because": r.proposal.because,
                "predictor": r.proposal.predictor,
                "recommendation_confidence": round(r.confidence, 4),
                "cost_of_being_wrong": r.proposal.cost_of_being_wrong,
                "reversibility": r.proposal.reversibility,
            },
            layer=3,
            expires_at=r.proposal.expires_at,
        )
        for r in found
    ]


# --- MySQL reads -----------------------------------------------------------------------------


def load_devices(conn):
    """{entity: {"id", "name", "state"}} of the reachable Home Assistant devices."""
    cursor = conn.cursor()
    cursor.execute(
        "SELECT id, name, ha_entity_id, last_state FROM smarthome_devices "
        "WHERE online = TRUE AND ha_entity_id IS NOT NULL"
    )
    out = {}
    for device_id, name, entity, last_state in cursor.fetchall():
        state = (jsonutil.loads(last_state) if last_state else {}).get("state")
        out[entity] = {"id": device_id, "name": name, "state": state}
    return out


def load_answers(conn, now_utc):
    """Rows for `tally`. A guest's answers are left out: guests do not shape what is learned."""
    cursor = conn.cursor()
    cursor.execute(
        "SELECT c.subject_key, c.action, c.detail, c.occurred_at, c.user_id, t.type "
        "FROM card_interactions c "
        "LEFT JOIN user u ON c.user_id = u.id LEFT JOIN user_types t ON u.type = t.id "
        "WHERE c.rule_id = %s AND c.action IN (%s, %s, %s, %s) AND c.occurred_at >= %s "
        "AND COALESCE(t.type, '') <> 'guest'",
        (RULE_ID, *ANSWER_ACTIONS, now_utc - timedelta(days=ANSWER_WINDOW_DAYS)),
    )
    return cursor.fetchall()
