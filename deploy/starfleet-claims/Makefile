.DEFAULT_GOAL := check

UV ?= uv
PYTHON_VERSION ?= 3.13
FLEET_ROOT ?= $(HOME)/dev/reverse-proxy
FLEET_MK := $(FLEET_ROOT)/make/fleet.mk

-include $(FLEET_MK)
ifeq ($(wildcard $(FLEET_MK)),)
.PHONY: fleet-missing
fleet-missing:
	@echo "Fleet checkout missing at $(FLEET_ROOT)" >&2; exit 1
deploy install-units check: fleet-missing
endif

.PHONY: check deploy
check: fleet-check

deploy:
	$(FLEET_GATE) $(UV) sync --locked --python $(PYTHON_VERSION) --project ../..
