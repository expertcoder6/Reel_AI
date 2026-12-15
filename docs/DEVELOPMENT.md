# Development

```bash
cd backend
python3.12 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
pytest
ruff check .
mypy app
```

Run `uvicorn` outside Docker by setting `DATABASE_URL`, `REDIS_URL` and `STORAGE_ROOT` to local values.

```bash
cd frontend && npm install && npm run dev
```

After the first successful install, commit `package-lock.json`, switch the frontend Dockerfile to
`npm ci`, and pin Python versions (`pip freeze`).

Rules: business logic goes in `services` or `agents`, not endpoints; never log keys or raw provider
bodies; never add a code path that calls a provider without `quota_service.authorize`.
