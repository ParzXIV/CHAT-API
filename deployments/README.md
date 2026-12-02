# Deployments

One service serves every website. Sites are tenants in `tenants.yaml`; shared,
non-secret settings are in `env.yaml`; the Anthropic API key comes from the
environment (Secret Manager on Cloud Run). Nothing secret is committed.

| File | Contents |
|------|----------|
| `tenants.yaml` | One entry per site: name, origins, model overrides, prompts, limit overrides. Currently a single **placeholder** tenant; Phase 2 replaces this with `tenants/<client_id>/` folders. |
| `env.yaml` | Shared settings: `TENANTS_FILE`, `ANTHROPIC_MODEL`, rate-limit window, context limits |

## Run locally

```bash
cp .env.example .env        # then put your ANTHROPIC_API_KEY in .env
pip install -r requirements-dev.txt
TENANTS_FILE=deployments/tenants.yaml uvicorn app.main:app --port 8080
```

Open <http://localhost:8080/widget/demo>.

## Docker

```bash
docker build -t chat-api .
docker run --rm -p 8080:8080 -e TENANTS_FILE=deployments/tenants.yaml \
  -e ANTHROPIC_API_KEY=... chat-api
curl -s -X POST localhost:8080/chat -H "Content-Type: application/json" \
  -d '{"session_id":"t","messages":[{"role":"user","content":"What do you do?"}]}'
```

## Cloud Run

Deployment steps are written up in Phase 9 of `BUILD_PLAN.md`. In short:
`--env-vars-file=deployments/env.yaml` for the plain settings and
`--update-secrets="ANTHROPIC_API_KEY=<secret>:latest"` for the key. Startup
fails fast if the variable named in a tenant's `api_key_env` is empty.
