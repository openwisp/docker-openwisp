#!/bin/bash
# Inject failures at filesystem and service boundaries, using real Git and files.
source <(sed '/^## Init script$/,$d' "$AUTO_INSTALL_SCRIPT")
INSTALL_PATH="$TEST_INSTALL_PATH"
ENV_BACKUP="$TEST_ENV_BACKUP"
ENV_USER="$TEST_ENV_USER"
export LOG_FILE="$TEST_LOG_FILE"

cp() {
	if [[ "$TEST_FAILURE" == restore-copy && "${!#}" == "$INSTALL_PATH/.env."* ]]; then
		return 1
	fi
	if [[ "$TEST_FAILURE" == staging-copy && "${!#}" == "$ENV_USER."* ]]; then
		return 1
	fi
	if [[ "$TEST_FAILURE" == pending-copy && "${!#}" == "$ENV_BACKUP.pending."* ]]; then
		return 1
	fi
	if [[ "$TEST_FAILURE" == backup-copy && "${!#}" == "$ENV_BACKUP."* ]]; then
		[[ "${!#}" == "$ENV_BACKUP.pending."* ]] || return 1
	fi
	command cp "$@"
}
chmod() {
	[[ "$TEST_FAILURE" != settings-mode ]] || return 1
	command chmod "$@"
}
mv() {
	local target="${!#}" stage
	case "$target" in
	"$ENV_BACKUP.pending") stage=pending ;;
	"$ENV_BACKUP") stage=backup ;;
	"$INSTALL_PATH") stage=checkout ;;
	"$INSTALL_PATH/.env") stage=settings ;;
	"$ENV_USER") stage=staging ;;
	esac
	if [[ "$TEST_FAILURE" == "$stage-move" && "${failure_used:-false}" == false ]]; then
		failure_used=true
		return 1
	fi
	command mv "$@" || return
	[[ "$TEST_FAILURE" != "after-$stage" ]] || exit 99
}
rm() {
	local target="${!#}"
	if [[ "$TEST_FAILURE" == remove-checkout && "$target" == "$INSTALL_PATH" ]]; then
		# Simulate a removal that succeeds only partly.
		command rm -f "$INSTALL_PATH/.env"
		return 1
	fi
	if [[ "$TEST_FAILURE" == finish && "$target" == "$ENV_BACKUP.pending" ]]; then
		return 1
	fi
	command rm "$@"
}
eval "$(declare -f set_env | sed '1s/set_env/original_set_env/')"
set_env() {
	original_set_env "$@" || return
	if [[ "$TEST_FAILURE" == restore-kill && "$1" == DB_PASS ]]; then
		kill -KILL "$BASHPID"
	fi
	if [[ "$TEST_FAILURE" == restore && "$1" == DB_PASS ]]; then
		exit 99
	fi
}
docker() {
	if [[ "$*" == 'compose version --short' ]]; then
		printf '2.33.1\n'
		return
	fi
	printf 'docker %s\n' "$*" >>"$TEST_COMMANDS"
	[[ "$TEST_FAILURE" != "docker-$2" ]]
}
make() {
	printf 'make %s\n' "$1" >>"$TEST_COMMANDS"
	if [[ "$1" == start ]]; then
		command cp "$INSTALL_PATH/.env" "$TEST_STARTED"
	fi
	[[ "$TEST_FAILURE" != "make-$1" ]]
}
if [[ "${action:-install}" == upgrade ]]; then
	upgrade_docker_openwisp
else
	setup_docker_openwisp
fi
