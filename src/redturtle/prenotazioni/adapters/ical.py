# -*- coding: utf-8 -*-
from Acquisition import aq_inner
from plone import api
from plone.app.event.base import default_timezone
from plone.app.event.ical.exporter import add_to_zones_map
from plone.app.event.ical.exporter import ICalendarEventComponent
from plone.app.event.ical.exporter import PRODID
from plone.app.event.ical.exporter import VERSION
from plone.event.interfaces import IICalendar
from plone.event.interfaces import IICalendarEventComponent
from plone.registry.interfaces import IRegistry
from plone.stringinterp.interfaces import IContextWrapper
from plone.stringinterp.interfaces import IStringSubstitution
from redturtle.prenotazioni import _
from zope.annotation.interfaces import IAnnotations
from zope.component import getAdapter
from zope.component import getUtility
from zope.interface import implementer

import icalendar
import time

ITIP_REQUEST = "REQUEST"
ITIP_CANCEL = "CANCEL"
ITIP_PUBLISH = "PUBLISH"


def ical_sequence(booking):
    """SEQUENCE value for the iTIP messages about this booking.

    Calendar clients apply an update (moved / cancelled booking) for an UID
    they already have only if its SEQUENCE is greater than the stored one.
    Instead of storing a counter we use the seconds elapsed since the booking
    creation: it always grows from one email to the next one, it doesn't need
    any write on the booking and it stays a small integer.
    """
    created = booking.created()
    if not created:
        return 0
    return max(0, int(time.time() - created.timeTime()))


def add_vtimezones(cal, tzmap):
    """Add the VTIMEZONE components needed by the TZIDs used in the events.

    Same code of plone.app.event.ical.exporter.construct_icalendar, that we
    can't reuse because it only handles IEvent objects. Without a VTIMEZONE
    a DTSTART;TZID=... is not valid (RFC 5545) and strict clients
    (Zimbra/Carbonio, Outlook) can discard the event.
    """
    for tzid, transitions in tzmap.items():
        cal_tz = icalendar.Timezone()
        cal_tz.add("tzid", tzid)
        cal_tz.add("x-lic-location", tzid)

        for transition, tzinfo in transitions.items():
            if tzinfo["dst"]:
                cal_tz_sub = icalendar.TimezoneDaylight()
            else:
                cal_tz_sub = icalendar.TimezoneStandard()

            cal_tz_sub.add("tzname", tzinfo["name"])
            cal_tz_sub.add("dtstart", transition)
            cal_tz_sub.add("tzoffsetfrom", tzinfo["tzoffsetfrom"])
            cal_tz_sub.add("tzoffsetto", tzinfo["tzoffsetto"])
            cal_tz.add_component(cal_tz_sub)
        cal.add_component(cal_tz)


def construct_icalendar(context, bookings, method=None, attendees=None):
    """Returns an icalendar.Calendar object.

    :param context: A content object, which is used for calendar details like
                    Title and Description. Usually a container, collection or
                    the event itself.

    :param bookings: The list of bookings objects, which are included in this
                   calendar.

    :param method: optional iTIP method (ITIP_REQUEST or ITIP_CANCEL). When
                   set, the calendar is an invitation (RFC 5546) and not a
                   simple event to import: email clients will add, update or
                   remove the appointment in the recipient calendar.

    :param attendees: list of (email, common name) of the invitation
                      recipients. Mandatory for a valid iTIP REQUEST/CANCEL.
    """
    cal = icalendar.Calendar()
    cal.add("prodid", PRODID)
    cal.add("version", VERSION)
    if method:
        cal.add("method", method)

    cal_tz = default_timezone(context)
    if cal_tz:
        cal.add("x-wr-timezone", cal_tz)

    tzmap = {}
    if not getattr(bookings, "__getitem__", False):
        bookings = [bookings]
    for booking in bookings:
        for dt in (booking.booking_date, booking.booking_expiration_date):
            tzid = getattr(getattr(dt, "tzinfo", None), "zone", None)
            if tzid:
                tzmap = add_to_zones_map(tzmap, tzid, dt)

        vevent = IICalendarEventComponent(booking).to_ical()
        if method:
            vevent.add("sequence", ical_sequence(booking))
            vevent.add("status", "CANCELLED" if method == ITIP_CANCEL else "CONFIRMED")
            if method == ITIP_PUBLISH:
                attendees = []
            for email, name in attendees or []:
                parameters = {
                    "ROLE": "REQ-PARTICIPANT",
                    "PARTSTAT": "NEEDS-ACTION",
                    "RSVP": "FALSE",
                }
                if name:
                    parameters["CN"] = name
                vevent.add("attendee", f"MAILTO:{email}", parameters=parameters)
        cal.add_component(vevent)

    add_vtimezones(cal, tzmap)
    return cal


@implementer(IICalendarEventComponent)
class ICalendarBookingComponent(ICalendarEventComponent):
    def __init__(self, context):
        self.context = context
        self.event = self.context
        self.ical = icalendar.Event()

    @property
    def parent(self):
        return self.context.getPrenotazioniFolder()

    @property
    def dtstart(self):
        return {"value": self.context.booking_date}

    @property
    def dtend(self):
        return {"value": self.context.booking_expiration_date}

    @property
    def summary(self):
        # XXX: `api.portal.translate` raise Unauthorized exception
        # Module Products.PythonScripts.PythonScript, line 338, in _exec
        # Module script, line 19, in translate
        # <FSPythonScript at /Plone/cartella-prenotazioni/2023/37/1//translate>
        # Line 19
        # Module Products.CMFPlone.TranslationServiceTool, line 47, in translate
        # Module Shared.DC.Scripts.Bindings, line 199, in __getattr__
        # Module Shared.DC.Scripts.Bindings, line 205, in __you_lose
        # AccessControl.unauthorized.Unauthorized: <exception str() failed>
        annotations = IAnnotations(self.context.REQUEST)

        is_manager_notification = annotations.get("ical_manager_notification", False)
        title_label = self.parent.title
        if is_manager_notification:
            title_label = f"{self.context.title} [{title_label}]"
        title = api.portal.translate(
            _(
                "ical_booking_label",
                default="Booking for ${title}",
                mapping={"title": title_label},
            )
        )
        return {"value": title}

    @property
    def url(self):
        return {
            "value": getAdapter(
                IContextWrapper(self.context),
                IStringSubstitution,
                "booking_print_url",
            )()
        }

    @property
    def location(self):
        return {"value": getattr(self.parent, "complete_address", "")}

    @property
    def contact(self):
        email = getattr(self.parent, "pec", "")
        if not email:
            registry = getUtility(IRegistry)
            record = registry.records.get("plone.email_from_address", None)
            if record:
                email = record.value
        return {"value": email}

    @property
    def uid(self):
        return {"value": self.context.UID()}

    @property
    def organizer(self):
        return {
            "value": "MAILTO:{}".format(self.contact.get("value", "")),
            "parameters": {"CN": self.parent.title},
        }

    def to_ical(self):
        # TODO: event.text
        ical_add = self.ical_add
        ical_add("dtstamp", self.dtstamp)
        ical_add("created", self.created)
        ical_add("last-modified", self.last_modified)
        ical_add("uid", self.uid)
        ical_add("url", self.url)
        ical_add("summary", self.summary)
        ical_add("description", self.description)
        ical_add("dtstart", self.dtstart)
        ical_add("dtend", self.dtend)
        ical_add("location", self.location)
        ical_add("contact", self.contact)
        ical_add("organizer", self.organizer)
        return self.ical


@implementer(IICalendar)
def calendar_from_booking(context):
    """Booking adapter. Returns an icalendar.Calendar object from a Booking
    context.
    """
    context = aq_inner(context)
    return construct_icalendar(context, [context])
