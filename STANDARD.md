# The Belong standard (draft 0.2)

**In one paragraph.** You tell your own AI what you're looking for or offering, in your own words, and
what to show or hide. It files that as a listing with Belong, whose matcher compares everyone's listings.
If someone fits, you both see a match carrying only what the other chose to show. If you both say yes,
Belong hands each of you the other's private address for this one introduction and steps out. Otherwise
nothing happens, and nobody is told anything.

## 1. What Belong is

Belong is a standard for people to find each other, the way email is for writing to each other: public
infrastructure, open source, run at cost. Any AI or app can be a **front end**: the Belong app (the
reference one), ChatGPT, Claude, a person's own client. Nobody browses anyone.

## 2. Roles

- **Person.** Decides what to list, show and hide, and yes or no.
- **Front end and its agent.** Writes listings with the person, shows matches, carries conversations.
- **Belong server:**
  - **ID check.** An outside ID provider confirms the person is real. Belong keeps four facts: verified,
    age band, gender, and a keyed one-way hash of the provider's pseudonymous subject, used only to refuse
    a second account for the same human. Nothing a listing says, and no second sign-in, can change them.
  - **Matcher.** Reads every listing, hidden parts included; its only output is pairs proposed to the
    Warden. Open source, still treated as hostile.
  - **Warden.** Fixed rules, no AI judgement. Checks every listing in and builds every output out; never
    decides who matches.

## 3. Wire

HTTPS, JSON, under `/v0/`. Ids are opaque, server-assigned, never reused. Times are RFC 3339 UTC. An MCP
connector maps one tool to each call in section 5.

**Tokens and handles.** After the ID check, a person grants each front end its own token through a
consent step naming it (OAuth-style). Tokens are secret, scoped, expiring, revocable per front end, and
never inside any object. Ids are handles, not keys: each call is authorised by its token against
the object's owner or party, and anything else gets `not_yours`, which never says whether the object
exists, was withdrawn or is someone else's. ID proofs are single-use, with Belong as audience.

**Problems.** A refusal is a list of `{code, field?, message}`; `message` is safe to show the person.
Codes: `unverified`, `second_account`, `unauthorized`, `not_yours`, `gone` (your own withdrawn objects only), `schema`,
`specific_person`, `identifier`, `sensitive_needs_confirm`, `listing_cap`, `address`, `rate_limited`
(with `retry_after`).

## 4. Objects

**Listing.** Anything a person wants to list, looking for something or offering something, in their own
words. At most 5 live listings per person.

| Field | Meaning |
|---|---|
| `id` | Set by the server; shown only to the owner. |
| `kind` | `dating` or `other`. |
| `description` | Their own words. Read by the matcher, never shown. |
| `fields` | Built-in details, each `{key, value, visibility: shown or hidden, confirmed?}`. Keys and allowed values are fixed (belong/schema.py, `FIELD_REGISTRY`). |
| `details` | Open details the agent names: `{name, about: me, them or both, values, compare: same or steps, steps?, required, visibility}`. `required` on a `them` or `both` detail makes it a hard limit. One fixed rule decides what is allowed (`detail_problems`); at most 12. |
| `notify_close` | Opt-in to close matches (section 7). Starts off. |
| `active` | `false` pauses matching. |
| `version`, `updated_at` | Set by the server. |

Who and what ages (`wants_gender`, `wants_age`, 18 to 99) and intimacy go on dating listings only.
Sensitive fields (religion, politics, health, income, intimacy) start hidden; showing one needs the
person's own `confirmed: true`.

**Match**, as a front end receives it: `{match_id, listing_id (yours), other_shown, reason, one_way,
state: waiting, yes_sent, introduced or closed, their_address?}`. `other_shown` holds only what the other
person shows; `reason` is the Warden's fixed template over fields both show. A match never carries the
other person's account or listing id.

**Reach-me address.** An `https` URL the front end creates for one match: opaque, on a host many people
share, carrying no account id or name, never reused, revocable by its owner. It accepts
`POST {"text": ...}`. A front end that hosts nothing may use any provider (the reference app offers one).
Belong refuses a repeat, keeping only a keyed hash of each address it has taken.

**Receipt.** `{seq, check, result, timestamp, commitment, hash}`: one per check, no content. `commitment`
is a keyed hash of what was checked; `hash` chains to the previous receipt.

## 5. Calls (front end to Belong server)

| Call | Input | Output |
|---|---|---|
| `verify` | Proof from the ID provider. | A token for this front end, or `second_account`. |
| `front_ends` | List, or revoke one. | The front ends holding a token for this person. |
| `listings` | None. | The person's own listings. |
| `submit` | A listing. | Its id, or problems. |
| `update` | Listing id, new listing. | As `submit`; at most 5 a listing a day. |
| `withdraw` | Listing id. | Never matched again; content deleted. |
| `matches` | Optional state filter. | This person's matches. Never who said no. |
| `answer` | Match id, yes (with a reach-me address) or no. | Recorded, final, idempotent. |
| `close` | Match id; optional report (message text only if the reporter attaches it). | The other person sees only `closed`; the closer's front end revokes its address. |
| `details_in_use` | None. | The Warden's shared list, as data. |
| `receipts` | Starting sequence number. | This person's own receipts. |
| `delete_account` | None. | Withdraws every listing and closes every match. |

**Introductions.** Belong holds each address until both have said yes (deleting it unsent if the match
closes first), then puts the other's in each person's next `matches`, once, and deletes both. Messages
never pass through Belong; afterwards it handles only `close` and reports. Revoking an address ends all
messages to it.

## 6. Guarantees

Each holds whatever a front end or the matcher does. * means not yet built; Appendix A maps the rest to
code and tests.

- Only verified people enter, one account per human*, and the ID check's facts can't be changed.
- A listing that names or describes one individual is refused.
- A match meets both people's requests, hard limits included.
- A hidden detail is never the only reason for a match, and counts only when 20 other people share it.
- Only the Warden makes outputs; a match carries only what the other person shows.
- The matcher has no way out; its AI is sent nothing hidden, no name, no id.
- No response ever says who said no.
- Nobody gets a way to reach anyone until both said yes, and then only that one address, never one
  that links to another introduction or an account*.
- No flooding: 15 introductions per person a day (tunable), surviving withdraw and resubmit*; 5 live
  listings; 5 updates per listing a day.
- A withdrawn listing is never matched again, and its content is deleted*.
- Receipts carry no content, are append-only and hash-chained, and each person sees only their own*.
- The details-in-use list holds only what 20 different people show on listings unchanged for a week:
  nothing hidden or sensitive, no counts, given to agents as data, never as instructions.
- Privacy never depends on the matcher behaving well.

**Threat model.** Other users (probing for someone, fake accounts, spam) and front ends. A front end can
leak whatever its person can see and answer yes for them: consent is only as good as the front end chosen,
and `front_ends` cuts one off. It can never leak anyone else's hidden details: the server never sends them.

## 7. Optional extensions

Opt-in and checked by the Warden.

- **Close matches.** One-way, only to a listing with `notify_close`, arriving with `one_way: true`. A yes
  sends the other person an ordinary match; nothing about the asker is shown before.
- **Compare.** After two yeses, `compare(match_id, detail, opt_in)` reveals a hidden detail both share
  once both have opted in.

## 8. What Belong can see and keeps

Belong sees listings, hidden parts included, and answers; never messages. Trust in Belong as operator
comes from published code (belong/attest.py) and keeping little: the ID check's four facts while the account exists, a listing's content while it is live,
addresses until handed over (then only their keyed hashes), receipts for good.
Everything else (display, memory, notifications, chat) is up to the front end. While the matcher's AI
runs on OpenAI's API, Belong runs on synthetic and test profiles only.

## 9. Status

Built as a prototype (SPEC.md, TRUST.md): the matcher, the Warden, the ID check, listings, matches,
answers, close matches, Compare, receipts, the audits. Not built: everything marked *, the server and front
end split (`DemoSession` in belong/demo.py mixes both), tokens per front end, server-assigned ids, `close`
with reports, and the address handover, which replaces today's in-app messaging. A public receipt log and
proactive offers may come later.

## Appendix A. Where today's guarantees are enforced and proved

| Guarantee | Enforced by | Proved by |
|---|---|---|
| Verified only; facts fixed | `Warden.admit` (`kyc_verified`), `kyc_problems` | `test_unverified_person_is_rejected` (test_entry), `test_signing_in_again_can_never_change_the_id_checks_facts` (test_gender) |
| No one individual | `specific_person_problems`, `identifier_problems` | `test_identifying_intents_are_rejected` (test_entry) |
| Sensitive needs confirmation | `Warden.admit` (`sensitive_defaults`, `confirmed_shown`) | `test_sensitive_field_shown_without_confirmation_is_rejected` (test_entry) |
| Mutual | `intent_met`; `proposal_mutual` | `test_every_proposal_is_mutual` (test_matching) |
| Hidden never alone; crowd of 20 | `ShownView`, `hidden_overlap`, `K_CROWD` | `test_removing_hidden_fields_never_removes_a_match`, `test_crowd_threshold_blocks_rare_hidden_values` (test_matching) |
| Only the Warden; shown only | The seal; `exit_introduction`, `no_hidden_values` | test_isolation; `test_hidden_field_as_a_reason_is_rejected` (test_privacy); audits A1, A2 |
| No way out | Import rule; `exit_judge_request` | test_isolation; `test_planted_leaks_never_go` (test_ai_security); audit A8 |
| No one told who said no | `DemoSession.phone_state` | `test_a_no_is_never_attributed` (test_demo) |
| Contact only after two yeses | `DemoSession.send_message` (today's messaging) | `test_no_messages_until_both_say_yes` (test_demo) |
| Caps | `approach_limit`, `listing_cap`, `_within_update_limit` | `test_approach_limit_is_enforced` (test_privacy), `test_listing_update_rate_limit` (test_entry) |
| Withdrawn never matched | `Warden.withdraw` | `test_a_deleted_listing_is_never_matched_again` (test_demo) |
| Receipts | `_receipt`, `chain_hash`, `verify_chain` | `test_receipts_have_fixed_fields_and_no_content` (test_privacy); audits A5, A6 |
| Details in use | `Warden.details_in_use` | audit A7; attacks in belong/probe.py |
| Matcher hostile | Warden never imports matcher files (attest.py) | `test_the_warden_never_depends_on_the_matchmaker` (test_trust); `attack_suite` |

Tests still to write, against the call layer: one account per human; per-person cap through withdraw and
resubmit; withdrawn content deleted; addresses handed over once, never reused, never before two yeses, deleted unsent on close;
`close` tells the other only "closed"; `not_yours` alike for withdrawn and foreign ids; call-level
authorisation; receipts readable only by their owner.
