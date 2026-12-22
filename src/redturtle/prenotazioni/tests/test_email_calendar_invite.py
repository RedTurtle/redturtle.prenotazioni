# -*- coding: UTF-8 -*-
"""The booking emails must be calendar invitations (iTIP, RFC 5546/6047).

Without METHOD/ATTENDEE and a text/calendar part with ``method=...`` in the
Content-Type, strict clients (Outlook, Thunderbird) show the
.ics as a simple attachment instead of adding the appointment to the calendar.
"""

from datetime import date
from datetime import datetime
from datetime import timedelta
from freezegun import freeze_time
from plone import api
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from plone.registry import field
from plone.registry import Record
from redturtle.prenotazioni.adapters.booker import IBooker
from redturtle.prenotazioni.adapters.ical import construct_icalendar
from redturtle.prenotazioni.adapters.ical import ITIP_REQUEST
from redturtle.prenotazioni.prenotazione_event import MovedPrenotazione
from redturtle.prenotazioni.testing import REDTURTLE_PRENOTAZIONI_FUNCTIONAL_TESTING
from zope.event import notify

import email
import icalendar
import pytz
import unittest


def get_invite(message):
    """Return (Content-Type method param, parsed VCALENDAR) of the invite part.

    The invite must be in a multipart/alternative together with the body,
    and must not be an attachment.
    """
    invites = [
        part
        for alternative in message.walk()
        if alternative.get_content_type() == "multipart/alternative"
        for part in alternative.get_payload()
        if part.get_content_type() == "text/calendar"
    ]
    if not invites:
        return None, None
    invite = invites[0]
    assert invite.get("Content-Disposition") is None
    return (
        invite.get_param("method"),
        icalendar.Calendar.from_ical(invite.get_payload(decode=True)),
    )


def get_ics_attachment(message):
    for part in message.walk():
        if part.get_filename() and part.get_filename().endswith(".ics"):
            return part
    return None


def get_vevent(cal):
    return [c for c in cal.walk() if c.name == "VEVENT"][0]


def attendees(vevent):
    value = vevent.get("attendee")
    if not isinstance(value, list):
        value = [value]
    return [str(a).lower() for a in value]


@freeze_time("2023-05-22 10:00:00", ignore=["ZODB", "transaction"])
class TestEmailCalendarInvite(unittest.TestCase):
    layer = REDTURTLE_PRENOTAZIONI_FUNCTIONAL_TESTING
    timezone = "Europe/Rome"

    def dt_local_to_utc(self, value):
        return pytz.timezone(self.timezone).localize(value).astimezone(pytz.utc)

    def setUp(self):
        self.portal = self.layer["portal"]
        self.mailhost = self.portal.MailHost
        setRoles(self.portal, TEST_USER_ID, ["Manager"])

        self.folder_prenotazioni = api.content.create(
            container=self.portal,
            type="PrenotazioniFolder",
            title="Prenota foo",
            description="",
            daData=date.today(),
            gates=["Gate A"],
            auto_confirm_manager=False,
        )
        api.content.create(
            type="PrenotazioneType",
            title="Type A",
            duration=30,
            container=self.folder_prenotazioni,
            gates=["all"],
        )
        week_table = self.folder_prenotazioni.week_table
        for data in week_table:
            data["morning_start"] = "0700"
            data["morning_end"] = "1000"
        self.folder_prenotazioni.week_table = week_table
        api.portal.get_tool("portal_registry").records[
            "redturtle.prenotazioni.send_calendar_invite"
        ] = Record(field.Bool(), True)

        self.tomorrow_8_0 = self.dt_local_to_utc(
            datetime.now().replace(hour=8, minute=0, second=0, microsecond=0)
        ) + timedelta(1)
        api.portal.set_registry_record("plone.portal_timezone", self.timezone)

        for action in ("submit", "confirm", "refuse", "cancel", "move"):
            setattr(self.folder_prenotazioni, f"notify_on_{action}", False)
            setattr(self.folder_prenotazioni, f"notify_on_{action}_subject", action)
            setattr(self.folder_prenotazioni, f"notify_on_{action}_message", action)

    def enable(self, action):
        setattr(self.folder_prenotazioni, f"notify_on_{action}", True)

    def create_booking(self, booking_date=None):
        return IBooker(self.folder_prenotazioni).book(
            {
                "booking_date": booking_date or self.tomorrow_8_0,
                "booking_type": "Type A",
                "title": "foo",
                "email": "jdoe@redturtle.it",
            }
        )

    def last_message(self):
        return email.message_from_bytes(self.mailhost.messages[-1])

    # --- email to the citizen ---

    def test_submit_email_is_a_request_invite(self):
        self.enable("submit")
        booking = self.create_booking()

        message = self.last_message()
        method, cal = get_invite(message)
        vevent = get_vevent(cal)

        self.assertEqual(method, "REQUEST")
        self.assertEqual(cal["method"], "REQUEST")
        self.assertEqual(str(vevent["uid"]), booking.UID())
        self.assertEqual(vevent["status"], "CONFIRMED")
        self.assertIn("sequence", vevent)
        self.assertEqual(attendees(vevent), ["mailto:jdoe@redturtle.it"])
        self.assertEqual(vevent["attendee"].params["CN"], "foo")
        self.assertEqual(
            message["Content-class"], "urn:content-classes:calendarmessage"
        )

    def test_invite_keeps_the_body_and_the_ics_attachment(self):
        self.enable("submit")
        booking = self.create_booking()

        message = self.last_message()
        self.assertEqual(message.get_content_type(), "multipart/mixed")
        alternative = message.get_payload()[0]
        self.assertEqual(alternative.get_content_type(), "multipart/alternative")
        self.assertEqual(
            [p.get_content_type() for p in alternative.get_payload()],
            ["text/html", "text/calendar"],
        )
        self.assertIn("submit", alternative.get_payload()[0].get_payload())

        attachment = get_ics_attachment(message)
        self.assertEqual(attachment.get_filename(), f"{booking.getId()}.ics")
        self.assertIn(b"METHOD:REQUEST", attachment.get_payload(decode=True))

    def test_qrcode_is_still_attached(self):
        self.enable("submit")
        self.folder_prenotazioni.attach_qrcode = True
        self.create_booking()

        types = [p.get_content_type() for p in self.last_message().walk()]
        self.assertIn("image/png", types)
        self.assertIn("text/calendar", types)

    def test_confirm_email_is_a_request_invite(self):
        self.enable("confirm")
        self.folder_prenotazioni.auto_confirm = True
        self.create_booking()

        method, cal = get_invite(self.last_message())
        self.assertEqual(method, "REQUEST")
        self.assertEqual(cal["method"], "REQUEST")

    def test_cancel_email_removes_the_appointment(self):
        self.enable("cancel")
        booking = self.create_booking()
        api.content.transition(booking, "cancel")

        method, cal = get_invite(self.last_message())
        vevent = get_vevent(cal)
        self.assertEqual(method, "CANCEL")
        self.assertEqual(cal["method"], "CANCEL")
        self.assertEqual(vevent["status"], "CANCELLED")
        self.assertEqual(str(vevent["uid"]), booking.UID())

    def test_refuse_email_removes_the_appointment(self):
        self.enable("refuse")
        booking = self.create_booking()
        api.content.transition(booking, "refuse")

        method, cal = get_invite(self.last_message())
        self.assertEqual(method, "CANCEL")
        self.assertEqual(get_vevent(cal)["status"], "CANCELLED")

    def test_move_email_updates_the_appointment(self):
        self.enable("submit")
        self.folder_prenotazioni.notify_on_move = True
        booking = self.create_booking()
        _, first = get_invite(self.last_message())

        with freeze_time("2023-05-22 11:00:00", ignore=["ZODB", "transaction"]):
            notify(MovedPrenotazione(booking))
        method, moved = get_invite(self.last_message())

        self.assertEqual(method, "REQUEST")
        self.assertEqual(get_vevent(moved)["uid"], get_vevent(first)["uid"])
        # clients apply the update only if SEQUENCE grows
        self.assertGreater(get_vevent(moved)["sequence"], get_vevent(first)["sequence"])

    def test_reminder_has_no_invite(self):
        from redturtle.prenotazioni.events import BookingReminderEvent

        notify(BookingReminderEvent(self.create_booking()))
        self.assertEqual(get_invite(self.last_message()), (None, None))

    def test_without_registry_record_the_ics_is_a_plain_attachment(self):
        del api.portal.get_tool("portal_registry").records[
            "redturtle.prenotazioni.send_calendar_invite"
        ]
        self.enable("submit")
        self.folder_prenotazioni.email_responsabile = ["admin@test.com"]
        self.create_booking()

        self.assertEqual(len(self.mailhost.messages), 2)
        for data in self.mailhost.messages:
            message = email.message_from_bytes(data)
            self.assertEqual(get_invite(message), (None, None))
            attachment = get_ics_attachment(message)
            self.assertNotIn(b"METHOD:", attachment.get_payload(decode=True))

    # --- email to the managers ---

    def test_managers_email_is_a_request_invite_for_them(self):
        self.folder_prenotazioni.email_responsabile = ["admin@test.com"]
        self.create_booking()

        method, cal = get_invite(self.last_message())
        self.assertEqual(method, "REQUEST")
        self.assertEqual(attendees(get_vevent(cal)), ["mailto:admin@test.com"])

    def test_managers_cancel_email_removes_the_appointment(self):
        self.folder_prenotazioni.email_responsabile = ["admin@test.com"]
        booking = self.create_booking()
        api.content.transition(booking, "cancel")

        message = self.last_message()
        self.assertIn("Booking canceled", message["Subject"])
        method, cal = get_invite(message)
        self.assertEqual(method, "CANCEL")
        self.assertEqual(str(get_vevent(cal)["uid"]), booking.UID())

    # --- the iCalendar itself ---

    def rome_booking(self):
        booking = self.create_booking()
        rome = pytz.timezone("Europe/Rome")
        booking.booking_date = rome.localize(datetime(2023, 5, 23, 8, 0))
        booking.booking_expiration_date = rome.localize(datetime(2023, 5, 23, 8, 30))
        return booking

    def test_download_ics_is_not_an_invite(self):
        """The .ics downloaded from the site must not change"""
        booking = self.rome_booking()
        data = construct_icalendar(booking, [booking]).to_ical()
        self.assertNotIn(b"METHOD:", data)
        self.assertNotIn(b"ATTENDEE", data)

    def test_vtimezone_is_defined_for_the_used_tzid(self):
        booking = self.rome_booking()
        data = construct_icalendar(
            booking,
            [booking],
            method=ITIP_REQUEST,
            attendees=[("jdoe@redturtle.it", "foo")],
        ).to_ical()
        self.assertIn(b"DTSTART;TZID=Europe/Rome:20230523T080000", data)
        self.assertIn(b"BEGIN:VTIMEZONE", data)
        self.assertIn(b"TZID:Europe/Rome", data)
