# API keys for scripts

Item 1066 (parent 1065). Joe (ccsliinc), 2026-10-20, msg 5859, picking how scripts sign in: "A, but a key that can reach
every API route". Option A was "a scoped script key, revocable in Settings, stored hashed, kept in 1Password". The use:
headless crate export and import between Macs (`scripts/crate/`, `docs/crate.md` section 11.1) and regression tests.
The catalog regression runner (`scripts/warez/`) installs, updates and removes items, which a key may no longer do: run it
with `--token-env` naming a variable that holds an owner access token.
Narrowed 2026-12-22 by the owner's security order (`docs/DECISIONS.md`): a key no longer reaches the routes that answer
for the owner, switch a guard off, or add a computer, a login or a standing credential (section 4).

**A key can start and drive sessions, so a stolen key is as strong as the login until it is revoked, and revoking does not
undo what it did.** A session runs as the owner of the computer: what a key typed into one, a file it changed that way, or
an automation it made (which keeps running on its schedule) is still there after the revoke. The fence below stops a key
from taking the owner's own part through the API; it is not a sandbox around a session. Keep one key per script, in
1Password, and revoke it when done. After a leak, also check sessions, automations and projects. Whether a key should keep
this right is an open question for the owner.

## 1. Why a key

REST takes the owner's access JWT (4 hours). The refresh token rotates on every use and a reuse revokes the chain, sign in
is a TOTP code (`POST /api/v1/auth/verify`), and the `cmcp_` and hook tokens work only on `/mcp` from loopback. A script had
no long-lived credential. An API key is one: a bearer that does not expire, acts as the owner on REST outside the fence
(section 4), and dies the moment the owner revokes it.

## 2. The key

- **Shape.** `cak_` plus `secrets.token_urlsafe(32)` (256 random bits, 43 url-safe characters). The prefix lets the secret
  scanner find one (`carnivore_api_key` in `src/core/message_model_secrets.py`, `docs/secret-scanning.md`) and lets
  `require_auth` tell a key from a JWT without trying to decode it.
- **Shown once.** The create answer carries the plaintext; nothing else ever returns it, and the server never stores it.
- **Stored hashed.** `api_keys.db` in the state dir (`state_dir()`), mode 0600, opened `O_NOFOLLOW` (a symlink there is
  refused). One table, `api_keys`: `id` (`key_` plus 12 hex), `name`, `key_hash` (sha256 hex of the whole key; plenty for a
  256-bit random token, and compared with `hmac.compare_digest`), `display_prefix` (`cak_` plus the first 6 characters),
  `created_at`, `last_used_at`, `revoked_at` (epoch seconds).
- **Why its own file, not `carnivore.db`.** A table there needs a schema migration and Joe's own yes; nothing joins these
  rows, and the repo allows small per-feature SQLite files. Deleting the file revokes every key.
- **Limits.** Names are 1 to 60 characters, no control characters. At most 50 live keys.
- **Code.** `src/core/api_keys/` (`store.py`, `fence.py`, `gate.py`); routes `src/api/api_keys_routes.py`.

## 3. Authentication

`src/api/auth.py::require_auth` is the one dependency every owner REST route uses. When the bearer starts with `cak_` it
calls `api_keys.gate.admit` instead of decoding a JWT:

1. Look the key up by hash, off the event loop. Unknown, malformed or revoked: **401** `{"reason": "api_key_invalid"}`.
   The file is read on every request, so a revoke takes effect on the very next one.
2. Check the fence (section 4). Fenced: **403** `{"reason": "api_key_forbidden", "detail": "an api key cannot do this.
   sign in to carnivore and do it there."}`.
3. Admit as the owner. `request.state.auth_kind = "api_key"` and `request.state.api_key_id` are set for anything that audits.

`last_used_at` is written at most once a minute per key (the throttle reads the stored value). An unreadable key file is
**503** `api_key_store_unavailable`, never a pass. The key is never logged; the key id is (`api_key_created`,
`api_key_revoked`, `api_key_refused`, `api_key_fenced`).

A key works from any address the server already accepts requests from, like the owner's JWT. `require_auth` now takes the
request (FastAPI injects it); a direct caller with no request (`require_auth(credentials)`) cannot pass a key, because the
fence needs the path. `cplugs/sdk/routing.has_valid_bearer` and the setup wizard's guard pass their request.

Out of scope, unchanged: WebSockets (`/ws/*` still take only the JWT subprotocol) and `/mcp` (hook and `cmcp_` tokens).

## 4. The fence

One place, `src/core/api_keys/fence.py`, matched against the routed path and the URL path. Three tables. `FENCED` (path
prefix) and `FENCED_PATTERNS` (path pattern) refuse every method. `FENCED_WRITES` refuses every method except `GET`,
`HEAD` and `OPTIONS`, so a script can still look. Entries are broad on purpose: a new route under one is fenced by default.

Refused for every method, reads included:

| routes under `/api/v1` | why a key may not |
|---|---|
| `api-keys`, `auth/`, `phone-link`, `mcp-admin` (all of it) | it must not mint or revoke keys and tokens, sign in, pair a phone or move a trust switch |
| `agent-actions`, `automation-commands` | approving for the owner, switching the approval gate, and the programs a command automation may run |
| `computers`, `federation/`, `pack/relay-approval`, `pack/relay-consent`, `pack/successors`, `pack/eligible`, `pack/interim/confirm` | pairing and joining computers, login copies, and who may take over |
| `beast-mode`, `config/settings`, `config/import`, `setup/apply`, `config-files`, `files/open`, `cplug-owner/`, `cplugs/safe-mode`, `cplugs/save/mass-gone/clear`, `stuck/allow`, `sessions/{id}/stuck/expected` | each one is a guard, or rewrites what the guards read (`config/settings` also returns the environment handed to sessions, unmasked) |
| `cplugs/reviewboard/public`, `sessions/{id}/spectator-links` | handing access to an outsider |
| `catalog/computer-account`, `catalog/auth/signout-all`, `catalog/account/sessions/revoke-others`, `catalog/account/delete` | the computer's carnivore account |

Refused for writes only (reading stays open):

| routes under `/api/v1` | what a write there does |
|---|---|
| `sessions/{id}/dialog`, `worktrees/setup`, `swarm/cards/` grants, rules, suggestions, done, send-back, column | answers a question put to the owner |
| `cplugs/taskmanager` and `cplugs/huddle` (all but adding an item, `lists/{key}/items`), `cplugs/reviewboard/boards/{slug}/rounds` and `live/send`, `swarm/agents/{id}/messages` | writes as the owner: a tick, a reply or an answer there approves a Swarm card or presses a live dialog, and a message to a Swarm agent opens the owner turn Alpha needs before a write tool |
| `swarm/settings`, `swarm/switch`, `projects/{name}/air-gap` | switches a guard off |
| `pack/` except `jobs`, `queue`, `ops`, `placement`, `session-placement` | pack settings, roles, restrictions, login copies and setup sync (work dispatch stays open) |
| `provider-ledger`, `argent`, `ai/connections`, `ai/routing`, `hosts`, `cplugs/{id}/secrets`, `messaging`, `notifications/destinations`, `notifications/sync`, `push/subscriptions` | adds or changes a login, a computer or an outbound credential |
| `launch-profiles`, `blueprints` (launch and its preview stay open), `skills`, `mods`, `catalog`, `agents/codex/` install, setup-profiles and update, `swarm/facts`, `swarm/agents/{id}/` memory and upload-file, `cplugs/devwidgetlab` | plants something that runs or is read later, after the key is gone |

Outside the tables, `PUT /cplugs/{id}` refuses a key a plugin's settings (a retired id's on/off switch included, since it is
one), its secrets, its consent and the runtime switch (turning a plugin on stays open: `scripts/crate/` does it), and `PATCH /preferences` refuses a key four fields (`OWNER_ONLY_FIELDS` in
`src/core/ui_preferences/constants.py`, the same four an MCP tool may not write): the theme script consent, the plugin
off list and the two "open in terminal" program fields. Every other preference stays writable.

There is no password route and no authenticated TOTP reset route in this build; TOTP setup lives under `/auth/enrollment`,
which the `/auth/` prefix covers. Most `/auth/*` routes never read a bearer at all (they take a TOTP code or a refresh
token), so a key there mints nothing; the fence keeps any future one that does use `require_auth` from taking a key.
A paired computer's own token never reaches the fence, and MCP and pane tokens do not go through `require_auth`.

Still open to a key, on purpose: everything a script reads, crate export and import, starting sessions and typing into
them (crosstalk, automations and Pack job dispatch included). A crate carries memory notes and project files, so a key
that imports one can still put text on disk that a later session reads. Third-party plugin enable, grant, restart, kill
and purge are tracked in issue #2151.

`tests/python/api_keys/test_fence.py` checks each older family and that every listed entry still matches a real route of
the app, so a renamed route cannot silently leave the fence; `test_fence_holes.py` plays the calls the 2026-12-22 patch
closed and checks what a key must still do.

## 5. Routes

Owner only, never over the phone link, and fenced (only the owner's own JWT reaches them):

- `POST /api/v1/api-keys` `{name}` -> 201 `{key: row, secret}`. 422 for a blank name or 50 live keys; 400 from the app's
  validation for a name over 60 characters.
- `GET /api/v1/api-keys` -> `{keys: [row, ...]}`, newest first, revoked ones included. A row is `id`, `name`,
  `display_prefix`, `created_at`, `last_used_at`, `revoked_at`; never the key or its hash.
- `DELETE /api/v1/api-keys/{key_id}` -> `{revoked: row}`; 404 for an unknown id. Revoking twice keeps the first time.

## 6. MCP

List and revoke only (`src/core/mcp/api_key_tools.py`); there is no create tool, so an agent never sees a key.
`api_keys_list` (read) and `api_key_delete` (revoke; ACT and in `beast_mode.ALWAYS_WAITS`, so the owner approves every
time). Registry ids `system.api_keys.list` and `system.api_keys.delete`.

## 7. Settings

Settings > remote & security > api keys (`web/src/lib/settings-page/api-keys/ApiKeysPanel.svelte`): the list with name,
display prefix, created and last used; a name field and "new key"; the new key shown once in a warning box with a copy
button and "it will not be shown again"; revoke behind the inline warning with a danger button. Drawn with the MCP token
list's classes; style guide entry in `client/style-guide/sections/24-settings.html`.

## 8. Using a key

Make the key in Settings on the computer the script talks to, copy it into a 1Password item at once, and have the script
read it at run time. For the crate CLI: `--token-op op://<vault>/<item>/credential` (or `--token-env NAME`). Send it as
`Authorization: Bearer cak_...`. Revoke it when the script is retired or the computer leaves.

## 9. Tests

`tests/python/api_keys/` (a key authenticates a normal route, revoked and garbage keys get 401, the stored row holds no
plaintext and the file is 0600, the list never returns a secret, `last_used_at` moves and is throttled, the fence,
a symlinked file is refused) and `web/src/lib/settings-page/api-keys/ApiKeysPanel.test.ts` (the list, the one-time
reveal, revoke calls the route). The detector case is in `tests/test_secret_detectors.py`.
