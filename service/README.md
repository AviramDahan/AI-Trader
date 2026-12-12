# AI-Trader service

- [Backend](server/): FastAPI entry point in `server/main.py`; data access in
  `server/database.py`; role startup and production checks in
  `server/cloud_runtime.py`.
- [Frontend](frontend/): React/Vite dashboard and Telegram Mini App.
- [Research](../research/): offline comparisons, export schemas and fixtures.
- [Deployment](../deploy/DEPLOYMENT.md): role separation, migrations and
  rollback. Reading this guide does not require running deployment scripts.

## Local validation

CI uses Python 3.11 and Node.js 22. Use an isolated checkout; do not copy a
production `.env`, database, or Telegram session into it.

From the repository root, with the backend dependencies installed in an
isolated environment:

```sh
python scripts/test_news_isolated.py service/server/tests/test_collection_isolation.py service/server/tests/test_news_quality.py service/server/tests/test_news_pipeline.py
```

The pytest bootstrap prevents the deployment `.env` and selected inherited
service settings from being loaded during collection, and directs the default
SQLite path to a temporary directory. It is not a network sandbox. Use the
isolated news runner for the supported offline news tests; integration tests
that need PostgreSQL require a **disposable** database via `TEST_POSTGRES_URL`,
not a deployment URL. They create and drop test schemas in that database.
Cloud readiness already runs the PostgreSQL and container suites separately.

```sh
cd service/frontend
npm ci
npm run build -- --base /AI-Trader/
node test-signal-presentation.cjs
npm run test:research
npm run test:activity
```

Vite serves local development on port 3000 and proxies `/api` and `/health`
to port 8000. All validation here is paper-only or synthetic; do not connect
a real broker or a live notification destination for tests.
