.DEFAULT_GOAL := check

FLEET_ROOT ?= $(HOME)/dev/reverse-proxy
FLEET_MK := $(FLEET_ROOT)/make/fleet.mk
COMPOSE := docker compose -f compose.yml -f compose.ubuntuplex.yml
export GIT_SHA := $(shell git rev-parse HEAD)
export BUILD_TIME := $(shell date -u +%Y-%m-%dT%H:%M:%SZ)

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
	$(FLEET_GATE) $(COMPOSE) up -d --build
	$(FLEET_PROBE)
