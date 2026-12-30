"""Card suppression (SA-1): the cooldown and repetition checks `decide_displays` applies.

Step 2 of the engine.py split (todo/sa/todo_parallel_capture_track.md, item 4): the constants and
the check moved out of engine.py. `SAEngine` inherits the mixin and re-exports the constants. Since
owner-first cards the answer is per person: `_card_hidden_for` names who has put a card away.
`pymysql` is the shared module object, so tests that patch `engine.pymysql.connect` still reach
this code.
"""

import logging
import os
from datetime import datetime, timedelta, timezone

import pymysql

logger = logging.getLogger("SALog")

MYSQL_DATABASE = os.environ.get("MYSQL_DATABASE")
MYSQL_DB = os.environ.get("MYSQL_NAME")
MYSQL_USER = os.environ.get("MYSQL_USER")
MYSQL_PSWD = os.environ.get("MYSQL_PSWD")

# The explicit answers that start a card's cooldown (SA-1); see _card_hidden_for.
CARD_FEEDBACK_ACTIONS = ("dismissed", "acked", "not_useful")

# The repetition check looks at no more than this many of a person's most recent rows for a card
# identity, so a repetition threshold above it (the default one below) never triggers.
CARD_SUPPRESSION_HISTORY_LIMIT = 10

# A card identity whose most recent interaction is "dismissed" is suppressed for this many
# minutes before it's allowed to show again -- a conservative starting point, no real
# interaction data yet to tune it against (same caveat as every other threshold in this file).
# Per-mode override via CARD_SUPPRESSION_COOLDOWN_MINUTES_BY_RULE.
CARD_SUPPRESSION_DEFAULT_COOLDOWN_MINUTES = 60
CARD_SUPPRESSION_COOLDOWN_MINUTES_BY_RULE = {
    # Continuous-stay guest decay: the underlying signal (days-of-stay) only changes once a
    # day, so re-showing this more than daily is pure noise on a signal that hasn't moved.
    "guest_overstay_advisory": 1440,
}

# "Not useful" is the one clearly negative feedback action, so it silences the card for far longer
# than a neutral swipe-away or a checkmark: a day by default. Product default, not yet tuned against
# real feedback (there is none yet); per-rule override in the _BY_RULE dict below.
CARD_SUPPRESSION_NOT_USEFUL_COOLDOWN_MINUTES = 1440
CARD_SUPPRESSION_NOT_USEFUL_COOLDOWN_MINUTES_BY_RULE = {}

# A card identity shown this many cycles in a row with no interaction at all (no dismiss, no
# tap) gets suppressed until its underlying state changes (i.e. until something -- a different
# device, a content change on a singleton rule -- gives it a new identity, or a real interaction
# resets the run). Per-mode override via CARD_SUPPRESSION_REPETITION_CYCLES_BY_RULE.
CARD_SUPPRESSION_DEFAULT_REPETITION_CYCLES = 20
CARD_SUPPRESSION_REPETITION_CYCLES_BY_RULE = {}


class SuppressionMixin:
    def _card_hidden_for(self, rule_id, subject_key):
        """Ids of the people this (rule_id, subject_key) card identity is put away for, sorted.

        Everyone answers for themselves: a dismissal hides the card on that person's screens and
        on nobody else's. Reads card_interactions only -- the daemon never writes to it, only
        consumers report shown/tapped/dismissed/expired (see routes/context.py's
        POST /api/context/card-interaction); a published card that never made it past a client's
        own display cap was never actually "shown", and the daemon has no way to know that, so it
        must not assume otherwise. Rows without a user (written before the API recorded who
        answered) belong to nobody and hide nothing."""
        db = None
        try:
            db = pymysql.connect(
                host=MYSQL_DATABASE, user=MYSQL_USER, passwd=MYSQL_PSWD, db=MYSQL_DB
            )
            cursor = db.cursor()
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            cooldowns = {
                "not_useful": CARD_SUPPRESSION_NOT_USEFUL_COOLDOWN_MINUTES_BY_RULE.get(
                    rule_id, CARD_SUPPRESSION_NOT_USEFUL_COOLDOWN_MINUTES
                )
            }
            normal = CARD_SUPPRESSION_COOLDOWN_MINUTES_BY_RULE.get(
                rule_id, CARD_SUPPRESSION_DEFAULT_COOLDOWN_MINUTES
            )
            # The cooldown comes from each person's latest feedback or tap, found by its own query.
            # A later `shown` (a surface that has not got the news yet, or just a refresh) must not
            # cancel it. Only a later tap, real re-engagement, ends it early.
            cursor.execute(
                "SELECT user_id, action, occurred_at FROM card_interactions "
                "WHERE rule_id = %s AND subject_key = %s AND occurred_at >= %s "
                "AND action IN ('dismissed', 'acked', 'not_useful', 'tapped') "
                "AND user_id IS NOT NULL ORDER BY occurred_at, id",
                (
                    rule_id,
                    subject_key,
                    now - timedelta(minutes=max(normal, *cooldowns.values())),
                ),
            )
            latest = {user_id: (action, at) for user_id, action, at in cursor.fetchall()}
            hidden = {
                user_id
                for user_id, (action, at) in latest.items()
                if action in CARD_FEEDBACK_ACTIONS
                and now - at < timedelta(minutes=cooldowns.get(action, normal))
            }
            return sorted(hidden | self._card_worn_out_for(cursor, rule_id, subject_key))
        except pymysql.Error as e:
            logger.error(f"Card suppression check error: {e}")
            return []
        finally:
            if db:
                db.close()

    @staticmethod
    def _card_worn_out_for(cursor, rule_id, subject_key):
        """Ids of the people shown this card for its repetition threshold of cycles in a row
        without touching it. A threshold above the history window can never be reached, which is
        the case for the default one, so the history is only read for a rule that sets its own."""
        threshold = CARD_SUPPRESSION_REPETITION_CYCLES_BY_RULE.get(
            rule_id, CARD_SUPPRESSION_DEFAULT_REPETITION_CYCLES
        )
        if threshold > CARD_SUPPRESSION_HISTORY_LIMIT:
            return set()
        cursor.execute(
            "SELECT user_id, action FROM (SELECT user_id, action, ROW_NUMBER() OVER "
            "(PARTITION BY user_id ORDER BY occurred_at DESC, id DESC) AS n "
            "FROM card_interactions WHERE rule_id = %s AND subject_key = %s "
            "AND action <> 'impression' AND user_id IS NOT NULL) recent WHERE n <= %s",
            (rule_id, subject_key, threshold),
        )
        actions = {}
        for user_id, action in cursor.fetchall():
            actions.setdefault(user_id, []).append(action)
        return {
            user_id
            for user_id, seen in actions.items()
            if len(seen) >= threshold and set(seen) == {"shown"}
        }
