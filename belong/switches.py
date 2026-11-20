"""Server-side switches (SPEC §2): the one that turns text messages and the ID check on, and the one that turns the
message channel on (SPEC §6.3).

BELONG_VERIFY=on turns on everything that asks for or sends a text message code (the sign-up door doors.SmsDoor) and
everything about the ID check (Stripe Identity or its simulation, "Get verified", its fee, the Verified mark, verified
people only, staff verification). Anything else, the variable unset included, leaves them off: nothing asks for a phone
number or an identity document, nothing is sent, no route for them answers (the server answers as for an unknown
route), and no page, channel message or AI tool shows a Verified mark. Accounts then open through the compute puzzle
(schema.SIGN_UP_DOORS_WITHOUT_TEXTS), under the same caps on new accounts. Off is the default, so a deploy can never
turn them on by accident; stored verification data is kept untouched either way (TRUST.md #122).

strip_verify cuts the parts of a page or document that exist only while they are on: text between the markers
<!--#verify--> and <!--#/verify--> (or /*#verify*/ and /*#/verify*/ inside a script) is kept when on and taken out when
off, and text between <!--#noverify--> and <!--#/noverify--> the other way round. The markers themselves are always
taken out. Pure standard library."""
from __future__ import annotations

import os
import re

VERIFY_ENV = "BELONG_VERIFY"
CHANNEL_ENV = "BELONG_CHANNEL"

_OPEN, _CLOSE = r"(?:<!--|/\*)", r"(?:-->|\*/)"


def _markers(name: str):
    block = re.compile(_OPEN + r"#(no)?" + name + _CLOSE + r"(.*?)" + _OPEN + r"#/(?(1)no)" + name + _CLOSE, re.S)
    return block, re.compile(_OPEN + r"#/?(?:no)?" + name + _CLOSE)


_BLOCK, _STRAY = _markers("verify")
_CHANNEL_BLOCK, _CHANNEL_STRAY = _markers("channel")


def _on(environ, name: str) -> bool:
    env = os.environ if environ is None else environ
    return str(env.get(name, "")).strip().lower() == "on"


def verify_on(environ=None) -> bool:
    """Are text messages and the ID check on? Only when BELONG_VERIFY is exactly "on" (any case, spaces around it)."""
    return _on(environ, VERIFY_ENV)


def channel_on(environ=None) -> bool:
    """Is the message channel on? Only when BELONG_CHANNEL is exactly "on" (any case, spaces around it)."""
    return _on(environ, CHANNEL_ENV)


def _strip(text: str, on: bool, block, stray) -> str:
    out = block.sub(lambda m: m.group(2) if (m.group(1) is None) == bool(on) else "", text)
    return stray.sub("", out)


def strip_verify(text: str, on: bool) -> str:
    """The text with each marked part kept or taken out (see the module's docstring), and every marker gone."""
    return _strip(text, on, _BLOCK, _STRAY)


def strip_channel(text: str, on: bool) -> str:
    """The text with each part marked for the message channel kept or taken out, and every such marker gone."""
    return _strip(text, on, _CHANNEL_BLOCK, _CHANNEL_STRAY)
