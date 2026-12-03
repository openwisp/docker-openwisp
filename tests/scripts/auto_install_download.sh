#!/bin/bash
# Exercise the real Git download without installing packages or starting services.
source <(sed '/^## Init script$/,$d' "$AUTO_INSTALL_SCRIPT")
INSTALL_PATH="$TEST_INSTALL_PATH"
ENV_BACKUP="$TEST_ENV_BACKUP"
LOG_FILE="$TEST_LOG_FILE"
download_docker_openwisp "$openwisp_version"
printf 'Download completed.\n'
