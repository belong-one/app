"""Plans and the numbers behind accounts (SPEC §2): every number the admin panel may change, with its default and the
range it must stay in. One place for them, so a check reads the same number the panel shows.

  Free     a daily allowance of tokens for Belong's agents (one pool per account), a notice once at WARN_AT percent,
           and a pause until the next day at 100%; matching, answering matches, messages and settings never stop.
           Verification is optional, for VERIFICATION_FEE.
  Monthly  MONTHLY_PRICE a month, verification included, and a high daily cap for extreme cases only.

Plans live on the account, never on the person on the board or in anything sent to anyone else. Payment is simulated
in the demo (nothing is charged), and so are the ID check and the text messages.
"""
from __future__ import annotations

PLANS = ("free", "monthly")

# name -> (default, smallest allowed, largest allowed). Whole numbers only.
NUMBERS = {
    "free_tokens_per_day": (50_000, 1_000, 10_000_000),  # Free: tokens a day for Belong's agents, per account
    "warn_at_percent": (90, 50, 99),  # the agent says once, in fixed words, that it will stop soon
    "monthly_price_usd": (9, 1, 100),  # Monthly, a month (simulated payment)
    "monthly_tokens_per_day": (2_000_000, 1_000, 100_000_000),  # Monthly's cap, for extreme cases only
    "verification_fee_usd": (3, 0, 50),  # the ID check, on Free (included with Monthly)
    # Leading zero bits a compute puzzle's answer must have (doors.ProofOfWork): each bit doubles the work. 20 is
    # about a second or a few in a browser.
    "pow_bits": (20, 8, 32),
    "pow_minutes": (10, 1, 60),  # how long a compute puzzle can be solved and used
    # Text messages (doors.SmsDoor, simulated): codes sent to one number a day, wrong codes before a number's code is
    # dropped, codes one phone (or sign-up link) may ask for a day, wrong codes it may type a day, and how long a code
    # works.
    "sms_sends_per_number_per_day": (3, 1, 20),
    "sms_wrong_codes_per_number": (5, 1, 20),
    "sms_starts_per_account_per_day": (3, 1, 20),
    "sms_wrong_codes_per_account_per_day": (10, 1, 50),
    "sms_code_minutes": (10, 1, 60),
}


class PlanError(ValueError):
    """A number the admin panel can't set (unknown, not a whole number, or out of its range)."""


def defaults() -> dict:
    """A fresh copy of every number at its default."""
    return {name: d for name, (d, _, _) in NUMBERS.items()}


def validated(changes, current: dict = None) -> dict:
    """current (defaults() when None) with these changes, every one checked: a known name, a whole number within its
    range, and Monthly's daily cap no lower than Free's allowance. Returns the new numbers; raises PlanError and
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
    return out
