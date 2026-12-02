# Security

## Reporting a vulnerability

Open a private security advisory on this repository (Security tab), with steps
to reproduce. Do not post details in a public issue.

## What the service protects today

| Surface | Protection |
|---------|------------|
| API keys | Only in environment variables (Secret Manager on Cloud Run); never in the repository or the tenants file. `.env` files are git-ignored. Error details are logged, never returned to visitors. |
| Chat input | Every field a client sends is length- and character-bounded; each visitor message obeys the tenant's `max_input_length`; conversation length is capped; client-supplied `system` messages are discarded. |
| Browser access | CORS allows only the origins listed for tenants; no cookies or credentials are used. |
| Widget | Escapes all model and visitor text before rendering; only `http(s)` links, opened with `rel="noopener noreferrer"`; the accent colour is validated as a hex colour; no third-party scripts, no `eval`, no cookies. |
| Container | Runs as an unprivileged user. |
| Crawler (not exposed over HTTP) | Same-host links only, honours `robots.txt`, bounded pages, short timeouts. |

## Known gaps (scheduled in BUILD_PLAN.md)

Do not expose the service to the public internet until these are done:

- **Origin is not enforced server-side (Phase 3).** A request that names a
  tenant with `site`, or sends no `Origin` header (curl, scripts), is served.
  CORS only stops other websites' browsers.
- **Rate limits are per instance and per IP, and the IP is taken from the first
  `X-Forwarded-For` value, which a client can forge (Phase 6).** There is no
  per-tenant daily cap and no global spend guard yet; set a monthly spend limit
  in the Anthropic Console.
- **Conversation history comes from the client**, so a visitor can forge earlier
  "assistant" turns. Server-side history arrives with the database (Phase 4).
- **Model output can contain links.** A prompt-injected reply could show a
  misleading link. Rules in `base_rules.md` (Phase 2/6) reduce this; a link
  allow-list is worth adding.
- **The widget sends `location.href`, query string included.** Strip it before
  storing it (Phase 4).
- The crawler follows redirects to any host and has no response size cap; fix
  both before it fetches sites on a public service (Phase 8).

## Deploying

- The widget's `data-*` attributes and the chat endpoints are public by design;
  do not put secrets in prompts or knowledge documents. Anything in them can be
  surfaced by a reply.
- Rotate the Anthropic key by adding a new secret version and redeploying.
