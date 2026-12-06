.DEFAULT_GOAL := check

FLEET_ROOT ?= $(HOME)/dev/reverse-proxy
FLEET_MK := $(FLEET_ROOT)/make/fleet.mk
BOT_CONSOLE_ENV ?= $(HOME)/.config/bot-console/compose.env
COMPOSE := docker compose -f compose.yml -f compose.ubuntuplex.yml
LIVE_COMPOSE := $(COMPOSE) --env-file "$(BOT_CONSOLE_ENV)"

-include $(FLEET_MK)
ifeq ($(wildcard $(FLEET_MK)),)
.PHONY: fleet-missing
fleet-missing:
	@echo "deploy: the fleet checkout is required" >&2; exit 1
deploy: fleet-missing
endif

.PHONY: check preflight deploy logs
check:
	BOT_CONSOLE_OPERATOR=operator@example.test BOT_CONSOLE_ORIGIN=https://node.example.test:8443 $(COMPOSE) config --quiet

preflight:
	$(LIVE_COMPOSE) config --format json | python3 ../check_deploy.py

deploy: preflight
	BUILD_SHA="$$(git rev-parse HEAD)" $(FLEET_GATE) $(LIVE_COMPOSE) up --build --wait -d
	$(FLEET_PROBE)

logs:
	$(LIVE_COMPOSE) logs --tail 100 app
