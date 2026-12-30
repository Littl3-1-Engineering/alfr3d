"""What each screen is sent: its own cards, and the calendar only where it belongs.

ALFR3D_CARD_VIEWS=on gives every signed-in person their own view. Anything else keeps the one list
that every screen shares, while sa-awareness logs what each person would have seen, so a household
can compare the two before switching over. The rules are in common/card_audience.py.
"""

import logging
import os

import pymysql
from common import card_audience
from dependencies import _get_cached_or_fetch, db_connection

logger = logging.getLogger("ApiLog")

_CALENDAR_ACCOUNT_TTL = 60


def enabled():
    return os.environ.get("ALFR3D_CARD_VIEWS", "").strip().lower() == "on"


def cards_for(cards, viewer):
    if not enabled():
        return card_audience.house_view(cards)
    return card_audience.personal_view(cards, viewer)


def _calendar_person():
    def fetch():
        try:
            with db_connection() as db:
                return card_audience.fetch_account_people(db.cursor())["google"]
        except pymysql.Error as e:
            logger.error(f"Cannot tell whose calendar it is, showing it to nobody: {e}")
            return None

    return _get_cached_or_fetch("api:calendar_person", fetch, _CALENDAR_ACCOUNT_TTL)


def sees_calendar(viewer):
    """Whether this screen may show the connected calendar: only its owner's own screens."""
    if not enabled():
        return True
    return viewer.is_resident and viewer.user_id == _calendar_person()


def _about_calendar(event):
    return isinstance(event, dict) and event.get("subject_type") == "calendar_event"


def can_see_event(event, viewer):
    """The event log names calendar entries as they come and go; those follow the calendar."""
    return not _about_calendar(event) or sees_calendar(viewer)


def events_for(events, viewer):
    return [event for event in events if can_see_event(event, viewer)]
