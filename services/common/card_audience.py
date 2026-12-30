"""Who sees a situational-awareness card, in what order, and who may answer it.

The SA engine builds one list of cards a cycle and labels each with an audience; the API turns that
list into one view per signed-in person (service_api/card_views.py). Both read the rules here.

Everything fails closed: a card whose rule has no audience is for owners, a card about a person
nobody can name is for nobody, and an unknown account type sees what a guest sees.
"""

from dataclasses import dataclass
from typing import Optional

OWNER_TYPES = ("technoking", "owner")
RESIDENT_TYPES = OWNER_TYPES + ("resident",)

# Audiences, narrowest first.
PERSON = "person"  # only the person in `audience_user_id`
OWNERS = "owners"  # owners; residents too once the card is urgent, in case no owner is around
RESIDENTS = "residents"  # owners and residents, on their own screens
HOUSEHOLD = "household"  # owners, residents and shared screens
EVERYONE = "everyone"  # guests included

RULE_AUDIENCES = {
    "event": PERSON,
    "travel": PERSON,
    "focus_needed": PERSON,
    "email": PERSON,
    "attention_focus": PERSON,
    "wind_down_signal": PERSON,
    "cross_surface_continuity": PERSON,
    "system_health": OWNERS,
    "disk_health": OWNERS,
    "backup_health": OWNERS,
    "device_health": OWNERS,
    "departure_anomaly": RESIDENTS,
    "presence_deviation": RESIDENTS,
    # Narrowed to RESIDENTS by its own check when the device belongs to a person.
    "rhythm_break_anomaly": HOUSEHOLD,
    "guest_overstay_advisory": HOUSEHOLD,
    "recommendation": HOUSEHOLD,
    "household_composition": HOUSEHOLD,
    "empty_house_still_on": HOUSEHOLD,
    "household_unusual_day": HOUSEHOLD,
    "music": HOUSEHOLD,
    "party_advisory": HOUSEHOLD,
    "time": EVERYONE,
    "weather": EVERYONE,
    "weather_advisory": EVERYONE,
    "climate_advisory": EVERYONE,
    "climate_deviation": EVERYONE,
    "mood": EVERYONE,
    "now_playing": EVERYONE,
}

# A person's own cards that stop being useful at a set time: they go above the house's cards.
TIME_BOUND_RULES = ("event", "travel", "focus_needed")

# Set by the engine, for building views only; never sent to a client.
_INTERNAL_KEYS = ("audience", "audience_user_id", "hidden_for")


@dataclass(frozen=True)
class Viewer:
    """Who is looking. A screen nobody signed in to is shared; so is one signed in as a resident
    that asked to be treated that way (a kitchen tablet)."""

    user_id: Optional[int] = None
    user_type: Optional[str] = None
    shared: bool = False

    @property
    def is_owner(self):
        return not self.shared and self.user_type in OWNER_TYPES

    @property
    def is_resident(self):
        """An owner or resident on a screen of their own."""
        return not self.shared and self.user_type in RESIDENT_TYPES


SHARED_SCREEN = Viewer(shared=True)


def viewer_for(user_id, user_type, shared_screen=False):
    """The Viewer for a signed-in account, or a shared screen when there is none. Asking to be a
    shared screen only ever takes something away: a guest who asks stays a guest."""
    if user_id is None:
        return SHARED_SCREEN
    return Viewer(user_id, user_type, bool(shared_screen) and user_type in RESIDENT_TYPES)


def can_see(card, viewer):
    audience = card.get("audience", OWNERS)
    if audience == EVERYONE:
        return True
    if audience == HOUSEHOLD:
        return viewer.shared or viewer.is_resident
    if audience == RESIDENTS:
        return viewer.is_resident
    if audience == PERSON:
        person = card.get("audience_user_id")
        return viewer.is_resident and person is not None and person == viewer.user_id
    return viewer.is_owner or (viewer.is_resident and bool(card.get("urgent")))


def _rank(card):
    """Urgent first, then by priority, with the viewer's own time-bound cards lifted to just below
    the clock (priority 1) and above every card about the house."""
    priority = card.get("priority", 0)
    if card.get("audience") == PERSON and card.get("rule_id") in TIME_BOUND_RULES:
        priority = 1 + priority / 100
    return (not card.get("urgent"), priority)


def _public(card):
    return {key: value for key, value in card.items() if key not in _INTERNAL_KEYS}


def personal_view(cards, viewer):
    """The cards `viewer` should see, in order. `position` is that order and `can_answer` says
    whether this screen may offer accept, dismiss and feedback."""
    seen = [
        card
        for card in cards
        if can_see(card, viewer)
        and (card.get("urgent") or viewer.user_id not in card.get("hidden_for", ()))
    ]
    return [
        {**_public(card), "position": position, "can_answer": viewer.is_resident}
        for position, card in enumerate(sorted(seen, key=_rank))
    ]


def house_view(cards):
    """The one list every screen got before personal views: a card anybody has put away is gone for
    the whole house."""
    return [_public(card) for card in cards if card.get("urgent") or not card.get("hidden_for")]


# --- Whose Google account, and who the main owner is -------------------------------------------


def fetch_account_people(cursor):
    """{"primary_owner": id, "google": id}, either None when unknown. The house has one Google
    account; until someone is recorded as having connected it, it counts as the main owner's."""
    cursor.execute(
        "SELECT u.id FROM user u JOIN user_types t ON u.type = t.id "
        "WHERE t.type IN ('technoking', 'owner') "
        "ORDER BY t.type = 'technoking' DESC, u.id LIMIT 1"
    )
    row = cursor.fetchone()
    primary = row[0] if row else None
    cursor.execute("SELECT user_id FROM integrations_tokens WHERE integration_type = 'google'")
    row = cursor.fetchone()
    return {"primary_owner": primary, "google": row[0] if row and row[0] is not None else primary}
