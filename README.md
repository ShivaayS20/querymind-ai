# QueryMind AI

QueryMind AI explains **why** a business metric changed. You upload business data, such as the Olist e-commerce dataset, and ask a question like *"Why did revenue decrease last month?"*. QueryMind resolves the question into exact metrics and periods, runs deterministic read-only SQL, splits the change into ranked contributing factors, and returns an answer in which every number is checked against the logged query results.

The full specification is in [docs/QUERYMIND_PROJECT.md](docs/QUERYMIND_PROJECT.md), and build status is tracked in [PROGRESS.md](PROGRESS.md).

## Start it (Windows, PowerShell)

Requirements: Docker Desktop.

```powershell
copy .env.example .env    # then replace every "change-me" value
docker compose up -d --build
curl http://localhost:8000/api/health
```

On first start, the database container creates the roles `qm_owner`, `app_rw` and `analyst_ro` and the `querymind` database. The API container then runs `alembic upgrade head` as `qm_owner` before it starts serving.

## Run the checks

```powershell
docker compose exec api ruff check .
docker compose exec api pytest -q
```

The tests create a throwaway database for each run, migrate it, and drop it afterwards.
