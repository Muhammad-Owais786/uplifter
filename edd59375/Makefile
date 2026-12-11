.PHONY: install dev test lint check serve worker init-db docker-build docker-up docker-down

install:
	python -m pip install -e .

dev:
	python -m pip install -e ".[dev,postgres,sqlserver]"

test:
	python -m pytest

lint:
	python -m ruff check src tests alembic

check: lint test

serve:
	dotnet-migrator serve --reload

worker:
	dotnet-migrator worker

init-db:
	dotnet-migrator init-db

docker-build:
	docker compose build

docker-up:
	docker compose up --build -d

docker-down:
	docker compose down
