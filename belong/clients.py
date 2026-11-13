"""The registered AI clients (SPEC §2, the doors): a published, fixed list of the AI front ends of Google, Anthropic,
OpenAI and xAI that may open an account for their user without solving a compute puzzle (doors.ProofOfWork).

Pure data, nothing else. A client is known by its id and by where its sign-in comes back to (its redirect hosts),
never by the name it gives itself: a client calling itself "OpenAI" from any other place is an unknown client and pays
the compute puzzle like any other. Being on this list is a door policy (one weak gate among three), not a claim that
Belong trusts these companies with anything: what a person writes there passes through that company (the connector's
notice), and every listing still passes the Warden's checks.

Simulated in the demo: no OAuth runs, and the connector mockup (/connector) stands for one of these clients.
"""
from __future__ import annotations

# client id -> who makes it, the product's name, and the exact hosts its sign-in returns to (https only).
REGISTERED_CLIENTS = {
    "openai-chatgpt": {"maker": "OpenAI", "name": "ChatGPT", "redirect_hosts": ("chatgpt.com",)},
    "anthropic-claude": {"maker": "Anthropic", "name": "Claude", "redirect_hosts": ("claude.ai",)},
    "google-gemini": {"maker": "Google", "name": "Gemini", "redirect_hosts": ("gemini.google.com",)},
    "xai-grok": {"maker": "xAI", "name": "Grok", "redirect_hosts": ("grok.com",)},
}

# The client the demo's connector mockup stands for (server.chat_session), and where its sign-in comes back to.
DEMO_CLIENT = "openai-chatgpt"
DEMO_REDIRECT = "https://chatgpt.com/connector/oauth/callback"
