SHELL := /bin/sh
COMPOSE ?= docker compose

.DEFAULT_GOAL := help

.PHONY: help setup up down logs ps migrate test check smoke backend-test frontend-test clean

help:
	@echo "IntelliWorld development commands"
	@echo "  make setup          Create .env from .env.example when absent"
	@echo "  make up             Build and start the complete stack"
	@echo "  make down           Stop the stack (data is preserved)"
	@echo "  make logs           Follow service logs"
	@echo "  make ps             Show service and health status"
	@echo "  make migrate        Apply database migrations"
	@echo "  make test           Run backend and frontend test suites"
	@echo "  make check          Run static checks and tests"
	@echo "  make smoke          Verify a running Compose stack"
	@echo "  make clean          Show the explicit destructive volume-removal command"

setup:
	@test -f .env || cp .env.example .env

up: setup
	$(COMPOSE) up --build -d

down:
	$(COMPOSE) down

logs:
	$(COMPOSE) logs --follow --tail=200

ps:
	$(COMPOSE) ps

migrate: setup
	$(COMPOSE) run --rm migrate

backend-test:
	$(COMPOSE) run --rm --no-deps api pytest

frontend-test:
	$(COMPOSE) run --rm --no-deps frontend-test

test: backend-test frontend-test

check:
	./scripts/check.sh

smoke:
	./scripts/smoke.sh

clean:
	@echo "This removes IntelliWorld PostgreSQL and application-data volumes."
	@echo "Run explicitly if intended: docker compose down --volumes"
