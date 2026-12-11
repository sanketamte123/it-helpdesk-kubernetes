# Internal IT Helpdesk — starter

A learning prototype using FastAPI, PostgreSQL, and a browser UI. It creates tickets, stores them centrally, lets an employee see only their tickets, and lets an admin see/update all tickets.

## Local run on Windows

Requirements: Docker Desktop running and PowerShell.

1. Extract this folder, e.g. to `C:\k8s-practice\it-helpdesk-starter`.
2. Open PowerShell in that folder.
3. Copy environment template: `Copy-Item .env.example .env`
4. Start services: `docker compose up --build -d`
5. Check: `docker compose ps`
6. Open:
   - Website: http://localhost:8000
   - API docs: http://localhost:8000/docs
   - Health check: http://localhost:8000/healthz
7. Use the demo employee button to create a test ticket. Sign out, then use demo IT admin to view all tickets and update status.

Demo sign-in is only for local learning. Do not enter real employee data. The ports bind to localhost only.

## Stop / reset

`docker compose down` stops containers and preserves data.
`docker compose down -v` stops containers and deletes the database volume (destructive).

## Microsoft Entra ID SSO

An Entra administrator must create a single-tenant app registration, add a Web redirect URI matching `ENTRA_REDIRECT_URI`, and securely provide `ENTRA_CLIENT_ID`, `ENTRA_CLIENT_SECRET`, and `ENTRA_TENANT_ID`. For production use HTTPS. Configure and validate the identity claims and admin-role mapping in your tenant before relying on them. The sample's group-claim admin mapping is illustrative; many tenants require app roles or additional group-claim configuration. Then set `DEMO_AUTH_ENABLED=false`. Never put secrets in source control.

## Before production

This is not production-ready. Before company use, add/verify CSRF protection, security headers and CSP, migrations (e.g. Alembic), Entra role mapping tests, audit history, attachment scanning/limits, notification delivery, rate limiting, backups and restore drills, monitoring, secret management, HTTPS, dependency/image scanning, and load/security tests. Use a managed or properly operated PostgreSQL database. 400 registered users alone does not establish concurrent capacity.

## Kubernetes note

Build an image and test it locally first. The included `k8s/helpdesk.yaml` is a prototype manifest only and uses a placeholder database URL; do not use it as-is for production. Kubernetes needs a database address reachable from the cluster and Secret-backed credentials. For Docker Desktop, a local image can be used after `docker build -t it-helpdesk:dev .`; then review and configure the manifest before applying.
