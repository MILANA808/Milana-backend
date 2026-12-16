# AKSI Browser Actions: dedicated reviewer origin deployment gate

## Current verified state

- `world/index.html` and `world/approver.html` are separate documents under the same GitHub Pages site.
- Both therefore share the same origin. Separate tabs, BrowserContexts, or JavaScript variables do not create an origin security boundary.
- The backend's `AKSI_CORS_ORIGINS` setting is an explicit comma-separated origin allowlist. CORS is now configured with an explicit method list and explicit request-header list; it no longer advertises wildcard methods or headers.
- The existing production frontend origin remains `https://milana808.github.io`. No second reviewer hostname has been configured or verified.

## Required deployment architecture

1. Obtain or provision a distinct HTTPS origin for the reviewer page, for example a dedicated subdomain under a domain controlled by the project owner. Do not use the example hostname literally.
2. Host only the reviewer document and its static assets on that origin. Do not embed it in an iframe on the owner origin.
3. Set the backend environment variable `AKSI_CORS_ORIGINS` to the exact comma-separated owner and reviewer origins. Do not use `*`, URL paths, wildcards, or untrusted preview origins.
4. Keep bearer tokens in memory; never place them in URLs, local storage, shared cookies, or postMessage payloads.
5. Add a restrictive reviewer response CSP at the hosting layer, at minimum with a reviewed `default-src 'none'`, `script-src`, `style-src`, `connect-src` restricted to the exact backend, `img-src 'self' data:` only if needed, `base-uri 'none'`, `form-action 'none'`, and `frame-ancestors 'none'`. A static HTML meta tag cannot set every security header (notably frame-ancestors); configure actual HTTP response headers.
6. Verify in real Chromium that owner and reviewer have different `location.origin` values, that the owner origin cannot read reviewer storage/state, that the backend returns CORS permission only to the two exact origins, and that hostile origins and unapproved headers fail.
7. Keep API authentication and server-side assigned-reviewer checks mandatory. CORS is a browser read-permission policy, not authentication and not a defense against direct HTTP clients.

## Not yet proven

- No custom domain or separate hosting origin has been provisioned.
- No production CORS environment value has been changed.
- No response-header CSP has been installed or tested.
- This document and the CORS code change do not establish production isolation. Do not describe the reviewer as origin-isolated until the separate host and live cross-origin Chromium test both pass.
