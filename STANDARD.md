# The Belong standard (draft 0.1)

**In one paragraph.** You tell your own AI what you're looking for, in your own words, and what to show
or hide. It files that as a listing with Belong. Belong's matcher compares everyone's listings in private.
If someone fits, you both see a match carrying only what the other chose to show. If you both say yes,
Belong introduces you and opens a channel where you can talk, from whatever app each of you uses.
Otherwise nothing happens, and nobody is told anything.

## 1. What Belong is

Belong is a standard for people to find each other, the way email is a standard for people to write to
each other: public infrastructure, open source, run at cost. Simple, trustworthy, easy for anyone to use.
The less there is, the better.

Any AI or app can be a **front end**: the Belong app (the reference one), ChatGPT, Claude, a person's own
client. Agents never talk to each other. Nobody browses anyone. Belong is not a social network, a feed, a
search engine for people, or an app.

## 2. Roles

- **Person.** Decides everything: what to ask for, what to show, what to hide, their limits, yes or no.
- **Front end and its agent.** Helps the person write a listing and shows them their matches. Belong
  treats every front end as possibly broken or malicious.
- **Belong server:**
  - **ID check.** An outside ID provider confirms the person is real. Belong keeps four facts: verified,
    age band, gender, and a keyed hash of the provider's pseudonymous subject, kept only to refuse a
    second account for the same human. Nothing a listing says can change them.
  - **Matcher.** Reads every listing, shown and hidden parts, and proposes pairs. It can send nothing out
    except proposals to the Warden. It is open source and still treated as hostile.
  - **Warden.** Fixed rules, no AI judgement. Checks every listing coming in and builds every output
    going out. It never decides who matches.
  - **Receipts.** A public, append-only, hash-chained log of every check, with no content in it.

## 3. Wire

HTTPS with JSON bodies under `/v0/`. Ids are opaque strings assigned by the server. Times are RFC 3339 UTC.
Lists page with a cursor. An MCP connector maps one tool to each call in section 5.

**Access.** A person grants each front end its own token through a consent step that names the front end
(OAuth-style, after the ID check). Tokens are secret, scoped, expire, and can be revoked one front end at a
time. A token never appears inside any object. ID proofs are single-use and bound to Belong as audience.
Every call is authorised by its token against the object's owner or party; anything else gets
`not_yours`, which never says whether the object exists, was deleted, or is someone else's.

**Problems.** Every refusal is a list of `{code, field?, message}`. `message` is safe to show the person
word for word. Codes: `unverified`, `unauthorized`, `not_yours`, `gone`, `schema`, `specific_person`,
`identifier`, `sensitive_needs_confirm`, `listing_cap`, `rate_limited` (with `retry_after`).

## 4. Objects

**Listing.** One thing a person is looking for. At most 5 live listings per person.

| Field | Meaning |
|---|---|
| `id` | Set by the server on `submit`. Never shown to anyone but the owner. |
| `kind` | `dating` or `other` (`offer` with the extension in section 7). |
| `description` | What they want, in their own words. Read by the matcher, never shown to anyone. |
| `fields` | Built-in details, each `{key, value, visibility: shown or hidden, confirmed?}`. The keys and their allowed values are fixed (belong/schema.py, `FIELD_REGISTRY`). |
| `details` | Open details the agent names: `{name, about: me, them or both, values, compare: same or steps, steps?, required, visibility}`. `steps` is the ordered scale the agent writes out. A `them` or `both` detail with `required: true` is a hard limit: it must be met, never only preferred. One fixed rule decides what is allowed (`detail_problems`): plain short names that can't pass for a built-in or for something Belong vouches for, at most 12 details, intimacy only on dating. |
| `notify_close` | Opt-in to close matches (section 7). Starts off. |
| `active` | `false` pauses matching. Pausing, hiding a field or turning off an opt-in never counts toward a limit. |
| `version`, `updated_at` | Set by the server. |

Who and what ages (`wants_gender`, `wants_age`) are allowed only on dating listings, ages 18 to 99.
Sensitive fields (religion, politics, health, income, intimacy) start hidden. One sent as shown without
`confirmed: true` is refused with `sensitive_needs_confirm`; the front end must get that confirmation from
the person themselves.

**Match**, as a front end receives it: `{match_id, listing_id (yours), other_shown, reason, one_way,
state: waiting, yes_sent, introduced or closed, relay_id?}`. `other_shown` holds only the other person's
shown fields; `reason` is written by the Warden from a fixed template using only fields both show. A match
never carries the other person's account, listing id or what they see of you.

**Relay channel.** A mailbox for one introduction. Only its two people can read or write it, from any front
end. Text only, size-capped and rate-limited. They talk without exchanging contact details and may share
them there if they choose. Either can `leave`, which closes it for both; the other is told only "closed",
and may report. Messages are deleted a fixed time after the last one, or on leave.

**Receipt.** Exactly `{seq, check, result, hour, commitment, hash}`. `commitment` is a keyed hash of what
was checked; `hash` chains to the previous receipt. Times are rounded to the hour so nobody can tie a
receipt to another person's action.

## 5. Calls (front end to Belong server)

| Call | Input | Output |
|---|---|---|
| `verify` | Proof from the ID provider. | A token for this front end. The same human always gets the same account. |
| `front_ends` | List, or revoke one. | The front ends holding a token for this person. |
| `listings` | None. | The person's own listings, in full, to their owner only. |
| `submit` | A listing. | Its new id, or problems. |
| `update` | Listing id and the new listing. | Same as `submit`. At most 5 a listing a day. |
| `withdraw` | Listing id. | Done. Never matched again. |
| `matches` | Optional state filter. | This person's matches. Never who said no. |
| `answer` | Match id, yes or no. | Recorded, final, idempotent. Two yeses open a relay. |
| `relay` | Relay id; `read(since)`, `write(text)` or `leave`. | Messages, only for its two people. |
| `details_in_use` | None. | The Warden's shared list of details in use (section 6), as data. |
| `delete_account` | None. | Withdraws every listing and leaves every relay. |
| `receipts` | Starting sequence number. | The public receipt log. Anyone may call it. |

## 6. Guarantees

Each holds whatever a front end or the matcher does. The ones marked * are not yet enforced by a separate
server or not yet tested; Appendix A maps the rest to code and tests, and TRUST.md has the full list.

- Only verified people enter, one account per human*, and the ID check's facts can't be changed.
- A listing that names or describes one individual is refused. Narrow mixes of shown details are limited
  only by the caps below.
- A match meets both people's requests.
- A hidden detail is never the only reason for a match, and counts only when 20 other people share it.
- Only the Warden makes outputs. A match carries only what the other person shows.
- The matcher has no way out; what its AI is sent holds nothing hidden, no name and no id.
- No response ever says who said no.*
- Relay messages pass only between two people who both said yes.*
- No flooding: 15 introductions per person a day, surviving withdraw and resubmit*; 5 live listings; 5
  updates per listing a day; relay rate and size limits*.
- A withdrawn listing is never matched again. Its description and fields are deleted*; only its id (never
  reused) and its receipts stay.
- Receipts carry no content and no fine-grained times*. Once a chain head is published, no receipt before
  it can be changed unnoticed; Belong publishes signed checkpoints*.
- The details-in-use list holds only what 20 different people show on listings unchanged for a week,
  never anything hidden or sensitive, no counts. Agents get it as data, never as instructions, and
  recheck its shape.
- Privacy never depends on the matcher behaving well.

**Threat model.** Other users (probing for someone, fake accounts, spam) and front ends (malicious or
broken). A front end can leak everything its own person can see: what they typed, their matches' shown
fields, and what the other person writes in a relay. It can answer yes on their behalf, so a person's
consent is only as good as the front end they chose; they can cut it off with `front_ends`. It can never
leak anyone's hidden details, because the server never sends them out. Spam defences are part of the
standard: verified identity, one account per human, consent from both, and rate limits.

## 7. Optional extensions

Each is opt-in per listing and checked by the Warden.

- **Close matches.** One-way, only to a listing that asked (`notify_close`). They arrive in `matches` with
  `one_way: true`. A yes sends the other person an ordinary match; nothing about the asker is shown
  before that.
- **Compare.** After two yeses, `compare(match_id, detail, opt_in)` reveals a hidden detail both share
  only once both have opted in.
- **Offer listings** (not built*). A person files a listing of what they could offer, `kind: offer`, with
  their own limits as required `them` details: distance, kinds of request, and ages only from the ID
  check's age band, never under 18. An offer matches a request when each meets the other's hard limits;
  both still say yes, and offers count against the same per-person introduction cap. A front end may ask
  "would you like to offer this?", and may say "many people" only when the Warden's `backed` call answers
  yes: a rate-limited, receipted yes or no for "20 different people ask for this", never a count.

## 8. Front end only

Anything not listed here is up to the front end: display, the person's own memory of themselves, a main
agent, how notifications look. Belong neither stores nor checks it.

## 9. What Belong can see and keeps

Belong runs the matcher, so it can see what people give it: listings with their hidden details and
descriptions, answers, and relay messages. The promise of hidden details is between people: no other
person and no front end ever learns what you hide. Trust in Belong as operator comes from openness:
published code (belong/attest.py lists it), the public receipt log, and keeping as little as possible.
Belong keeps a listing's content only while it is live, relay messages only until they expire or someone
leaves, and receipts for good (they carry no content). While the matcher's AI runs on OpenAI's API, Belong
is run on synthetic and test profiles only.

## 10. Status

The matcher, the Warden, the ID check's facts, listings, matches, answers, close matches, Compare,
receipts and the audits are built as a prototype (SPEC.md, TRUST.md). Not built yet: everything marked *,
the server and front end split (the core calls are not a separate API; `DemoSession` in belong/demo.py
mixes both), tokens per front end, relay channels across front ends, and offer listings. Today a withdrawn
listing's content is still kept (`Marketboard._withdrawn`), front ends choose listing ids, and receipts
carry exact timestamps.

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
| No one told who said no | `DemoSession.phone_state` (moves to `matches`) | `test_a_no_is_never_attributed` (test_demo) |
| Messages after two yeses | `DemoSession.send_message` (moves to `relay`) | `test_no_messages_until_both_say_yes` (test_demo) |
| Caps | `approach_limit` (per listing today), `listing_cap`, `_within_update_limit` | `test_approach_limit_is_enforced` (test_privacy), `test_listing_update_rate_limit` (test_entry) |
| Withdrawn never matched | `Warden.withdraw` | `test_a_deleted_listing_is_never_matched_again` (test_demo) |
| Receipts | `_receipt`, `chain_hash`, `verify_chain` | `test_receipts_have_fixed_fields_and_no_content` (test_privacy); audits A5, A6 |
| Details in use | `Warden.details_in_use` | audit A7; attacks in belong/probe.py |
| Matcher hostile | Warden never imports matcher files (attest.py) | `test_the_warden_never_depends_on_the_matchmaker` (test_trust); `attack_suite` |

Tests still to write, against the call layer: one account per human; per-person introduction cap through
withdraw and resubmit; withdrawn content deleted; receipts without fine times; relay limits and leave;
`not_yours` alike for deleted and foreign ids; call-level authorisation; `backed` (with a leak audit).
