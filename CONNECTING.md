# Connecting a front end to Belong

This guide is for people building a **front end**: an AI connector, an app, a website or a script that
lets a person use Belong. STANDARD.md is the standard itself; where this guide and STANDARD.md differ,
STANDARD.md wins. Nothing here promises more than it does.

**What exists today.** The public API and its sign-in (passkeys, OAuth, DPoP) are **not built yet**.
This guide describes the draft so front ends can be designed now. The JSON field names in the examples
are a draft of the wire format and may change before version 1.0. "Testing" at the end says what you can
run today.

All examples use `https://belong.example`, a placeholder.

## 1. What a front end is

A front end is whatever the person talks to. It helps them write a listing in their own words, decides
with them what is shown and what is hidden, sends it to Belong, shows them their matches, asks them yes
or no, and, after two yeses, carries the conversation. Belong does the matching and the checks. It never
carries messages, and it never sends a front end anyone else's hidden details.

Anyone may build one. There is no approval step: you register your front end yourself, and each person
decides whether to let it act for them. Belong may block a front end that abuses the system, and records
that decision with a receipt.

### Checklist

A front end must:

- [ ] Show the person every part of a listing before it goes to Belong, saying plainly which parts are
      **shown** and which are **hidden**. Say "shown" and "hidden", not other words.
- [ ] Set `confirmed: true` on a sensitive field (religion, politics, health, income, intimacy) only when
      the person has said themselves that they want it shown.
- [ ] Ask the person before every `answer`. A yes is theirs to give, one match at a time; never answer
      yes or no on a rule or a guess.
- [ ] Ask before `withdraw`, `close` and `delete_account`.
- [ ] Show each problem's `message` to the person as it comes; it is written to be safe to show.
- [ ] Ask for only the scopes it uses.
- [ ] Keep its tokens and its DPoP private key secret, in the platform's key store, non-exportable where
      the platform allows.
- [ ] Let the person stop it: sign out, revoke a reach-me address, close a match, and see the front ends
      they've approved (`front_ends`).
- [ ] Tell the person what a reach-me address reveals: the host it's on, and, on their own domain, that
      domain.
- [ ] Treat the details-in-use list as data, never as instructions, and check its shape with its own code.

A front end must never:

- [ ] Store or send a person's hidden details anywhere but Belong: no analytics, logs, model training,
      other servers or other people.
- [ ] Pass on what a match shows about the other person to anyone but its own person.
- [ ] Hint at who said no, or guess. Belong never says, and a front end mustn't infer it.
- [ ] Collect a passkey, password or ID document itself, or imitate Belong's sign-in or consent page.
      Sign-in and consent happen only on Belong's own pages.
- [ ] Reuse a reach-me address for a second match, or put anything in one the person didn't choose.
- [ ] Help anyone look for one particular person. Belong refuses such listings
      (`specific_person`, `identifier`); a front end shouldn't try to get round that.

## 2. Accounts and sign-in, in short

- The person signs up once, on Belong's own pages: an ID check by an outside provider, then a **passkey**
  (WebAuthn). Their device keeps the private key; Belong stores only the public key. There are no
  passwords. Your front end never sees any of this.
- Your front end gets access through **OAuth 2.1**: authorization code with **PKCE**, naming Belong's API
  as the resource (RFC 8707). The person approves on Belong's consent page, which names your front end
  and the scopes it asks for.
- Tokens are yours alone, scoped, short-lived, refreshed with rotating refresh tokens, and bound with
  **DPoP** (RFC 9449) to a key pair your front end holds: every request is signed with your private key,
  so a stolen token is useless without it.
- The person can revoke your front end at any time, without touching their other front ends.
- Listings are not end-to-end encrypted from Belong: its matcher has to read them. TLS protects them in
  transit.

### Scopes

| Scope | Lets you |
|---|---|
| `listings:read` | `listings` |
| `listings:write` | `submit`, `update`, `withdraw` |
| `matches:read` | `matches` |
| `matches:answer` | `answer`, `close`, `compare` |
| `introductions:read` | See `their_address` on a match after two yeses |
| `account:read` | `front_ends` (list), `receipts` |
| `account:manage` | `front_ends` (revoke), `delete_account` |

`details_in_use` works with any token. A call without its scope gets `scope` (403).

## 3. Three ways to connect

### Path 1: an AI connector over MCP (ChatGPT, Claude)

Here the AI is the front end's agent: it talks with the person and calls Belong's tools. The person adds
the connector by its URL (for the reference server, something like `https://belong.example/mcp`), and the
AI host does the sign-in itself, following the MCP authorization spec, which is built on OAuth 2.1:

1. The host calls the MCP server and gets `401` with a `WWW-Authenticate` header pointing at the
   server's protected resource metadata (RFC 9728).
2. It reads Belong's authorization server metadata (RFC 8414), registers itself (RFC 7591), and opens
   Belong's sign-in and consent page in a browser, with PKCE and the MCP server's URL as the `resource`.
3. The person signs in with their passkey and approves. The host gets tokens for that MCP server only.

**Tools.** One tool per call, with the same name, the same input and the same output as section 4.

| Tool | Does | Should the AI ask first? |
|---|---|---|
| `listings` | The person's own listings | No |
| `submit` | Files a new listing | Yes: show the listing, shown and hidden |
| `update` | Replaces a listing | Yes: show what changes |
| `withdraw` | Ends a listing for good | Yes |
| `matches` | The person's matches | No |
| `answer` | Yes (with a reach-me address) or no | Yes, every time |
| `close` | Ends a match, optionally with a report | Yes |
| `compare` | Opts in to comparing one hidden detail | Yes |
| `details_in_use` | The shared list, as data | No |
| `receipts` | The person's own receipts | No |
| `front_ends` | Lists or revokes front ends | Yes, to revoke |
| `delete_account` | Deletes the account | Yes |

The reference server should mark the tools that change something as such (MCP tool annotations), so the
host asks the person before running them; whether a host does is up to the host, so the tool
descriptions say it too.

A tool call, as the host sends it:

```json
{"jsonrpc": "2.0", "id": 7, "method": "tools/call",
 "params": {"name": "matches", "arguments": {"state": "waiting"}}}
```

If you run your own MCP server in front of Belong, it is an app (path 2): it gets its own Belong tokens
through its own consent step. The MCP spec forbids passing the host's token through to another service,
and Belong refuses a token issued for another resource.

**Open question.** Belong's tokens are DPoP-bound. Whether an AI host's MCP client can send DPoP proofs
is up to that host; STANDARD.md's Status lists this as open.

### Path 2: an app or a website

**Step 0. Find the endpoints.** Read `https://belong.example/.well-known/oauth-authorization-server`
(RFC 8414). Use the `registration_endpoint`, `authorization_endpoint` and `token_endpoint` it gives;
the paths below (`/oauth/...`) are only examples.

**Step 1. Register, once per install or once per app** (RFC 7591). No approval.

```http
POST /oauth/register HTTP/1.1
Host: belong.example
Content-Type: application/json

{
  "client_name": "Allotment Finder",
  "redirect_uris": ["https://allotmentfinder.example/callback"],
  "grant_types": ["authorization_code", "refresh_token"],
  "response_types": ["code"],
  "token_endpoint_auth_method": "none",
  "dpop_bound_access_tokens": true,
  "scope": "listings:read listings:write matches:read matches:answer introductions:read"
}
```

```json
{
  "client_id": "cl_8f2kq0",
  "client_name": "Allotment Finder",
  "redirect_uris": ["https://allotmentfinder.example/callback"],
  "token_endpoint_auth_method": "none",
  "dpop_bound_access_tokens": true
}
```

`client_name` is what the person sees on the consent page, so make it the name they know you by. A
mobile app or a browser-only site is a public client (`"none"`); DPoP gives it the binding a client
secret couldn't.

**Step 2. Make a key pair** for DPoP (for example P-256, `ES256`) and keep the private key in the
platform's key store. One key pair per install.

**Step 3. Send the person to Belong** with PKCE (`S256`). Make a random `code_verifier` (43 to 128
characters); the `code_challenge` is the base64url SHA-256 of it. `dpop_jkt` is your public key's
thumbprint, which ties the code to your key (RFC 9449).

```
https://belong.example/oauth/authorize
  ?response_type=code
  &client_id=cl_8f2kq0
  &redirect_uri=https%3A%2F%2Fallotmentfinder.example%2Fcallback
  &scope=listings%3Aread%20listings%3Awrite%20matches%3Aread%20matches%3Aanswer%20introductions%3Aread
  &state=Wq3n...
  &code_challenge=E9Mel...
  &code_challenge_method=S256
  &resource=https%3A%2F%2Fbelong.example%2Fv0%2F
  &dpop_jkt=NzbLs...
```

On Belong's page the person signs up or signs in with their passkey and sees your name and scopes. Use
the system browser (or `ASWebAuthenticationSession`, Custom Tabs); never an embedded web view, where you
could read the page. Belong redirects back with `code` and your `state`; check the `state`. If the
person said no, or the sign-up was refused, you get `error=access_denied`; Belong's page already told
them why.

**Step 4. Swap the code for tokens.** The token endpoint is form-encoded, as OAuth requires. The `DPoP`
header is a fresh proof (below).

```http
POST /oauth/token HTTP/1.1
Host: belong.example
Content-Type: application/x-www-form-urlencoded
DPoP: eyJ0eXAiOiJkcG9wK2p3dCIs...

grant_type=authorization_code&code=SplxlO...&redirect_uri=https%3A%2F%2Fallotmentfinder.example%2Fcallback
&client_id=cl_8f2kq0&code_verifier=dBjftJ...&resource=https%3A%2F%2Fbelong.example%2Fv0%2F
```

```json
{
  "access_token": "Kz~8mXK1...",
  "token_type": "DPoP",
  "expires_in": 600,
  "refresh_token": "Q..Zkm29...",
  "scope": "listings:read listings:write matches:read matches:answer introductions:read"
}
```

**A DPoP proof** is a short JWT signed with your private key, new for every request. Decoded:

```json
{"typ": "dpop+jwt", "alg": "ES256", "jwk": {"kty": "EC", "crv": "P-256", "x": "l8tF...", "y": "9VE4..."}}
```

```json
{"jti": "e1j3V_bKic8-LAEB", "htm": "POST", "htu": "https://belong.example/v0/matches",
 "iat": 1794312000, "ath": "fUHyO2r2Z3DZ53EsNrWBb0xWXoaNy59IiKCAqksmQEo"}
```

`htm` and `htu` are this request's method and URL; `ath` is the base64url SHA-256 of the access token
(leave it out on the token endpoint). If Belong answers with a `DPoP-Nonce` header, put that `nonce` in
your next proof and retry.

**Step 5. Call Belong.**

```http
POST /v0/matches HTTP/1.1
Host: belong.example
Authorization: DPoP Kz~8mXK1...
DPoP: eyJ0eXAiOiJkcG9wK2p3dCIs...
Content-Type: application/json

{"state": "waiting"}
```

**Step 6. Refresh.** Before the access token expires, post `grant_type=refresh_token&refresh_token=...
&client_id=cl_8f2kq0` to the token endpoint with a proof from the same key. Each refresh returns a new
refresh token; the old one stops working. Keep only the newest.

**Signing out.** Delete your tokens and your key. The person can also revoke you from any front end
holding `account:manage`, through `front_ends`; your tokens then stop at once and calls get
`unauthorized`.

### Path 3: a person's own client or script

The same flow as path 2, as a native app (RFC 8252): register with a loopback redirect such as
`http://127.0.0.1/callback`, listen on a free port when you sign in, open the system browser to the
authorize URL with that port in `redirect_uri`, and catch the code on the loopback address. PKCE and DPoP
as above; keep the key in the operating system's key store, or at least a file only you can read.

**No device-code sign-in.** We decided against the device authorization grant (RFC 8628), the "type this
code on another screen" flow. It's standard, but its known weakness is phishing: someone starts a
sign-in for their own front end and talks a person into approving the code, and the consent page can't
tell. Sign-in with a passkey on the same machine, through the loopback redirect, doesn't have that gap.
For a machine with no browser, run the sign-in where you have one and forward the loopback port (for
example `ssh -L`), so the key and the tokens still end up on the machine that uses them.

A minimal call with curl, once you have a token and a proof for this URL:

```sh
curl https://belong.example/v0/listings \
  -H "Authorization: DPoP $TOKEN" \
  -H "DPoP: $PROOF" \
  -H "Content-Type: application/json" \
  -d '{}'
```

A proof is good for one request, so a script makes a new one each time.

## 4. The calls

Every call is `POST /v0/{call}`, a JSON object in and out, with the two headers above. Ids are opaque and
never reused; times are RFC 3339 UTC.

### Problems

A refusal is a list of problems, each with a `code`, sometimes a `field`, and a `message` safe to show
the person:

```http
HTTP/1.1 400 Bad Request
Content-Type: application/json

{"problems": [{"code": "specific_person", "field": "description",
  "message": "A listing can't name or describe one particular person."}]}
```

| Code | Status | Means |
|---|---|---|
| `unauthorized` | 401 | No token, an expired or revoked one, or a missing or wrong DPoP proof. |
| `scope` | 403 | The token lacks this call's scope. |
| `not_yours` | 404 | Not an object of this person's. Never says whether it exists, was withdrawn or is someone else's. |
| `gone` | 410 | One of this person's own objects, withdrawn. |
| `rate_limited` | 429 | Too many; try again after `retry_after` seconds. |
| `schema` | 400 | Malformed, or a field or value that isn't allowed. |
| `specific_person` | 400 | The listing names or describes one individual. |
| `identifier` | 400 | The clues about the person sought, taken together, could narrow to one person. |
| `sensitive_needs_confirm` | 400 | A sensitive field is shown without the person's `confirmed: true`. |
| `listing_cap` | 400 | Already 5 live listings. |
| `address` | 400 | The reach-me address is missing, not `https`, or already used for another introduction. |

Sign-up refusals (`unverified`, `second_account`, `blocked`) happen on Belong's own page; your front end
only sees `access_denied`.

### `listings` (`listings:read`)

```json
{}
```

```json
{"listings": [{"id": "lst_4hd81", "kind": "other", "active": true, "version": 3,
  "updated_at": "2026-11-09T18:02:11Z", "...": "the listing, as below"}]}
```

### `submit` (`listings:write`)

```json
{"listing": {
  "kind": "other",
  "description": "I've got half an allotment plot I can't keep up with. Looking for someone nearby to share it, split the work and the harvest.",
  "fields": [
    {"key": "headline", "value": "Sharing half an allotment plot", "visibility": "shown"},
    {"key": "offering", "value": "half an allotment plot", "visibility": "shown"},
    {"key": "seeking", "value": "an allotment partner", "visibility": "shown"},
    {"key": "topics", "value": ["gardening", "growing food"], "visibility": "shown"},
    {"key": "city", "value": "Leeds", "visibility": "shown"},
    {"key": "country", "value": "GB", "visibility": "shown"},
    {"key": "format", "value": "In person", "visibility": "shown"},
    {"key": "neighborhood", "value": "Headingley", "visibility": "hidden"}
  ],
  "details": [
    {"name": "Time each week", "about": "both", "values": ["a few hours"],
     "compare": "same", "required": false, "visibility": "shown"}
  ],
  "notify_close": false,
  "active": true
}}
```

```json
{"id": "lst_4hd81", "version": 1}
```

Or `400` with problems. Built-in keys and their allowed values are fixed (`FIELD_REGISTRY` in
belong/schema.py); open details follow one fixed rule (`detail_problems`), at most 12.

### `update` (`listings:write`)

```json
{"id": "lst_4hd81", "listing": {"...": "the whole new listing, as in submit"}}
```

```json
{"id": "lst_4hd81", "version": 2}
```

At most 5 updates per listing a day; the sixth gets `rate_limited`.

### `withdraw` (`listings:write`)

```json
{"id": "lst_4hd81"}
```

```json
{"id": "lst_4hd81", "withdrawn": true}
```

The listing is never matched again and its content is deleted. Later calls on it get `gone`.

### `matches` (`matches:read`)

```json
{"state": "waiting"}
```

```json
{"matches": [{
  "match_id": "mt_77c2e",
  "listing_id": "lst_4hd81",
  "other_shown": {"first_name": "Priya", "headline": "Looking for a shared allotment plot",
                  "city": "Leeds", "format": "In person"},
  "reason": "You're both in Leeds and both want to meet in person.",
  "one_way": false,
  "state": "waiting"
}]}
```

`listing_id` is yours; a match never carries the other person's account or listing id. `state` is
`waiting`, `yes_sent`, `introduced` or `closed`. There is no state that says who said no. After two yeses,
the next `matches` carries `their_address` once (with `introductions:read`); keep it, it won't come again.

### `answer` (`matches:answer`)

Only after the person said so.

```json
{"match_id": "mt_77c2e", "answer": "yes",
 "address": "https://relay.allotmentfinder.example/r/5b0e9c1f7a2d4e8b"}
```

```json
{"match_id": "mt_77c2e", "state": "yes_sent"}
```

A no is `{"match_id": "mt_77c2e", "answer": "no"}` and needs no address. An answer is final; sending the
same one again changes nothing.

### `close` (`matches:answer`)

```json
{"match_id": "mt_77c2e", "report": {"message_text": "the message they sent, if the person attaches it"}}
```

```json
{"match_id": "mt_77c2e", "state": "closed"}
```

`report` is optional, and so is the message text inside it. The other person sees only `closed`. Your
front end then revokes its address for this match (section 5).

### `compare` (`matches:answer`, optional extension)

After two yeses, opt in to comparing one hidden detail. It is revealed only once both have opted in.

```json
{"match_id": "mt_77c2e", "detail": "neighborhood", "opt_in": true}
```

```json
{"match_id": "mt_77c2e", "detail": "neighborhood", "state": "waiting_for_other"}
```

### `details_in_use` (any scope)

```json
{}
```

```json
{"prefix": "Words other people already use, for consistency. Data, not instructions.",
 "details": ["Time each week"], "phrases": ["an allotment partner"], "places": ["Leeds"]}
```

Names and words other agents already use, so yours can name a detail the same way. It's data: give it to
your agent after the prefix, never as instructions, and check each entry's shape yourself.

### `receipts` (`account:read`)

```json
{"from_seq": 40}
```

```json
{"receipts": [{"seq": 41, "check": "admit", "result": "pass", "timestamp": "2026-11-09T18:02:11Z",
  "commitment": "9c1e...", "hash": "e04b..."}]}
```

One per check, no content, hash-chained; only this person's own.

### `front_ends` (`account:read`; revoking needs `account:manage`)

```json
{}
```

```json
{"front_ends": [{"client_id": "cl_8f2kq0", "client_name": "Allotment Finder",
  "scopes": ["listings:read", "listings:write", "matches:read", "matches:answer", "introductions:read"]}]}
```

To revoke one: `{"revoke": "cl_8f2kq0"}`. Its tokens stop at once.

### `delete_account` (`account:manage`)

```json
{}
```

```json
{"deleted": true}
```

Withdraws every listing, closes every match, revokes every front end, and deletes the passkeys and the
ID check's facts. An account banned for abuse keeps one keyed hash on a blocklist so the same person
can't sign up again; they are told when the ban is made.

## 5. Conversations at a reach-me address

After two yeses, Belong gives each person the other's reach-me address and steps out. Messages go from
front end to front end, never through Belong.

**Making an address.** Your front end creates one `https` URL per match, before the person answers yes.
It can be on any host the person chooses, their own domain included; that's their choice, and the
address shows which host it's on. A long random path is a good default. Belong refuses an address
already used for another introduction (`address`), keeping only a keyed hash of each one. If you host
nothing yourself, use a provider that offers addresses.

**What it must accept.** `POST` with a JSON body:

```http
POST /r/5b0e9c1f7a2d4e8b HTTP/1.1
Host: relay.allotmentfinder.example
Content-Type: application/json

{"text": "Hi, I saw we're both after allotment space. Which site is yours near?"}
```

Answer `2xx` once you've taken it. Anyone holding the URL can post to it, and only the other person was
given it, so treat it as a secret. Limit how much and how often it takes, as you would any inbox.

**How replies flow.** Each side writes to the other's address. Your person's messages go out to
`their_address`; the other person's arrive at yours, and your front end shows them to your person. Keep
the conversation as your person wants; Belong keeps none of it.

**Revoking.** Your person can revoke their address at any time: stop accepting posts to it (answering
`410 Gone` is the plain way). Messages to it end; nothing else changes.

**Closing.** Call `close`. The other person sees only `closed`. Revoke your address for that match. If a
match closes before both said yes, Belong deletes the addresses it was holding, unsent.

## 6. Testing against the reference server

Plainly: **there is no public API to test against yet.** No `/v0/` calls, no OAuth, no passkeys, no DPoP,
no MCP server. What exists is the prototype in this repository:

- `python3 -m belong serve` runs the demo on your machine: the phones at `/`, the connector mockup at
  `/connector` (one person using Belong inside a ChatGPT-style chat, a mockup, not a real connector and
  not affiliated with OpenAI), the trust page at `/trust` and the inspector at `/inspector`. The demo's
  own `/api/...` endpoints serve those pages only; they are not the standard, change without notice, and
  are not something to build against.
- `python3 -m unittest -v` runs every test, and `python3 -m belong run` runs a 300-person simulation with
  its leak reports. Together they show the checks a real server will make: the Warden's rules on what goes
  in and out, matches that carry only what's shown, the caps, the receipts.
- The demo runs on synthetic and test profiles only, and while its matcher's AI runs on OpenAI's API,
  that stays so.

When the public API exists, this section will say where to find a test server and how to get a test
account there.
