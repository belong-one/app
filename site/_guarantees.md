## Guarantees

Each holds whatever a front end or the matcher does.

<!--#verify-->- Only verified people enter, one account per identity document.
<!--#/verify-->- Access is per front end, scoped, revocable on the next call, and key-bound where the front end
  supports DPoP.
- A listing that names or describes one particular person is refused.
- A match meets both people's requests, hard limits included.
- A hidden detail is never the only reason for a match, and counts only when 20 others share it.
- A match carries only what the other person shows, built by the Warden.
- The matcher has no way out, and its AI is sent nothing hidden, no name and no id.
- No response ever says who said no.
- No way to reach anyone until both said yes, then only that one address.
- No flooding: 9 introductions per listing a day (more only if you ask), 5 updates per listing a day.
- A withdrawn listing is never matched again, and its content is deleted.
- Receipts carry no content, are append-only and hash-chained.
- Privacy never depends on the matcher behaving well.
