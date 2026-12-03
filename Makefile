# Find documentation in README.md under
# the heading "Makefile Options".

# The .env file can override ?= variables in the Makefile (e.g. OPENWISP_VERSION, IMAGE_REGISTRY)
include .env

# RELEASE_VERSION: version string used when tagging a new release.
RELEASE_VERSION = $(shell cat images/common/openwisp/VERSION)
SHELL := /bin/bash
.SILENT: clean pull start stop

default: compose-build

TAG = edge
# OPENWISP_VERSION: image tag used for pulling/pushing images (e.g. "edge", "latest", "25.10.0")
# Can be overridden via .env or command line. Not the same as RELEASE_VERSION
OPENWISP_VERSION ?= edge
IMAGE_REGISTRY ?= docker.io
# Use Docker Hub when IMAGE_REGISTRY is unset or empty.
ifeq ($(strip $(IMAGE_REGISTRY)),)
override IMAGE_REGISTRY := docker.io
endif
# TODO: Remove IMAGE_OWNER compatibility in the next major release.
ifneq ($(strip $(IMAGE_OWNER)),)
$(warning IMAGE_OWNER is deprecated. Use IMAGE_REGISTRY and IMAGE_NAMESPACE instead.)
endif
# Fall back to either the old IMAGE_OWNER (if set) or "openwisp" when IMAGE_NAMESPACE is unset or empty.
# TODO: Remove IMAGE_OWNER compatibility in the next major release.
ifeq ($(strip $(IMAGE_NAMESPACE)),)
override IMAGE_NAMESPACE := $(if $(strip $(IMAGE_OWNER)),$(IMAGE_OWNER),openwisp)
endif
IMAGE_PREFIX = $(IMAGE_REGISTRY)/$(IMAGE_NAMESPACE)
SKIP_PULL ?= false
SKIP_BUILD ?= false
SKIP_TESTS ?= false
DEV_MODE ?= False

# Pull
pull:
	printf '\e[1;34m%-6s\e[m\n' "Downloading OpenWISP images..."
	for image in 'openwisp-base' 'openwisp-nfs' 'openwisp-api' 'openwisp-dashboard' \
				 'openwisp-freeradius' 'openwisp-nginx' 'openwisp-openvpn' 'openwisp-postfix' \
				 'openwisp-websocket' ; do \
		docker pull --quiet $(IMAGE_PREFIX)/$${image}:$(OPENWISP_VERSION) || exit 1; \
	done

# Build
python-build: build.py
	python build.py change-secret-key

base-build:
	BUILD_ARGS_FILE=$$(cat .build.env 2>/dev/null); \
	for build_arg in $$BUILD_ARGS_FILE; do \
	    BUILD_ARGS+=" --build-arg $$build_arg"; \
	done; \
	docker build --tag $(IMAGE_PREFIX)/openwisp-base:intermedia-system \
	             --file ./images/openwisp_base/Dockerfile \
	             --target system ./images/; \
	docker build --tag $(IMAGE_PREFIX)/openwisp-base:intermedia-python \
	             --file ./images/openwisp_base/Dockerfile \
	             --target openwisp_python ./images/ \
	             $$BUILD_ARGS; \
	docker build --tag $(IMAGE_PREFIX)/openwisp-base:$(OPENWISP_VERSION) \
	             --file ./images/openwisp_base/Dockerfile \
	             $$BUILD_ARGS \
	             ./images/

nfs-build:
	docker build --tag $(IMAGE_PREFIX)/openwisp-nfs:$(OPENWISP_VERSION) \
	             --file ./images/openwisp_nfs/Dockerfile ./images/

compose-build: base-build
	docker compose build --parallel

# Test
.PHONY: runtests
runtests:
	make develop-runtests
	docker compose stop

develop-runtests:
	docker compose up -d
	./runtests

develop-pythontests:
	# OPENWISP_TEST_OPENVPN_IMAGE is used in tests to run OpenVPN tests with the
	# latest locally built image rather than the image published in the registries.
	OPENWISP_TEST_OPENVPN_IMAGE=$(IMAGE_PREFIX)/openwisp-openvpn:$(OPENWISP_VERSION) \
		OPENWISP_TEST_FREERADIUS_IMAGE=$(IMAGE_PREFIX)/openwisp-freeradius:$(OPENWISP_VERSION) \
		OPENWISP_TEST_DASHBOARD_IMAGE=$(IMAGE_PREFIX)/openwisp-dashboard:$(OPENWISP_VERSION) \
		python3 tests/runtests.py $(TEST_LABELS)

# Development
develop: compose-build
	docker compose up -d
	docker compose logs -f

# Clean
clean:
	printf '\e[1;34m%-6s\e[m\n' "Removing docker-openwisp..."
	docker compose stop &> /dev/null
	docker compose down --remove-orphans --volumes --rmi all &> /dev/null
	docker compose rm -svf &> /dev/null
	docker rmi --force $(IMAGE_PREFIX)/openwisp-base:intermedia-system \
				$(IMAGE_PREFIX)/openwisp-base:intermedia-python \
				$(IMAGE_PREFIX)/openwisp-base:$(OPENWISP_VERSION) \
				$(IMAGE_PREFIX)/openwisp-nfs:$(OPENWISP_VERSION) \
				`docker images -f "dangling=true" -q` \
				`docker images | grep openwisp/docker-openwisp | tr -s ' ' | cut -d ' ' -f 3` &> /dev/null

# Production
start:
	case "$(DEV_MODE)" in [Tt][Rr][Uu][Ee] | [Yy][Ee][Ss]) \
		printf '\e[1;31m%s\e[m\n' "DEV_MODE=True is for local development. Set DEV_MODE=False before using make start."; \
		exit 1;; esac
	if [ "$(SKIP_PULL)" == "false" ]; then \
		make pull; \
	fi
	printf '\e[1;34m%-6s\e[m\n' "Starting Services..."
	docker --log-level WARNING compose up -d
	printf '\e[1;32m%-6s\e[m\n' "Success: OpenWISP should be available at your dashboard domain in 2 minutes."

stop:
	printf '\e[1;31m%-6s\e[m\n' "Stopping OpenWISP services..."
	docker --log-level ERROR compose stop
	docker --log-level ERROR compose down --remove-orphans
	docker compose down --remove-orphans &> /dev/null

# Publish
publish:
	if [[ "$(SKIP_BUILD)" == "false" ]]; then \
		make compose-build nfs-build; \
	fi
	if [[ "$(SKIP_TESTS)" == "false" ]]; then \
		make runtests; \
	fi
	# CI builds Docker Hub images before overriding IMAGE_REGISTRY for publishing.
	# With SKIP_BUILD=true, use those existing namespace-only source tags.
	if [[ "$(SKIP_BUILD)" == "true" ]]; then \
		source_prefix=$(IMAGE_NAMESPACE); \
	else \
		source_prefix=$(IMAGE_PREFIX); \
	fi; \
	for image in 'openwisp-base' 'openwisp-nfs' 'openwisp-api' 'openwisp-dashboard' \
				 'openwisp-freeradius' 'openwisp-nginx' 'openwisp-openvpn' 'openwisp-postfix' \
				 'openwisp-websocket' ; do \
		source=$$source_prefix/$${image}:$(OPENWISP_VERSION); \
		destination=$(IMAGE_PREFIX)/$${image}:$(TAG); \
		if [ "$$source" != "$$destination" ]; then \
			docker tag "$$source" "$$destination" || exit 1; \
		fi; \
		docker push "$$destination" || exit 1; \
	done

release:
	make publish TAG=latest OPENWISP_VERSION=$(RELEASE_VERSION) SKIP_TESTS=true
	# A custom-registry release rebuilds before publishing the versioned tag.
	# SKIP_BUILD=true would otherwise use the Docker Hub source tags reserved for CI.
	if [[ "$(SKIP_BUILD)" == "true" || "$(IMAGE_REGISTRY)" == "docker.io" ]]; then \
		skip_build=true; \
	else \
		skip_build=false; \
	fi; \
	make publish TAG=$(RELEASE_VERSION) OPENWISP_VERSION=$(RELEASE_VERSION) SKIP_BUILD=$$skip_build SKIP_TESTS=true

bump:
	@if [ -z "$(VERSION)" ]; then \
		echo "ERROR: VERSION parameter required. Usage: make bump VERSION=X.Y.Z"; \
		exit 1; \
	fi
	python build.py bump-version "$(VERSION)"
