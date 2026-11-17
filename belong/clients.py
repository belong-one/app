"""The known AIs (SPEC §2, "Your own AI"; TRUST.md #1, #66, #67, #112): a published, fixed list of the AI front ends whose
own company documents where their sign-in returns and which client ids they use. OPEN SOURCE.

Pure data, nothing else. Every entry was read on its company's own documentation (each has its source) and nothing
there is guessed: an AI not listed here, or listed with something its company doesn't publish, is treated as any other.

What the list decides (oauth.py reads it):
  - how Belong's consent page names an AI ("Claude, by Anthropic"), only when the sign-in returns to one of that
    entry's own redirect addresses and the client is registered for it (oauth.redirect_known);
  - whether an error on the authorize request may be sent back to the AI (only to a known AI's own redirect);
  - whether a connection is "known" (it then skips the compute puzzle a new listing needs): only when the client is
    one of that entry's signing client ids AND every token request is signed with a key the company publishes
    (oauth.known_grant, jws.verify). Never by an AI's name, its id or where its sign-in returns alone: anyone can start
    a sign-in with a public client id and a company's redirect, and copy the code from their own browser.

An empty signing_client_ids means no connection from that AI is ever known: until a company publishes the signing
document it uses for Belong's kind of server, its users pay the puzzle like any other (never less safe, only slower).
Redirect patterns are matched only whole (re.fullmatch), never as a search.
"""
from __future__ import annotations

KNOWN_AIS = {
    "anthropic-claude": {
        "maker": "Anthropic", "name": "Claude",
        # Claude on the web, Desktop, mobile and Cowork all return here.
        "redirect_uris": ("https://claude.ai/api/mcp/auth_callback",),
        "redirect_patterns": (),
        "client_ids": (),
        # The signing client metadata document (an id ending in /confidential_client) is filled in only once
        # Anthropic's own documentation gives its address; until then no Claude connection is known.
        "signing_client_ids": (),
        "source": "https://claude.com/docs/connectors/building/authentication",
    },
    "openai-chatgpt": {
        "maker": "OpenAI", "name": "ChatGPT",
        "redirect_uris": ("https://chatgpt.com/connector_platform_oauth_redirect",),
        # A per-connector callback; the character set of its id isn't documented, so this bound is Belong's own.
        "redirect_patterns": (r"https://chatgpt\.com/connector/oauth/(?P<cb>[A-Za-z0-9_-]{1,64})",),
        "client_ids": ("https://chatgpt.com/oauth/client.json",),
        # A per-callback client id goes only with its own callback (the same cb).
        "client_id_patterns": (r"https://chatgpt\.com/oauth/(?P<cb>[A-Za-z0-9_-]{1,64})/client\.json",),
        # OpenAI publishes no signing document for ChatGPT's connectors: no ChatGPT connection is known.
        "signing_client_ids": (),
        "source": "https://developers.openai.com/apps-sdk/build/auth",
    },
}
# Not known, on purpose: Claude Code (its loopback redirects can be bound by any program on a computer), and Gemini and
# Grok (neither Google's nor xAI's own documentation publishes a redirect or client id for their custom connectors).
# Each connects as any other AI.
