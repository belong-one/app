"""The actions a person's own phone can call (SPEC §2, "The web app"; §6.4, "Your own AI's tools"; §2, "Badges").

One table, name -> function(session, body), shared by every caller that acts for a signed-in account: the web app's
POST /me/do/<action> (only the names in APP_PHONE_ACTIONS: app_action), the person's own AI's tools
(connected.Tools keeps only connected.TOOL_ACTIONS), and the account site's /me/badge/<step> (the badge_* entries).
Each runs on the account's own slot, which the server fills in (app_body), never one the body names (TRUST.md #134).
Not a published file (attest.OPEN_SOURCE), as server.py and connected.py aren't.
"""
from __future__ import annotations

# action -> function(session, body)
ACTIONS = {
    "new_listing": lambda s, b: s.new_listing(b.get("slot")),
    "set_birthday": lambda s, b: s.set_birthday(b.get("slot"), b.get("birthday")),
    "delete_listing": lambda s, b: s.delete_listing(b.get("slot"), b.get("listing_id")),
    "set_active": lambda s, b: s.set_active(b.get("slot"), b.get("listing_id"), b.get("active")),
    # Another day's introductions for a live listing, from its own "More matches" (DemoSession.more_matches).
    "more_matches": lambda s, b: s.more_matches(b.get("slot"), b.get("listing_id")),
    # "close": the app's one switch, close matches and questions together; "prefs": each flag (a connected AI's tool).
    "set_prefs": lambda s, b: s.set_prefs(b.get("slot"), b.get("listing_id"),
                                          {"notify_close": b["close"] is True, "notify_questions": b["close"] is True}
                                          if isinstance(b.get("close"), bool) else b.get("prefs")),
    "settings": lambda s, b: s.set_settings(b.get("slot"), b.get("settings")),
    # The person's profile icon's style, one of schema.AVATAR_STYLES (TRUST.md #138).
    "set_avatar": lambda s, b: s.set_avatar(b.get("slot"), b.get("style")),
    "message": lambda s, b: s.send_message(b.get("slot"), b.get("intro_id"), b.get("text")),
    "react": lambda s, b: s.react(b.get("slot"), b.get("intro_id"), b.get("index"), b.get("emoji")),
    "open_listing": lambda s, b: s.open_listing(b.get("slot"), b.get("listing_id")),
    "prefill": lambda s, b: s.prefill(b.get("slot"), b.get("text"), b.get("listing_id")),
    "visibility": lambda s, b: s.set_visibility(b.get("slot"), b.get("listing_id"), b.get("visibility"),
                                                b.get("confirmed")),
    # The person's own tap for a sensitive detail their connected AI asked to show (DemoSession.ai_request_shown).
    "confirm_shown": lambda s, b: s.confirm_shown(b.get("slot"), b.get("listing_id"), b.get("key"), b.get("yes")),
    "agent": lambda s, b: s.agent_message(b.get("slot"), b.get("text"), b.get("listing_id")),
    # Save draft, and a change kept on the profile (a detail sheet closed, the editor done): saved, then the person's
    # agent is told what changed so the rest of the profile can say the same (its turn runs off the lock), or the
    # phone offers that change in the other parts.
    "save_draft": lambda s, b: s.keep_change(b.get("slot"), b.get("draft") or {}, b.get("listing_id")),
    # Save changes / Start matching with the changes held on the profile since the last save: all of them in one save,
    # then the Warden's entry check, then the person's agent told once (DemoSession.save_profile, TRUST.md #34).
    "save_profile": lambda s, b: s.save_profile(b.get("slot"), b.get("listing_id"), b),
    # (live: their own tap on the web app, which right after a save puts what they take live with it; their connected
    # AI's answer never sends it, so it stays on the draft)
    "offers": lambda s, b: s.answer_offers(b.get("slot"), b.get("listing_id"), b.get("keys"), tapped=b.get("live") is True),
    # Their own tap past what their agent still asks before Start matching (schema.ASK_FIRST): its questions come off.
    "skip_questions": lambda s, b: s.skip_questions(b.get("slot"), b.get("listing_id"), b.get("seen")),
    "submit": lambda s, b: s.submit(b.get("slot"), b.get("listing") or {}, b.get("listing_id")),
    "answer": lambda s, b: s.answer_followup(b.get("slot"), b.get("question_id"), b.get("answer") or {},
                                             b.get("listing_id")),
    "decide": lambda s, b: s.decide(b.get("slot"), b.get("intro_id"), b.get("yes")),
    # The Belong tab beyond the person's listings (SPEC §6.1): their own info and its chat with their agent (off the lock,
    # as "agent" is), the suggestion and the opportunity cards.
    "tab_settings": lambda s, b: s.set_tab(b.get("slot"), b.get("settings")),
    "info_message": lambda s, b: s.info_message(b.get("slot"), b.get("text")),
    # The main agent (main_agent.py): off the lock, as "agent" is; it acts only through the methods above.
    # "_cards": set by the server, True only from the web app, whose chat draws the cards (never the request's own).
    "main_message": lambda s, b: s.main_message(b.get("slot"), b.get("text"), b.get("context"), b.get("_cards") is True),
    "suggest_ask": lambda s, b: s.suggest_ask(b.get("slot")),
    "app_opened": lambda s, b: s.app_opened(b.get("slot")),
    "info_visibility": lambda s, b: s.set_info_visibility(b.get("slot"), b.get("key"), b.get("visibility")),
    "info_remove": lambda s, b: s.remove_info(b.get("slot"), b.get("key"), b.get("value"), b.get("visibility")),
    "info_edit": lambda s, b: s.edit_info(b.get("slot"), b.get("key"), b.get("visibility"), b.get("values")),
    # A suggestion for their info from what a listing's agent heard them say about themselves: add it, or let it go.
    "info_accept": lambda s, b: s.accept_info_suggestion(b.get("slot"), b.get("key"), b.get("value")),
    "info_dismiss": lambda s, b: s.dismiss_info_suggestion(b.get("slot"), b.get("key"), b.get("value")),
    "dismiss_suggestion": lambda s, b: s.dismiss_suggestion(b.get("slot")),
    "start_suggested": lambda s, b: s.start_suggested(b.get("slot")),
    "dismiss_opportunity": lambda s, b: s.dismiss_opportunity(b.get("slot"), b.get("id")),
    "take_opportunity": lambda s, b: s.take_opportunity(b.get("slot"), b.get("id"), b.get("answers")),
    # A yes or no to the main agent's one question before opportunities are on (its buttons in the chat).
    "opportunity_ask": lambda s, b: s.answer_ask(b.get("slot"), b.get("yes")),
    # Private badges (badges.py; SPEC §2, "Badges"): a phone's own, through the account site's /me/badge/<step>.
    # Opening a code and declining record nothing. "_peer": the connection's address, always set by the server (never
    # the request's own), for the cap on failed invite codes per connection (badges.Attempts).
    "badge_preview": lambda s, b: s.badge_preview(b.get("slot"), b.get("code"), b.get("_peer")),
    "badge_accept": lambda s, b: s.badge_accept(b.get("slot"), b.get("code"), b.get("_peer")),
    "badge_decline": lambda s, b: s.badge_decline(b.get("slot")),
    "badge_leave": lambda s, b: s.badge_leave(b.get("slot"), b.get("number")),
    "badge_confirm": lambda s, b: s.badge_confirm(b.get("slot"), b.get("number")),
    # Public badges (badges.py, "Applying"): leave one held, or withdraw an application. Proof goes only through the web
    # app's own upload path (POST /me/proof), never through an action.
    "badge_public_leave": lambda s, b: s.badge_public_leave(b.get("slot"), b.get("ref")),
    # Turn a public badge they hold on (shown on their profile) or off (kept, never shown or used): at most
    # badges.ACTIVE_MAX on at once.
    "badge_public_active": lambda s, b: s.badge_public_active(b.get("slot"), b.get("ref"), b.get("active")),
    # Where they hold a badge they applied for (a country, and a region from its research's list when it asks one).
    "badge_public_place": lambda s, b: s.badge_public_place(b.get("slot"), b.get("ref"), b.get("country"),
                                                            b.get("region")),
}
# The actions that take the session's lock themselves, around the slow agent call (matched by identity).
UNLOCKED = {ACTIONS["agent"], ACTIONS["info_message"], ACTIONS["main_message"]}

# What the web app (app.belong.one/, POST /me/do/<action>) may do: exactly what a person's own phone can, for their own
# account (TRUST.md #134). Never signing up, verifying, paying or a plan (the account page's, through /auth/... and
# /me/plan/...), never the name or username (the account page's), and never a private badge's steps (/me/badge/...).
APP_PHONE_ACTIONS = frozenset({
    "new_listing", "open_listing", "delete_listing", "set_active", "more_matches", "set_prefs", "settings", "prefill", "agent",
    "save_draft", "save_profile", "offers", "skip_questions", "visibility", "confirm_shown", "submit", "answer", "decide", "message", "react",
    "tab_settings", "info_message", "info_edit", "info_visibility", "info_remove", "info_accept", "info_dismiss", "main_message",
    "dismiss_suggestion", "start_suggested", "suggest_ask", "dismiss_opportunity", "app_opened", "take_opportunity", "opportunity_ask",
    "set_birthday", "set_avatar", "badge_public_leave", "badge_public_place", "badge_public_active"})


def app_action(name):
    """The phone's action the web app may run under this name (APP_PHONE_ACTIONS), or None: any other name answers as
    an unknown route does."""
    return ACTIONS.get(name) if isinstance(name, str) and name in APP_PHONE_ACTIONS else None


def app_body(body: dict, slot: str, peer) -> dict:
    """A web app action's body, its slot the signed-in account's own (never one the body names) and its peer the
    server's."""
    return {**(body if isinstance(body, dict) else {}), "slot": slot, "_peer": peer, "_cards": True}
