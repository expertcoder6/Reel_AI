SHELL := /bin/bash
.PHONY: setup up down logs ps migrate test test-frontend e2e demo health cleanup

setup:
	./scripts/setup.sh
up:
	docker compose up --build
down:
	docker compose down
logs:
	docker compose logs -f
ps:
	docker compose ps
migrate:
	docker compose exec backend alembic upgrade head
test:
	docker compose exec backend pytest
test-frontend:
	cd frontend && npm install && npm run typecheck && npm test
e2e:
	cd frontend && npm install && npx playwright install chromium && npm run e2e
demo:
	python3 scripts/mock_demo.py
health:
	./scripts/health_check.sh
cleanup:
	./scripts/cleanup.sh
