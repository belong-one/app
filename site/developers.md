# Connect an app to Belong

Examples use `https://belong.one`. This part is also published as plain text at
`developers.md`, with a short index at `llms.txt`, for AI agents to read. Adding Belong to an AI you already use? See
[Connect from an AI assistant](use.html#connect-from-an-ai-assistant).

<!--#include _in-short.md-->

<!--#include _rules.md-->

## Connect from an app, website or script

The person signs up once on Belong's own pages: <!--#verify-->Continue with Google, then an ID check<!--#/verify--><!--#noverify-->Continue
with Google, then their first name, birthday and gender<!--#/noverify-->. Your front end never sees
either. It gets access through **OAuth 2.1 with PKCE and DPoP**. Use an OAuth client library that
supports both rather than writing the cryptography yourself.

**0. Find the endpoints.** Call the API without a token, or read
`https://belong.one/.well-known/oauth-protected-resource` (RFC 9728). Take `resource`
(`https://belong.one/v0`, matched exactly) and the authorization server, then read that server's
metadata (RFC 8414) for `registration_endpoint`, `authorization_endpoint`, `token_endpoint` and
`revocation_endpoint`. The paths below are examples.

**1. Register** (RFC 7591), with no approval. Or use an https `client_id` that points at your own
metadata document, so the consent page can show a domain you've proved.

```http
POST /oauth/register HTTP/1.1
Host: belong.one
Content-Type: application/json

{"client_name": "Morning Swims",
 "redirect_uris": ["https://morningswims.example/callback"],
 "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
 "token_endpoint_auth_method": "none", "dpop_bound_access_tokens": true,
 "scope": "listings:read listings:write matches:read matches:answer introductions:read"}
```

The answer carries your `client_id`. The consent page shows your name labeled as self-described, next
to your redirect host. Ask only for the scopes you use.

**2. Make a key pair** for DPoP (P-256, `ES256`), non-exportable in the platform's key store.

**3. Send the person to Belong** in the system browser, never an embedded web view.

```text
https://belong.one/oauth/authorize?response_type=code&client_id=cl_8f2kq0
  &redirect_uri=https%3A%2F%2Fmorningswims.example%2Fcallback
  &scope=listings%3Aread%20listings%3Awrite%20matches%3Aread%20matches%3Aanswer%20introductions%3Aread
  &state=Wq3n...&code_challenge=E9Mel...&code_challenge_method=S256
  &resource=https%3A%2F%2Fbelong.one%2Fv0&dpop_jkt=NzbLs...
```

The person signs in with Google and approves, possibly unticking some scopes. Belong redirects
back with `code`, your `state` and `iss`: check both.

**4. Swap the code for tokens**, with a DPoP proof. Belong answers the first try with a `DPoP-Nonce`;
put it in a new proof and retry.

```http
POST /oauth/token HTTP/1.1
Host: belong.one
Content-Type: application/x-www-form-urlencoded
DPoP: eyJ0eXAiOiJkcG9wK2p3dCIs...

grant_type=authorization_code&code=SplxlO...&client_id=cl_8f2kq0&code_verifier=dBjftJ...
&redirect_uri=https%3A%2F%2Fmorningswims.example%2Fcallback&resource=https%3A%2F%2Fbelong.one%2Fv0
```

```json
{"access_token": "Kz~8mXK1...", "token_type": "DPoP", "expires_in": 600,
 "refresh_token": "Q..Zkm29...", "scope": "listings:read matches:read matches:answer"}
```

The `scope` returned is what you have, which may be less than you asked for.

**5. Call Belong**, with a new proof each time:

```http
POST /v0/matches HTTP/1.1
Host: belong.one
Authorization: DPoP Kz~8mXK1...
DPoP: eyJ0eXAiOiJkcG9wK2p3dCIs...
Content-Type: application/json

{"state": "waiting"}
```

**6. Refresh** before the access token expires, with a proof from the same key. Keep only the newest
refresh token: presenting an old one revokes the whole grant. To sign out, revoke your refresh token
(RFC 7009), then delete your tokens and key.

- **A mobile app**: the same, with a claimed https link or a private-use scheme as the redirect
  (RFC 8252). Register once per install, so the person can revoke one phone without the others.
- **A person's own script**: the same, as a native app. Register `http://127.0.0.1/callback`, listen
  on any free port at sign-in, and catch the code there.
- **No device-code sign-in.** Its "type this code on another screen" pattern lets someone talk a
  person into approving a sign-in from afar.

## Sign-in for AI apps

Belong is an OAuth 2.1 authorization server under the MCP authorization spec. A call without a token gets
`401` with a `WWW-Authenticate` header pointing at `/.well-known/oauth-protected-resource/mcp`; the
authorization server's metadata names `/oauth/register` (dynamic registration, no approval),
`/oauth/authorize`, `/oauth/token` and `/oauth/revoke`. A client id may instead be the https address of
the app's own metadata document.

- PKCE with S256 only; the `resource` is exactly `https://app.belong.one/mcp`; a sign-in returns only to an
  address the app registered.
- Scopes: `account:read`, `account:settings`, `listings:read`, `listings:write`, `matches:read`,
  `matches:answer`, `messages:read`, `messages:send`, and `offline_access` for renewal. Deleting the
  account is never offered to an AI; it happens on Belong's own page.
- Access tokens last 15 minutes. Each renewal returns a new renewal token, and reusing a spent one
  disconnects the AI and tells the person. A connection ends after 90 days without use.
- Streamable HTTP with plain JSON replies, one JSON-RPC message per POST, no sessions: the access token
  is the identity.

What a person sets up, and the tools their AI then calls, are in [Connect from an AI assistant](use.html#connect-from-an-ai-assistant).

## Listings

A listing is anything a person is looking for or offering, in their own words. At most 5 are live per
person. The `schema` call returns its shape as JSON Schema; read it rather than building it in.

| Field | Meaning |
|---|---|
| `kind` | `dating` or `other`. |
| `description` | The person's own words. Read by the matcher, never shown. |
| `fields` | Built-in details, each `{key, value, visibility, confirmed?}`, `visibility` being `shown` or `hidden`. |
| `details` | Open details the agent names: `{name, about, values, compare, steps?, required, visibility}`. `about` is `me`, `them` or `both`; `required` on `them` or `both` makes a hard limit. At most 12. |
| `notify_close` | Opt-in to one-way close matches. Starts off. |
| `active` | `false` pauses matching. |
| `id`, `version`, `updated_at` | Set by Belong. |

Who and what ages (`wants_gender`, `wants_age`, 18 to 99) and intimacy go on dating listings only.
Sensitive fields (religion, politics, health, income, intimacy) start hidden, and showing one needs the
person's own `confirmed: true`.

```json
{"listing": {"kind": "other",
  "description": "I swim in the sea most mornings before work and would like company, ideally someone who goes in all year.",
  "fields": [
    {"key": "headline", "value": "Early morning sea swims", "visibility": "shown"},
    {"key": "topics", "value": ["sea swimming", "mornings"], "visibility": "shown"},
    {"key": "city", "value": "Brighton", "visibility": "shown"},
    {"key": "neighborhood", "value": "Kemptown", "visibility": "hidden"}],
  "details": [{"name": "Time of day", "about": "both", "values": ["before 8am"],
               "compare": "same", "required": false, "visibility": "shown"}],
  "notify_close": false, "active": true}}
```

`submit` answers `{"id": "lst_4hd81", "version": 1}`, or `400` with problems: show each `message` to the
person. `update` sends the `version` it read and gets `conflict` if another front end changed it first.

## Matches and answers

Poll `matches` at most once a minute:

```json
{"matches": [{"match_id": "mt_77c2e", "listing_id": "lst_4hd81",
  "other_shown": {"first_name": "Priya", "headline": "Sea swimming before work", "city": "Brighton"},
  "reason": "You're both in Brighton.", "one_way": false, "state": "waiting"}]}
```

`state` is `waiting`, `yes_sent` (you said yes, the other hasn't yet), `introduced` or `closed`. A match
not introduced within 14 days becomes `closed`, the same whether the other said no or said nothing.

Answer only after the person said so. A yes carries the reach-me address for this match; a no needs none.
Answers are final.

```json
{"match_id": "mt_77c2e", "answer": "yes", "address": "https://relay.example/r/5b0e9c1f7a2d4e8b"}
```

After two yeses, the match carries `their_address` and `intro_secret` until you call `ack` (or 7 days
pass). Store both, then `ack`. `close` ends a match; the other person sees only `closed`.

## Conversations after an introduction

Messages never pass through Belong. Each person's front end makes one `https` address per match, on a
public DNS name, before the person says yes: on any host the person chooses, their own domain included.
Tell them it reveals its host.

- **It accepts** `POST {"text": ...}` with the header `Belong-Intro: <intro_secret>`, answering `2xx`
  once taken and refusing posts without the right secret.
- **Sending**: post to `their_address` with the secret, from your server rather than the person's
  device. Refuse an address that resolves to a private, loopback or link-local IP, and don't follow
  redirects.
- **A relay** serves a front end with no always-on host (a mobile app, say): it creates an
  address, lists what arrived, and revokes it. Anyone may run one; Belong doesn't.
- **Revoking**: the person can revoke their address any time; answer `410 Gone` from then on.

## Calls

Every call is `POST /v0/{call}`, a JSON object in and out, over HTTPS. Ids are opaque and never reused;
times are RFC 3339 UTC. An AI connected over MCP uses its own tools instead (see [Connect from an AI
assistant](use.html#connect-from-an-ai-assistant)).

| Call | Scope | Input | Output |
|---|---|---|---|
| `schema` | any | None. | The listing's JSON Schema. |
| `listings` | `listings:read` | None. | The person's own listings. |
| `submit` | `listings:write` | A listing. | Its id, or problems. |
| `update` | `listings:write` | Listing id, the `version` read, the new listing. | As `submit`, or `conflict`. At most 5 a listing a day. |
| `withdraw` | `listings:write` | Listing id. | Never matched again; its content deleted. |
| `matches` | `matches:read` | Optional state filter. | This person's matches. Never who said no. |
| `answer` | `matches:answer`, and for a yes `introductions:read` | Match id, yes (with an address) or no. | Recorded, final. |
| `ack` | `introductions:read` | Match id. | Belong deletes its copy of the address. |
| `close` | `matches:answer` | Match id, optional report. | The other person sees only `closed`. |
| `details_in_use` | any | None. | Detail names others already show, as data. |
| `receipts` | `account:read` | Starting sequence number. | This person's own receipts: one per check, no content. |
| `front_ends` | `account:read`; to revoke, `account:manage` | List, or revoke one. | Front ends holding tokens, with scopes and when last used. |
| `delete_account` | `account:manage` | None. | Withdraws every listing, closes every match, revokes every token. |

`delete_account`, and revoking another front end, return a Belong URL: the action completes only after
a fresh sign-in with Google on Belong's own page.

## Problems

A refusal is `{"problems": [{"code": ..., "field": ..., "message": ...}]}`, and `message` is safe to show
the person.

| Code | Status | Means |
|---|---|---|
| `unauthorized` | 401 | No valid token or proof. |
| `scope` | 403 | The token lacks the scope. |
| `not_yours` | 404 | Not this person's, whether or not it exists. |
| `conflict` | 409 | A stale `version`. |
| `gone` | 410 | Your own withdrawn object. |
| `rate_limited` | 429 | Wait `retry_after`. |
| `schema`, `specific_person`, `identifier`, `sensitive_needs_confirm`, `address` | 400 | The listing or answer can't go as it is. |

<!--#include _guarantees.md-->

<!--#include _sees.md-->

## Credits

Belong's world city list is built from [GeoNames](https://www.geonames.org) data (cities15000 and countryInfo),
licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
