# Design: 09-agent-app (Slice 3)

> Status: approved 2 November 2026. Requirements approved 2 November 2026.

## Overview

```
Genesys Cloud agent workspace
  └─ Interaction Widget (Nurse Line, voice) ── iframe ──▶ CloudFront ─▶ S3 (React app + config.json)
        │  1. PKCE sign-in with the module's OAuth client (login.<genesys domain>)
        │  2. wss connect, then {"action":"subscribe", conversation_id, token}
        ▼
  API Gateway WebSocket ─▶ λ careconnect-<d>-09-socket   ($connect, $disconnect, subscribe)
        │                     ├─ checks the token: GET /api/v2/users/me, GET /api/v2/conversations/{id} (as the user)
        │                     ├─ records the subscription (module 09 table, CMK, TTL)
        │                     └─ replies with the backlog (module 06 and 07 tables)
module 06 insights bus ──UtteranceAnalyzed, CallEnded──┐
module 07 assist bus ───AssistSuggested, CallSummarized┴─▶ rules ─▶ λ careconnect-<d>-09-push
                                                                     ├─ subscribed connections for the conversation
                                                                     ├─ reads the text (module 06 / 07 tables)
                                                                     └─ PostToConnection
```

The integration points are two:
- **Genesys Cloud → the app:** the Interaction Widget loads the app with the conversation ID, and the nurse's own Genesys Cloud token proves who they are and that they're on the call.
- **AWS → the app:** modules 06 and 07's buses, through declared outputs.

Module 09 holds no Genesys service credentials at runtime: every Platform API call uses the signed-in nurse's token. The deploy uses module 12's OAuth client (CX as Code) to create the widget and the PKCE client.

## 1. Genesys Cloud resources (CX as Code)

- **OAuth client** `CareConnect agent app (<d>)`: `authorized_grant_type = "CODE"` (Genesys Cloud's Code Authorization client, which accepts PKCE without a secret in the browser), redirect URI `https://<distribution>/index.html`, scopes `conversations:readonly` and `users:readonly`. Its secret is never exposed (`expose_client_secret = false`).
- **Interaction Widget** (`genesyscloud_integration`, type `embedded-client-app-interaction-widget`):
  - URL `https://<distribution>/index.html?conversationId={{gcConversationId}}&gcHostOrigin={{gcHostOrigin}}&gcTargetEnv={{gcTargetEnv}}&gcLangTag={{gcLangTag}}`;
  - limited to voice and to the Nurse Line queue (module 01's queue ID, read by name);
  - sandbox flags `allow-scripts,allow-same-origin,allow-forms,allow-popups`.
  - The property names are read from the integration type's config schema at build time (`/api/v2/integrations/types/{id}/configschemas/properties`) and recorded here; the deploy fails clearly if the type isn't installed in the org.

## 2. The app (`web/`, TypeScript and React)

- **Stack:** Vite, React, TypeScript, Vitest and React Testing Library. Exact versions pinned; `package-lock.json` committed; Node 22 LTS (`.nvmrc`, `engines`). No UI library, no analytics, no third-party scripts at runtime.
- **Config:** Terraform writes `config.json` next to the build (WebSocket URL, OAuth client ID, Genesys region domain, AI label). The built files are the same for every deployment.
- **Sign-in:** PKCE in the app's own code (Web Crypto for the S256 challenge), redirecting to `https://login.<domain>/oauth/authorize`, then exchanging the code at `/oauth/token` with `code_verifier`. The token and verifier live in `sessionStorage` only for the redirect round trip, then in memory. Expired token: sign in again.
- **Feed:** connect, send `subscribe`, render the `backlog`, then apply `utterance`, `call_ended`, `suggestions` and `summary` messages. Updates are keyed (utterance ID, set ID, conversation ID), so repeats replace instead of adding. On a drop: reconnect with backoff (1, 2, 5, 10 s) and subscribe again.
- **Screen** (one column, fits the widget's narrow panel):
  - header: patient sentiment (label and a small trend of the last 10 patient lines), labeled "automated";
  - suggestions: newest set first; each suggestion shows its source titles, expandable to the passage; red-flag sets are highlighted; labeled with module 12's AI label;
  - transcript: Patient / Nurse lines in order, with entity chips (category and text) labeled "automated";
  - after hang-up: the summary sections in an editable text area, labeled "AI-generated draft, review before use", with a Copy button. Nothing is saved.
- **Text handling:** in memory only. Nothing is written to `localStorage`, and the console never logs message bodies.

## 3. WebSocket API

API Gateway WebSocket API, route selection `$request.body.action`, stage `live`, throttling 50 requests per second, burst 100.

| Route | Function | What it does |
|---|---|---|
| `$connect` | socket | Accepts, records `CONN#<id>` with `subscribed = false`, TTL 60 s |
| `subscribe` | socket | Checks the token and participation, records the subscription (TTL 4 h), replies with the backlog |
| `$disconnect` | socket | Deletes the connection and its subscription |
| `$default` | socket | Replies `error: unknown_action` |

**Why the token goes in the first message:** browsers can't set an `Authorization` header on a WebSocket. A token in the URL would end up in access logs and browser history. A connection that doesn't subscribe successfully within 60 s gets nothing and is closed.

**Access check (`subscribe`):**
1. `GET /api/v2/users/me` with the nurse's token gives the user ID. Failure: `error: unauthorized`, then close.
2. `GET /api/v2/conversations/{id}` with the same token. The user must be an `agent` participant. Failure: `error: forbidden`, then close.
3. Neither the token nor the conversation details are stored. The connection record holds the user ID, conversation ID and expiry.

## 4. Push

Rules on module 06's insights bus (`UtteranceAnalyzed`, `CallEnded`) and module 07's assist bus (`AssistSuggested`, `CallSummarized`) invoke the push function, with retries for 60 s and a DLQ.

| Event | Read | Message |
|---|---|---|
| `UtteranceAnalyzed` | module 06 `UTT#<offset>#<id>` | `utterance`: ID, offset, channel, text, entities (category and text), sentiment |
| `CallEnded` | none | `call_ended`: call sentiment, utterance count |
| `AssistSuggested` | module 07 `SUG#…#<set_id>` | `suggestions`: set ID, red flag, suggestions with sources, AI label |
| `CallSummarized` | module 07 `SUM` | `summary`: status, sections, AI label |

It looks up `SUB#<conversation_id>` items, sends to each connection, and deletes connections that return `GoneException`. It reads nothing when no one is subscribed.

**Backlog (on subscribe):** module 06 `UTT#` items, the call's `META` (sentiment), module 07 `SUG#` items and `SUM`, sent as one `backlog` message. Very long calls are split into messages under API Gateway's 128 KB frame limit.

## 5. Storage

Table `careconnect-<d>-09-connections`, on demand, CMK, TTL `expires_at`.

```
pk = CONN#<connection_id>     sk = META                         user_id, conversation_id, subscribed, expires_at
pk = SUB#<conversation_id>    sk = CONN#<connection_id>          user_id, expires_at
```

## 6. Hosting

- S3 bucket (private, SSE-KMS with the module key, public access blocked), served only through CloudFront with origin access control. The bucket policy allows only this distribution.
- CloudFront: default certificate, HTTPS only, `PriceClass_100`, compression on, logging off (demo).
- Response headers policy:
  - `Content-Security-Policy`: `default-src 'self'; connect-src 'self' wss://<api> https://api.<domain> https://login.<domain>; frame-ancestors https://apps.<domain>; img-src 'self' data:; style-src 'self'`;
  - plus HSTS, `nosniff`, and `Referrer-Policy: no-referrer`.
- Build and upload: `npm ci && npm run build` in `web/` is a documented deploy step before `terraform apply` (and in `check_all`'s module tests). Terraform uploads `web/dist/` with `fileset` and the right content types, and fails with instructions if `dist/` is missing. A changed build invalidates CloudFront's `/index.html` and `/config.json`.

## 7. Contracts (`schemas/`)

- WebSocket messages: `ws_subscribe`, `ws_backlog`, `ws_utterance`, `ws_call_ended`, `ws_suggestions`, `ws_summary` and `ws_error`, with examples. The app's TypeScript types are written to match, and a test checks the recorded fixtures against the schemas.
- Input copies: module 06's `utterance_analyzed` and `call_ended`, and module 07's `assist_suggested` and `call_summarized`. E6 checks the copies.

## 8. IAM

- **socket:**
  - `dynamodb:PutItem`, `DeleteItem` and `GetItem` on the connections table;
  - `dynamodb:Query` on module 06's and module 07's tables, with `kms:Decrypt` on both keys through DynamoDB;
  - `execute-api:ManageConnections` on the API stage's `POST/@connections/*`.
- **push:** the connections table (`Query`, `DeleteItem`), `GetItem` and `Query` on module 06 and 07 tables with their keys, and `ManageConnections`.
- No Secrets Manager access and no Bedrock access.

## 9. Evals and tests

- **Unit (Python, moto and fakes):**
  - subscribe accepted, unauthorized and forbidden (Genesys calls faked);
  - backlog assembly and splitting;
  - push per event type;
  - gone connections cleaned up;
  - nothing read when no one is subscribed;
  - messages match the schemas;
  - logs hold no text.
- **Unit (Vitest):**
  - PKCE challenge;
  - feed reducer: idempotent and out-of-order updates;
  - components render recorded messages with labels and sources;
  - copying the edited summary;
  - nothing written to `localStorage`.
- **Sandbox:** deploy 12, 08, 01, 06, 07, 09. You open a call in the workspace while the test:
  - logs E5 (messages pushed for both channels, at least one `suggestions` with sources, `summary` after hang-up);
  - measures E12, from module 07's `suggest` log time to the push log time for the same set ID, p95 ≤ 500 ms;
  - runs an access test with your token against a conversation you're not on.

  Your visual check of the panel is the E5 screen confirmation. Then E14, teardown 09 → 07 → 06 → 01 → 08 → 12, and E15.
- **E2 copy-out and `check_all`:** the Python tests run as for every module. The Vitest tests need `npm ci` (registry access), so `check_all` runs them when Node 22 is available and reports "skipped: Node 22 not found" otherwise. CI always installs Node 22.

## 10. Risks

- **The Interaction Widget's property names** aren't in the provider docs. They're read from the org at the start of the build.
- **The PKCE redirect inside the iframe:** Genesys Cloud's login page may refuse to be framed. Fallback: sign in through a popup (`allow-popups` is set), which the code supports from the start.
- **CloudFront deploys take a few minutes**, and the first sandbox deploy may need to wait for it.
- **The demo nurse's role** must allow viewing conversations. The default agent roles do; the access check reports `forbidden` if not.
