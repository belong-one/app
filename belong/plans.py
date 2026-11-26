"""Plans and the numbers behind accounts (SPEC §2): every number the admin panel may change, with its default and the
range it must stay in. One place for them, so a check reads the same number the panel shows.

  Free     a daily allowance of tokens for Belong's agents (one pool per account), a notice once at WARN_AT percent,
           and a pause until the next day at 100%; matching, answering matches, messages and settings never stop.
           Verification is optional, for VERIFICATION_FEE.
  Monthly  MONTHLY_PRICE a month, verification included, and a high daily cap for extreme cases only.

Plans live on the account, never on the person on the board or in anything sent to anyone else. With Stripe keys,
payment is Stripe Checkout and the ID check Stripe Identity, both in Stripe's sandbox (payments.py), the amounts read
from these numbers when each Checkout is made; without them both are simulated (nothing is charged). Text messages
are always simulated.
"""
from __future__ import annotations

PLANS = ("free", "monthly")

# name -> (default, smallest allowed, largest allowed). Whole numbers only.
NUMBERS = {
    "free_tokens_per_day": (1_000_000, 1_000, 10_000_000),  # Free: tokens a day for Belong's agents, per account
    "warn_at_percent": (90, 50, 99),  # the agent says once, in fixed words, that it will stop soon
    "monthly_price_usd": (9, 1, 100),  # Monthly, a month (simulated payment)
    "monthly_tokens_per_day": (2_000_000, 1_000, 100_000_000),  # Monthly's cap, for extreme cases only
    "verification_fee_usd": (3, 0, 50),  # the ID check, on Free (included with Monthly)
    # Failed tries one paid ID check (or one Monthly's) allows on its one Stripe Identity session (payments.py).
    "id_check_tries": (3, 1, 10),
    # Leading zero bits a compute puzzle's answer must have (doors.ProofOfWork): each bit doubles the work. 20 is
    # about a second or a few in a browser.
    "pow_bits": (20, 8, 32),
    "pow_minutes": (10, 1, 60),  # how long a compute puzzle can be solved and used
    # Text messages (doors.SmsDoor, simulated): codes sent to one number a day, whoever asks (always more than one
    # asker may ask for, so no one asker can use a number's codes up), wrong codes before a number's code is dropped,
    # codes one phone (or sign-up link) may ask for a day, wrong codes it may type a day, and how long a code works.
    "sms_sends_per_number_per_day": (10, 2, 50),
    "sms_wrong_codes_per_number": (5, 1, 20),
    "sms_starts_per_account_per_day": (3, 1, 20),
    "sms_wrong_codes_per_account_per_day": (10, 1, 50),
    "sms_code_minutes": (10, 1, 60),
    # Signing in (accounts.py): a browser stays signed in this many days after its last visit, and never more than
    # session_max_days after signing in; and the caps on new kept accounts, an hour across the server and in all.
    "session_days": (30, 1, 90),
    "session_max_days": (180, 30, 365),
    "accounts_per_hour": (60, 1, 1000),
    "accounts_max": (2000, 10, 100_000),
    # Accounts opened on an AI's sign-in page (oauth.py) have caps of their own, so filling them never stops the app's
    # sign-ups (whose caps above count only the app's and the message channel's).
    "ai_accounts_per_hour": (20, 1, 1000),
    "ai_accounts_max": (500, 10, 100_000),
    # Public badges (badges.py, "Public badges"): different people who ask for a public badge before Belong reviews and
    # makes it; 1 for testing, a product default nearer K_CROWD later.
    "public_badge_interest": (1, 1, 10_000),
}


# What an agent says, in fixed words, when its person's agents near today's allowance (once a day) and when they reach
# it (they pause until the next real day: DemoSession._real_now, never the demo's clock that matching moves on). A
# chat entry carrying them is marked "plan_notice" ("warn" or "paused"), and on Free it offers Monthly ("subscribe":
# the phone's button for it). Never a number: what the person has used and has left is on their own phone
# (DemoSession.phone_state "usage").
NOTICE = {
    ("free", "warn"): "A heads-up: your agents have used most of today's allowance on Free, so they'll pause for the "
                      "rest of the day soon. Monthly keeps them going.",
    ("monthly", "warn"): "A heads-up: your agents have used most of today's limit, so they'll pause for the rest of "
                         "the day soon.",
    ("free", "paused"): "Your agents have used today's allowance on Free, so they're paused until tomorrow. Your "
                        "listings keep matching, and you can still answer matches, send messages and change settings. "
                        "Monthly keeps them going.",
    ("monthly", "paused"): "Your agents have used today's limit, so they're paused until tomorrow. Your listings keep "
                           "matching, and you can still answer matches, send messages and change settings.",
    # A Free account whose own daily allowance Belong set to 0 (Belong staff's person tools, daily_tokens's own): no
    # "until tomorrow", since tomorrow is the same, and no Monthly offer.
    ("free", "held"): "Belong has paused your agents for now. Your listings keep matching, and you can still answer "
                      "matches, send messages and change settings.",
}


def daily_tokens(numbers: dict, plan: str, own=None) -> int:
    """How many tokens a day an account on this plan has for Belong's agents. own: the account's own daily allowance,
    set for it by Belong staff (None: the plan's number), which applies on Free only; Monthly keeps its own cap."""
    if plan != "monthly" and own_applies(own):
        return own
    return numbers["monthly_tokens_per_day" if plan == "monthly" else "free_tokens_per_day"]


def own_applies(own) -> bool:
    """Is this an account's own daily allowance (a whole number from 0 to the largest Free allowance)?"""
    return isinstance(own, int) and not isinstance(own, bool) and 0 <= own <= NUMBERS["free_tokens_per_day"][2]


def held(plan: str, own=None) -> bool:
    """Is a Free account held at an own allowance of 0 (plans.NOTICE[("free", "held")])?"""
    return plan != "monthly" and own_applies(own) and own == 0


def warn_at(numbers: dict, plan: str, own=None) -> int:
    """The count at which the agent says, once that day, that it will stop soon."""
    return -(-daily_tokens(numbers, plan, own) * numbers["warn_at_percent"] // 100)


def notice(plan: str, kind: str, own=None) -> str:
    """The fixed words for a notice ("warn" or "paused"): a Free account held at 0 gets "held" for a pause."""
    if kind == "paused" and held(plan, own):
        return NOTICE[("free", "held")]
    return NOTICE[(plan, kind)]


class PlanError(ValueError):
    """A number the admin panel can't set (unknown, not a whole number, or out of its range)."""


def defaults() -> dict:
    """A fresh copy of every number at its default."""
    return {name: d for name, (d, _, _) in NUMBERS.items()}


def validated(changes, current: dict = None) -> dict:
    """current (defaults() when None) with these changes, every one checked: a known name, a whole number within its
    range, Monthly's daily cap no lower than Free's allowance, and more codes a day to one number than one sign-up may
    ask for. Returns the new numbers; raises PlanError and
    changes nothing otherwise."""
    if not isinstance(changes, dict):
        raise PlanError("Changes must be a set of names and numbers.")
    out = dict(current or defaults())
    for name, value in changes.items():
        if name not in NUMBERS:
            raise PlanError(f"{name} isn't one of the numbers that can be set.")
        if not isinstance(value, int) or isinstance(value, bool):
            raise PlanError(f"{name} must be a whole number.")
        _, low, high = NUMBERS[name]
        if not low <= value <= high:
            raise PlanError(f"{name} must be from {low:,} to {high:,}.")
        out[name] = value
    if out["monthly_tokens_per_day"] < out["free_tokens_per_day"]:
        raise PlanError("Monthly's daily cap can't be lower than Free's daily allowance.")
    if out["sms_sends_per_number_per_day"] <= out["sms_starts_per_account_per_day"]:
        raise PlanError("Codes to one number a day must be more than one sign-up may ask for, so no one sign-up can "
                        "use up a number's codes.")
    if out["session_max_days"] < out["session_days"]:
        raise PlanError("The longest a sign-in lasts can't be shorter than the days it lasts after a visit.")
    return out
