#!/bin/bash
# Exercise real Git downloads and upgrade recovery without starting services.
source <(sed '/^## Init script$/,$d' "$AUTO_INSTALL_SCRIPT")
INSTALL_PATH="$TEST_INSTALL_PATH"
ENV_BACKUP="$TEST_ENV_BACKUP"
LOG_FILE="$TEST_LOG_FILE"
docker() {
	if [[ "$*" == "compose version --short" ]]; then
		printf '2.33.1\n'
	else
		printf 'docker %s\n' "$*" >>"$TEST_COMMANDS"
	fi
}
make() {
	printf 'make %s\n' "$1" >>"$TEST_COMMANDS"
	if [[ "$1" == start ]]; then
		cp "$INSTALL_PATH/.env" "$INSTALL_PATH/started.env"
	fi
}
if [[ "${TEST_UPGRADE:-false}" == true ]]; then
	upgrade_docker_openwisp
else
	download_docker_openwisp "$openwisp_version" || exit 1
fi
printf 'Download completed.\n'
