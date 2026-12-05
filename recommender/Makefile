.DEFAULT_GOAL := check

FLEET_ROOT ?= $(HOME)/dev/reverse-proxy
FLEET_MK := $(FLEET_ROOT)/make/fleet.mk
COMPOSE := docker compose -f compose.yml -f compose.ubuntuplex.yml

-include $(FLEET_MK)
ifeq ($(wildcard $(FLEET_MK)),)
.PHONY: fleet-missing
fleet-missing:
	@echo "Fleet checkout missing at $(FLEET_ROOT)" >&2; exit 1
deploy: fleet-missing
endif

.PHONY: check deploy
check:
	$(COMPOSE) config --quiet

deploy:
	GIT_SHA="$$(git rev-parse HEAD)" BUILD_TIME="$$(date -u +%Y-%m-%dT%H:%M:%SZ)" $(FLEET_GATE) $(COMPOSE) up -d --build
	$(FLEET_PROBE)
