.DEFAULT_GOAL := test

UV ?= uv
PYTHON_VERSION ?= 3.13
FLEET_ROOT ?= $(HOME)/dev/reverse-proxy
FLEET_MK := $(FLEET_ROOT)/make/fleet.mk

-include $(FLEET_MK)
ifeq ($(wildcard $(FLEET_MK)),)
.PHONY: fleet-missing
fleet-missing:
	@echo "Fleet checkout missing at $(FLEET_ROOT)" >&2; exit 1
deploy install-units: fleet-missing
endif

.PHONY: deploy test
deploy:
	$(UV) sync --locked --python $(PYTHON_VERSION)

test:
	$(UV) run --locked --extra bot-console python -m unittest discover -s tests -v
