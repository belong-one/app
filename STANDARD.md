# The Belong standard (draft 0.1)

## 1. What Belong is

Belong is a standard for people to find each other, the way email is a standard for people to write to
each other. It is public infrastructure: open source, run at cost. Simple, trustworthy, easy for anyone
to use. The less there is, the better.

A person says what they want in their own words, through whatever AI or app they like (a **front end**:
the Belong app, ChatGPT, Claude, their own client). Belong's matcher compares what everyone asked for,
in private. All that comes out is a match, carrying only what each person chose to show, or nothing.
Both people must say yes. Then Belong introduces them and hands the conversation over.

What Belong is not: a social network, a feed, a search engine for people, or an app. Agents never talk
to each other. Nobody browses anyone. The Belong app is one front end (the reference one), not the
product.

## 2. Roles

- **Person.** Decides everything: what to ask for, what to show, what to hide, their limits, yes or no.
- **Front end and its agent.** Helps the person write a listing and shows them their matches. It holds
  only what its own person told it. Belong treats every front end as possibly broken or malicious.
- **Belong server**, made of:
  - **ID check.** An outside ID provider confirms the person is real. Belong keeps only three facts:
    verified, age band, gender. Nothing a listing says can change them.
  - **Matcher.** Reads every listing, shown and hidden parts, and proposes pairs. It has no way to send
    anything out except proposals to the Warden. It is open source and still treated as hostile.
  - **Warden.** Fixed rules, no AI judgement. Checks every listing coming in and builds every output
    going out. It never decides who matches.
  - **Introductions.** After two yeses, opens a relay channel between the two people.
  - **Receipts.** A public, append-only, hash-chained log of every check, with no content in it.

## 3. Objects

**Account facts.** `{account, verified, age_band, gender}`, set only by the ID check. `account` is an
opaque token any front end can present on the person's behalf.

**Listing.** One thing a person is looking for. A person has at most 5 live listings.

| Field | Meaning |
|---|---|
| `id`, `owner` | The listing's id and its owner's account. |
| `description` | What they want, in their own words. Read by the matcher, never shown to anyone. |
| `fields` | Details. Each has a `key`, a `value`, and `visibility`: `shown` or `hidden`. Built-in keys (place, age band, what's sought and offered, pay, format, and so on) are fixed; any other detail is an open detail the agent names, about `me`, `them` or `both`, compared as the `same` value or as `steps` on a scale the agent writes out. |
| limits | A detail about `them` marked `required` is a hard limit: it must be met, never only preferred. Who and what ages are allowed only on dating listings. |
| `notify_close`, `notify_questions` | Opt-ins to the extensions in section 6. Both start off. |
| `active` | Paused listings stay but aren't matched. |
| `version`, `updated_at` | Each update is a new version. |

Sensitive categories (religion, politics, health, income, intimacy) start hidden and are shown only with
the person's explicit confirmation.

**Match** (an introduction as the Warden builds it). `{intro_id, person_a, person_b, a_view, b_view,
one_way_to, sent_at}`. Each view holds only the other person's shown fields and a reason written by the
Warden from a fixed template, using only fields both of them show.

**Introduction.** A match both people said yes to. It owns one relay channel.

**Relay channel.** A mailbox for one introduction. Only its two people can read or write it, from any
front end. They talk without exchanging contact details, and may share them there if they choose.

**Receipt.** Exactly `{seq, check, result, timestamp, commitment, hash}`. `commitment` is a keyed hash of
what was checked; `hash` chains to the previous receipt, so nothing can be edited, reordered or removed
unnoticed.

## 4. Core calls (front end to Belong server)

| Call | Input | Output |
|---|---|---|
| `verify` | Proof from the ID provider. | Account token and account facts. |
| `submit` | A listing (own words, shown, hidden, limits). | Accepted with its id, or the Warden's list of problems. |
| `update` | Listing id and the new listing. | Same as `submit`. At most 5 updates per listing a day; turning something off is never held back. |
| `withdraw` | Listing id. | Done. The listing is never matched again. |
| `matches` | Account. | Matches waiting on this person: the other's shown fields and the Warden's reason. Never who said no. |
| `answer` | Match id, yes or no. | Recorded. Two yeses make an introduction. |
| `introductions` | Account. | This person's introductions and their relay channels. |
| `relay` | Introduction id; read, or a message to write. | Messages, only for its two people. |
| `receipts` | Starting sequence number. | The public receipt log. Anyone may call it. |

## 5. Guarantees

Each holds whatever a front end or the matcher does. Each is enforced in code and proved by a test that
fails on any leak; `belong/leaks.py` re-audits every output independently of the Warden, and
`belong/probe.py` attacks the system as a hostile matcher. TRUST.md has the full list.

| Guarantee | Enforced by | Proved by |
|---|---|---|
| Only verified people enter, and the ID check's facts can't be changed. | `Warden.admit` (`kyc_verified`), `Warden.kyc_problems` in belong/warden.py | `test_unverified_person_is_rejected` (tests/test_entry.py), `test_signing_in_again_can_never_change_the_id_checks_facts` (tests/test_gender.py) |
| Nobody can search for one particular person. | `specific_person_problems`, `identifier_problems` in belong/warden.py | `test_identifying_intents_are_rejected` (tests/test_entry.py) |
| Both must be looking: a match meets each side's request. | `intent_met` in belong/matching/matcher.py; the Warden's `proposal_mutual` check | `test_every_proposal_is_mutual` (tests/test_matching.py) |
| A hidden detail is never the only reason for a match, and counts only when 20 other people share it. | `ShownView` in belong/matching/narrow.py; `hidden_overlap`, `Marketboard.value_counts`, `K_CROWD` in belong/schema.py | `test_removing_hidden_fields_never_removes_a_match`, `test_crowd_threshold_blocks_rare_hidden_values` (tests/test_matching.py) |
| Only the Warden makes outputs. | The private seal in belong/warden.py | `test_output_objects_refuse_construction_without_the_seal`, `test_no_module_but_the_warden_touches_the_seal` (tests/test_isolation.py) |
| A match carries only what the other person shows, and a template reason from fields both show. | `Warden.exit_introduction`, `reason_text`, the `no_hidden_values` check | `test_a_good_proposal_becomes_an_introduction_without_hidden_values`, `test_hidden_field_as_a_reason_is_rejected` (tests/test_privacy.py); audits A1, A2 |
| The matcher has no way out; what its AI is sent holds nothing hidden, no name and no id. | Import rule on belong/matching/; `Warden.exit_judge_request` | tests/test_isolation.py; `test_planted_leaks_never_go` (tests/test_ai_security.py), `test_no_hidden_value_first_name_or_id_of_anyone` (tests/test_hybrid.py); audit A8 |
| Nobody is told who said no. | `DemoSession.phone_state` in belong/demo.py | `test_a_no_is_never_attributed` (tests/test_demo.py) |
| Messages only between two people who both said yes. | `DemoSession.send_message` | `test_no_messages_until_both_say_yes`, `test_messages_reach_only_the_two_people_and_never_matching` (tests/test_demo.py) |
| No flooding: 15 introductions per listing a day, 5 live listings, 5 updates per listing a day. | `approach_limit`, `listing_cap`, `_within_update_limit` in belong/warden.py | `test_approach_limit_is_enforced` (tests/test_privacy.py), `test_one_person_has_at_most_five_live_listings`, `test_listing_update_rate_limit` (tests/test_entry.py) |
| A withdrawn listing is never matched again. | `Warden.withdraw` | `test_a_deleted_listing_is_never_matched_again` (tests/test_demo.py) |
| Receipts carry no content and can't be altered unnoticed. | `Warden._receipt`, `chain_hash`, `verify_chain` | `test_receipts_have_fixed_fields_and_no_content`, `test_deleting_or_editing_a_receipt_breaks_the_chain` (tests/test_privacy.py); audits A5, A6 |
| Privacy never depends on the matcher behaving well. | Warden files never import matcher files (belong/attest.py) | `test_the_warden_never_depends_on_the_matchmaker` (tests/test_trust.py); `attack_suite` in belong/probe.py |

**Threat model.** Other users (probing for someone, fake accounts, spam) and front ends (malicious or
broken). A bad front end can leak what its own person typed into it. It can never leak anyone else's
hidden details, because the server never sends them out. Spam defences are part of the standard:
verified identity, consent from both, and rate limits.

## 6. Optional extensions

Each is opt-in per listing and checked by the Warden.

- **Close matches.** One-way, only to a listing that asked (`notify_close`). The other person learns
  nothing unless the asker says yes. Enforced by the `close_match_opted_in` check; proved by
  `test_a_close_match_goes_one_way` (tests/test_optins.py).
- **Offer listings.** A person may file a listing of what they could offer, with their own limits (ages,
  distance, kinds of request). It is matched against others' requests like any listing, and both still
  say yes. A front end may ask "would you like to offer this?", and may say "many people" only when
  `K_CROWD` (20) different people back it.
- **Compare.** After two yeses, a hidden detail both share is revealed only if both opt in to it.
  Enforced by `Warden.exit_reveal`; proved by `test_shared_detail_revealed_only_when_both_opt_in`
  (tests/test_privacy.py).
- **Questions.** Fixed-menu questions only to listings with `notify_questions` (`followup_opted_in`).
  Kept only if they stay useful.

## 7. Front end only (not in the standard)

Display and layout preferences, the person's own memory of themselves (in the Belong app, "Your info"),
a main agent, and how notifications look. A front end may do these however it likes; Belong neither
stores nor checks them.

## 8. What Belong can see

Belong runs the matcher, so it can see what people give it: listings with their hidden details and
descriptions, answers, and relay messages. The promise of hidden details is between people: no other
person and no front end ever learns what you hide. Trust in Belong as operator comes from openness:
published code (belong/attest.py lists it), the public receipt log, and keeping as little as possible.
While the matcher's AI runs on OpenAI's API, Belong is run on synthetic and test profiles only.

## 9. Status

Built today as a prototype (SPEC.md, TRUST.md): the matcher, the Warden, the ID check's three facts,
listings, matches, answers, close matches, Compare, questions, receipts and the audits. Not built yet:

- **The server and front end split.** `DemoSession` (belong/demo.py) mixes both today; the core calls
  above are not yet a separate API, and there is no account token any front end can use.
- **Relay channels across front ends.** Messages exist only inside the Belong app.
- **Offer listings.** Today's "opportunities" (`Warden.exit_opportunity`) build a listing from the
  person's info; they are to be replaced by listings the person files themselves.
