# -*- coding: utf-8 -*-
from plone.dexterity.schema import SchemaInvalidatedEvent
from zope.event import notify

WEEK_TABLE_SCHEMA = [
    {
        "day": "Lunedì",
        "morning_start": "0700",
        "morning_end": "1300",
        "afternoon_start": None,
        "afternoon_end": None,
    },
    {
        "day": "Martedì",
        "morning_start": "0700",
        "morning_end": "1300",
        "afternoon_start": None,
        "afternoon_end": None,
    },
    {
        "day": "Mercoledì",
        "morning_start": "0700",
        "morning_end": "1300",
        "afternoon_start": None,
        "afternoon_end": None,
    },
    {
        "day": "Giovedì",
        "morning_start": "0700",
        "morning_end": "1300",
        "afternoon_start": None,
        "afternoon_end": None,
    },
    {
        "day": "Venerdì",
        "morning_start": "0700",
        "morning_end": "1300",
        "afternoon_start": None,
        "afternoon_end": None,
    },
    {
        "day": "Sabato",
        "morning_start": "0700",
        "morning_end": "1300",
        "afternoon_start": None,
        "afternoon_end": None,
    },
    {
        "day": "Domenica",
        "morning_start": "0700",
        "morning_end": "1300",
        "afternoon_start": None,
        "afternoon_end": None,
    },
]


PRENOTAZIONE_TYPE_TIME_RANGE_BEHAVIOR = "prenotazione_type_time_range"


def enable_prenotazione_type_time_range_behavior(portal):
    fti = portal.portal_types["PrenotazioneType"]
    behaviors = tuple(fti.behaviors or ())
    if PRENOTAZIONE_TYPE_TIME_RANGE_BEHAVIOR not in behaviors:
        fti.behaviors = behaviors + (PRENOTAZIONE_TYPE_TIME_RANGE_BEHAVIOR,)

    # Ensure tests see updated schema/behaviors immediately.
    notify(SchemaInvalidatedEvent("PrenotazioneType"))


def get_mail_body(message):
    """Return the text of the html body of a booking notification email.

    Don't rely on the position of the parts: when the email is a calendar
    invitation the body is inside a multipart/alternative.
    """
    for part in message.walk():
        if part.get_content_type() == "text/html":
            return part.get_payload(decode=True).decode("utf-8")
    return None


def get_ics_attachment(message):
    """Return the .ics attachment part of a booking notification email"""
    for part in message.walk():
        filename = part.get_filename()
        if filename and filename.endswith(".ics"):
            return part
    return None
