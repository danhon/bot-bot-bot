.DEFAULT_GOAL := deploy

FLEET_ROOT ?= $(HOME)/dev/reverse-proxy
FLEET_MK := $(FLEET_ROOT)/make/fleet.mk
UV ?= uv
NPM ?= npm
NODE ?= node

-include $(FLEET_MK)
ifeq ($(wildcard $(FLEET_MK)),)
.PHONY: fleet-missing
fleet-missing:
	@echo "Fleet checkout missing at $(FLEET_ROOT)" >&2; exit 1
deploy install-units: fleet-missing
endif

.PHONY: deploy
deploy:
	$(UV) sync --locked --project ../.. --python 3.13
	$(FLEET_GATE) $(NPM) --prefix ../../renderer ci --ignore-scripts --no-audit --no-fund
	PLAYWRIGHT_SKIP_BROWSER_GC=1 $(FLEET_GATE) $(NODE) ../../renderer/node_modules/playwright/cli.js install chromium --only-shell
