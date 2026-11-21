"""Counting the tokens Belong's agents use, for plans (SPEC §2; belong/plans.py holds the numbers).

One agent object serves every person, so it never keeps anyone's count itself. Each model call reports what it used
to the meter of the thread it runs on (charge), and the demo opens a meter around each turn it runs for a person
(metering) and adds what it read to that person's account afterwards. A turn run inside another (the main agent
starting a listing, whose own agent then replies) opens a meter of its own, so nothing is counted twice.

What a call used is what the model's own usage fields say (OpenAI's usage, Claude's usage), read strictly: a plain
whole number, never negative, else nothing. Prompt text the provider read from its cache (the same fixed instructions
sent again) counts a tenth of a token (CACHED_DIVISOR), as it is priced at about a tenth; everything else counts in
full. A call whose answer carries no usage at all is counted by estimate instead (characters sent and received,
divided by 4), as the rule-based agent's turns are, so no turn is ever free because a server didn't say.
"""
from __future__ import annotations

import json
import threading
from contextlib import contextmanager

CHARS_PER_TOKEN = 4
CACHED_DIVISOR = 10  # a prompt token read from the provider's cache counts as a tenth of one (rounded up)

_local = threading.local()


def count(value) -> int:
    """A token count from a model's usage, or 0 if it isn't a plain non-negative whole number."""
    return value if type(value) is int and 0 <= value < 10 ** 12 else 0


def estimate(*parts) -> int:
    """Tokens by estimate for what has no count of its own: the characters in these parts (text as it is, anything
    else as JSON) divided by CHARS_PER_TOKEN, rounded up, at least 1."""
    chars = 0
    for p in parts:
        if p is None:
            continue
        chars += len(p) if isinstance(p, str) else len(json.dumps(p, ensure_ascii=False, default=str))
    return max(1, -(-chars // CHARS_PER_TOKEN))


def cached(n: int) -> int:
    """What n prompt tokens read from the provider's cache count as: a tenth, rounded up."""
    return -(-n // CACHED_DIVISOR)


def openai_tokens(response, sent) -> int:
    """What one Chat Completions call used: its usage's total_tokens or prompt plus completion tokens, whichever is
    more, with the prompt's cached tokens (prompt_tokens_details.cached_tokens, never more than the prompt) counting a
    tenth; or by estimate from what was sent and the answer when it carries no usage."""
    usage = response.get("usage") if isinstance(response, dict) else None
    if isinstance(usage, dict):
        prompt = count(usage.get("prompt_tokens"))
        total = max(count(usage.get("total_tokens")), prompt + count(usage.get("completion_tokens")))
        details = usage.get("prompt_tokens_details")
        hit = min(prompt, count(details.get("cached_tokens"))) if isinstance(details, dict) else 0
        return total - hit + cached(hit)
    return estimate(sent, response)


def claude_tokens(response, sent) -> int:
    """What one Messages call used: input and output tokens and what was written to the prompt cache, in full, and what
    was read from it at a tenth; or by estimate from what was sent and the answer's text when it carries no usage."""
    usage = getattr(response, "usage", None)
    if usage is not None:
        return sum(count(getattr(usage, k, 0)) for k in ("input_tokens", "output_tokens",
                                                        "cache_creation_input_tokens")) + \
            cached(count(getattr(usage, "cache_read_input_tokens", 0)))
    text = "".join(getattr(b, "text", "") or json.dumps(getattr(b, "input", {}), default=str)
                   for b in (getattr(response, "content", None) or []))
    return estimate(sent, text)


class Meter:
    """What the model calls of one turn used, in tokens."""

    def __init__(self):
        self.tokens = 0


@contextmanager
def metering():
    """A meter for the calls this thread makes until the block ends (the innermost one counts them)."""
    stack = getattr(_local, "stack", None)
    if stack is None:
        stack = _local.stack = []
    meter = Meter()
    stack.append(meter)
    try:
        yield meter
    finally:
        stack.remove(meter)


def charge(tokens: int) -> None:
    """A model call's tokens, onto this thread's innermost meter (none open: nobody's turn, so nobody's count)."""
    stack = getattr(_local, "stack", None)
    if stack:
        stack[-1].tokens += count(tokens)
