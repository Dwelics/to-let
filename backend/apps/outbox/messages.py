"""Every message the outbox sends, by its template key (P4-I06, P4-I07; ADR-0010 D-59).

Code queues a message with a template key and its params (apps/outbox/service.enqueue). The
words are the copy deck's (docs/copy-deck-v1.md §5, §18 and §20); a real sender sends the
provider's approved template with the same words, in the person's language. Dev: the console
sender only writes the key to the log.

Template keys and their params
------------------------------
key                to      words (copy-deck key)    params (in the English body's order)
owner_check        owner   whatsapp.ping.body       name, bhk, area
owner_check_again  owner   whatsapp.ping2.body      name, bhk, area
owner_expired      owner   whatsapp.expired.body    name, bhk, area
owner_thanks       owner   whatsapp.reply.yes       (none)
owner_rented       owner   whatsapp.reply.rented    (none)
owner_call_me      owner   whatsapp.reply.call_me   (none)
owner_closed       owner   whatsapp.reply.closed    phone
seeker_alert       seeker  whatsapp.alert.body      search, count, link, stop
owner_shared       owner   whatsapp.shared.body     bhk, area, code
owner_shared_again owner   whatsapp.shared2.body    bhk, area, code
owner_shared_thanks owner  whatsapp.shared.thanks   (none)
owner_shared_checking owner whatsapp.shared.checking (none)
owner_shared_live  owner   whatsapp.shared.live     bhk, area
poster_live        owner   whatsapp.live.body       bhk, area, link, premium

- Every message's params also hold `lang`: "en" or "kn", the language of the template to send
  (the owner's or the seeker's own language). It is not a placeholder.
- Placeholders are named as in the copy deck ({name}, {bhk}, ...): a template can use named
  parameters; with numbered ones, {{1}} is the first name in the list above, and so on (the
  Kannada words put them in another order).
- Quick-reply buttons (owner_check, owner_check_again: three; owner_expired: two), each with
  the payload the webhook gets back when it is tapped:
      still_free  whatsapp.ping.yes       "Yes, still free"
      rented      whatsapp.ping.rented    "Rented out"
      call_me     whatsapp.ping.call_me   "Call me"   (not on owner_expired)
  If a sender sets no payloads, WhatsApp returns the button's words, which the webhook also
  understands (answer_for below).
- owner_shared, owner_shared_again (ADR-0011 D-62: someone else shared the owner's home):
      show_it   whatsapp.shared.yes       "Yes, show it"
      not_free  whatsapp.shared.not_free  "Not free now"
      not_mine  whatsapp.shared.not_mine  "Not my home"
  The owner may also write "YES <code>" from their own number (apps/posting/service.py).
  Either yes is answered: owner_shared_thanks when the home is shown at once,
  owner_shared_checking when it is not shown yet (a check asks for a person, or the video is
  still being made): never "it is on To-Let now" before it is. When such a home is shown
  later (a reviewer, or the checks once the video is ready), owner_shared_live says so.
- poster_live (D-68): an owner who posted their own home hears the moment it is shown, with
  its link, and where to ask for Premium (more people see it).
- Footer (owner_check, owner_check_again, owner_expired, seeker_alert): whatsapp.footer
  ("Reply STOP to stop these messages"); the webhook stops them when "STOP" comes back.
- The sender must return the provider's message id (WhatsApp: messages[0].id, "wamid...."): a
  button reply names the message it answers, and the webhook finds the home through it.
- `check`: a function asked again just before sending (apps/outbox/service.py). It returns a
  reason code when the message has no point any more (the owner answered meanwhile, the homes
  are not shown now), and the message is cancelled with that code; it may also bring a param
  up to date (the number of homes still shown).
"""

from __future__ import annotations

from dataclasses import dataclass

from django.conf import settings
from django.utils.module_loading import import_string

from apps.core.words import LANGUAGES, t

# The owner's answers (the buttons' payloads).
STILL_FREE, RENTED, CALL_ME = "still_free", "rented", "call_me"
ANSWERS = (STILL_FREE, RENTED, CALL_ME)
# The owner's answers about a home someone else shared (ADR-0011 D-62).
SHOW_IT, NOT_FREE, NOT_MINE = "show_it", "not_free", "not_mine"
SHARED_ANSWERS = (SHOW_IT, NOT_FREE, NOT_MINE)


@dataclass(frozen=True)
class Button:
    payload: str  # what the webhook gets back when the button is tapped
    words: str  # the copy-deck key of the button's text (at most 25 characters)


@dataclass(frozen=True)
class MessageKind:
    words: str  # the copy-deck key of the body
    params: tuple[str, ...] = ()  # its placeholders, in the English body's order
    buttons: tuple[Button, ...] = ()
    footer: str = ""  # the copy-deck key of the footer
    check: str = ""  # dotted path: function(message) -> a reason code to cancel, or None


YES = Button(STILL_FREE, "whatsapp.ping.yes")
SAID_RENTED = Button(RENTED, "whatsapp.ping.rented")
PLEASE_CALL = Button(CALL_ME, "whatsapp.ping.call_me")
OWNER_ASK = ("name", "bhk", "area")
STILL_DUE = "apps.listings.owner_check.still_due"

OWNER_CHECK = "owner_check"
OWNER_CHECK_AGAIN = "owner_check_again"
OWNER_EXPIRED = "owner_expired"
OWNER_THANKS = "owner_thanks"
OWNER_RENTED = "owner_rented"
OWNER_CALL_ME = "owner_call_me"
OWNER_CLOSED = "owner_closed"
SEEKER_ALERT = "seeker_alert"
# A tenant or neighbour shared the owner's home (ADR-0011 D-62): is it yours, and free?
OWNER_SHARED = "owner_shared"
OWNER_SHARED_AGAIN = "owner_shared_again"
OWNER_SHARED_THANKS = "owner_shared_thanks"  # the yes: shown at once
OWNER_SHARED_CHECKING = "owner_shared_checking"  # the yes: shown after a check
OWNER_SHARED_LIVE = "owner_shared_live"  # ... and now it is shown
POSTER_LIVE = "poster_live"  # an owner's own post is shown (D-68)
# The messages that ask an owner about a home: a button tapped on them is an answer.
OWNER_ASKS = (OWNER_CHECK, OWNER_CHECK_AGAIN, OWNER_EXPIRED)
SHARED_ASKS = (OWNER_SHARED, OWNER_SHARED_AGAIN)
SHOW = Button(SHOW_IT, "whatsapp.shared.yes")
SAID_NOT_FREE = Button(NOT_FREE, "whatsapp.shared.not_free")
SAID_NOT_MINE = Button(NOT_MINE, "whatsapp.shared.not_mine")
SHARED_ASK = ("bhk", "area", "code")  # no name: a stranger gave the number
STILL_WAITING = "apps.posting.service.still_waiting"

KINDS: dict[str, MessageKind] = {
    OWNER_CHECK: MessageKind(
        "whatsapp.ping.body",
        OWNER_ASK,
        (YES, SAID_RENTED, PLEASE_CALL),
        "whatsapp.footer",
        STILL_DUE,
    ),
    OWNER_CHECK_AGAIN: MessageKind(
        "whatsapp.ping2.body",
        OWNER_ASK,
        (YES, SAID_RENTED, PLEASE_CALL),
        "whatsapp.footer",
        STILL_DUE,
    ),
    OWNER_EXPIRED: MessageKind(
        "whatsapp.expired.body", OWNER_ASK, (YES, SAID_RENTED), "whatsapp.footer", STILL_DUE
    ),
    OWNER_THANKS: MessageKind("whatsapp.reply.yes"),
    OWNER_RENTED: MessageKind("whatsapp.reply.rented"),
    OWNER_CALL_ME: MessageKind("whatsapp.reply.call_me"),
    OWNER_CLOSED: MessageKind("whatsapp.reply.closed", ("phone",)),
    OWNER_SHARED: MessageKind(
        "whatsapp.shared.body",
        SHARED_ASK,
        (SHOW, SAID_NOT_FREE, SAID_NOT_MINE),
        "whatsapp.footer",
        STILL_WAITING,
    ),
    OWNER_SHARED_AGAIN: MessageKind(
        "whatsapp.shared2.body",
        SHARED_ASK,
        (SHOW, SAID_NOT_FREE, SAID_NOT_MINE),
        "whatsapp.footer",
        STILL_WAITING,
    ),
    OWNER_SHARED_THANKS: MessageKind("whatsapp.shared.thanks"),
    OWNER_SHARED_CHECKING: MessageKind("whatsapp.shared.checking"),
    OWNER_SHARED_LIVE: MessageKind("whatsapp.shared.live", ("bhk", "area")),
    POSTER_LIVE: MessageKind("whatsapp.live.body", ("bhk", "area", "link", "premium")),
    SEEKER_ALERT: MessageKind(
        "whatsapp.alert.body",
        ("search", "count", "link", "stop"),
        footer="whatsapp.footer",
        check="apps.seeker.alerts.still_shown",
    ),
}


def kind_of(template: str) -> MessageKind | None:
    return KINDS.get(template)


def recheck(message) -> str | None:
    """Just before sending: the template's check (if it has one). A reason code = don't send."""
    kind = KINDS.get(message.template)
    if kind is None or not kind.check:
        return None
    return import_string(kind.check)(message)


def _plain(text: str) -> str:
    return " ".join(str(text or "").split()).casefold()


def shared_answer_for(payload: str, text: str = "") -> str | None:
    """The owner's answer about a shared home, from a tapped button (payload or words)."""
    code = str(payload or "").split(":", 1)[0].strip()
    if code in SHARED_ANSWERS:
        return code
    for said in (payload, text):
        plain = _plain(said)
        if not plain:
            continue
        for button in (SHOW, SAID_NOT_FREE, SAID_NOT_MINE):
            if any(plain == _plain(t(button.words, lang)) for lang in LANGUAGES):
                return button.payload
    return None


def answer_for(payload: str, text: str = "") -> str | None:
    """The owner's answer from a tapped button: our payload ("still_free"; also "still_free:..."),
    else the button's words in either language (a sender that set no payloads)."""
    code = str(payload or "").split(":", 1)[0].strip()
    if code in ANSWERS:
        return code
    for said in (payload, text):
        plain = _plain(said)
        if not plain:
            continue
        for button in (YES, SAID_RENTED, PLEASE_CALL):
            if any(plain == _plain(t(button.words, lang)) for lang in LANGUAGES):
                return button.payload
    return None


def site_url() -> str:
    """The website's address for links in messages: SITE_URL, else the first trusted origin,
    else https://<first allowed host> (http://localhost:8000 on a laptop)."""
    if settings.SITE_URL:
        return settings.SITE_URL.rstrip("/")
    if settings.CSRF_TRUSTED_ORIGINS:
        return settings.CSRF_TRUSTED_ORIGINS[0].rstrip("/")
    host = (settings.ALLOWED_HOSTS or ["localhost"])[0].lstrip(".")
    if settings.DEBUG or host in ("localhost", "127.0.0.1", "*", ""):
        return "http://localhost:8000"
    return f"https://{host}"
