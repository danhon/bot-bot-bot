.DEFAULT_GOAL := check

FLEET_ROOT ?= $(HOME)/dev/reverse-proxy
FLEET_MK := $(FLEET_ROOT)/make/fleet.mk
LABELER_STATE ?= $(HOME)/.local/share/starfleet-labeler
COMPOSE := docker compose --env-file "$(LABELER_STATE)/compose.env" -f compose.yml -f compose.ubuntuplex.yml
ifeq ($(CLAIMS_PILOT),1)
COMPOSE += -f compose.claims-pilot.yml
endif
export GIT_SHA := $(shell git rev-parse HEAD)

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
