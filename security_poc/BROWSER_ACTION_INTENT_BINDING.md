# Browser Actions target-intent binding v2

## What is bound

A Browser Actions approval now contains the existing task/session/page/action/payload binding plus a server-captured target-intent snapshot. The snapshot is taken from the first Playwright locator match when the owner creates the request.

The snapshot includes:

- element tag, id, explicit role, type, name, title, placeholder and ARIA label/state;
- NFC-normalized, whitespace-collapsed visible `innerText`;
- link destination and associated form action/method/target;
- disabled, checked and selected state;
- the current value of ordinary form controls (password values are redacted);
- up to three ancestor summaries, including role/label, form action/method, visible text and the target's child index;
- a visibility/actionability check that rejects hidden, disabled, ARIA-disabled, pointer-events-disabled, obscured or off-screen targets.

The backend hashes the canonical, sorted UTF-8 JSON snapshot with SHA-256. The digest is stored in the approval binding; the existing server-side binding hash covers the complete binding, including this digest, URL, selector and action payload.

## Execution checks

1. Request creation captures the target snapshot and digest.
2. The assigned reviewer loads the persisted server-side binding and can inspect the exact snapshot and digest before granting.
3. At execution, the backend re-reads the target snapshot and recomputes its digest. The one-time approval is consumed only if the complete current binding still matches the approved binding.
4. Immediately before dispatch, the backend performs a second synchronous DOM snapshot comparison and dispatches the click in the same page task. This closes the asynchronous gap between the server-side approval check and the DOM click dispatch.
5. The per-session action lock serializes browser actions in one worker; the SQLite approval transition remains atomic for processes sharing the same database file. Concurrent requests with the same token must yield one successful action and one rejection.

Any changed URL, selector, visible label, target attributes/state, or captured ancestor context rejects the approval. A mismatch detected before token consumption leaves the approval available for a corrected retry; a mismatch in the final synchronous check fails closed after consuming the token.

## Limits — do not overclaim

- SHA-256 is an integrity digest, not a signature, identity proof, or proof that a human actually read the page.
- A page can preserve the captured DOM snapshot while changing JavaScript event-handler behavior or server-side meaning. The snapshot is evidence of the visible target and selected context, not a proof of business semantics.
- The final synchronous dispatch uses `HTMLElement.click()`. This produces a programmatic, untrusted DOM click; websites requiring a trusted physical pointer event may reject it. This choice keeps snapshot comparison and dispatch in one synchronous page task.
- This does not fix the separate DNS-rebinding/SSRF time-of-check/time-of-use problem in browser egress. Network-level egress enforcement is still required.
- The SQLite lock is not distributed coordination across independent database files or hosts; browser sessions remain process-local.

## Live integration test

`tests/live_frontend_browser_actions_e2e.py` starts a real local Uvicorn/FastAPI server with the actual auth, core-approval and Browser Actions routers, real SQLite users/tasks/sessions, and the actual `world/index.html` and `world/approver.html` pages from the companion frontend branch. Two independent Chromium BrowserContexts log in separately. The test exercises pending-request revocation, URL change, visible-button-text tampering, and two concurrent requests using the same token.

No API route is mocked. The only fixture is a local HTTP page used as the browser target. The test temporarily permits only the exact loopback fixture paths; it does not permit external network access through that test exception.
