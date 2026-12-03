#!/bin/bash

export DEBIAN_FRONTEND=noninteractive
export USER_INSTALL_PATH=/opt/openwisp
export GIT_PATH=${GIT_PATH:-https://github.com/openwisp/docker-openwisp.git}

# Terminal colors
export RED='\033[1;31m'
export GRN='\033[1;32m'
export YLW='\033[1;33m'
export BLU='\033[1;34m'
export NON='\033[0m'

start_step() { printf '\e[1;34m%-70s\e[m' "$1" && echo "$1" &>>"$LOG_FILE"; }
report_ok() { echo -e ${GRN}" done"${NON}; }
report_error() { echo -e ${RED}" error"${NON}; }
# Match the variable name exactly to avoid reading similarly named settings.
get_env() { grep "^$1=" "$2" | cut -d'=' -f 2-50; }
# Update values without evaluating configuration or user input as shell code.
set_env() {
	local env_file=$INSTALL_PATH/.env
	local temp_file
	[[ -f "$env_file" && -r "$env_file" ]] || error_msg "Cannot read the configuration file."
	temp_file=$(mktemp "$env_file.XXXXXX") || error_msg "Creating the configuration file failed."
	if ! (
		while IFS= read -r env_line || [[ -n "$env_line" ]]; do
			if [[ "$env_line" == "$1="* ]]; then
				printf '%s=%s\n' "$1" "$2" || exit 1
			else
				printf '%s\n' "$env_line" || exit 1
			fi
		done <"$env_file" || exit 1
		if ! grep -q "^$1=" "$env_file"; then
			printf '%s=%s\n' "$1" "$2"
		fi
	) >"$temp_file" ||
		! chmod --reference="$env_file" "$temp_file" ||
		! mv -T -- "$temp_file" "$env_file"; then
		rm -f -- "$temp_file"
		error_msg "Updating configuration failed."
	fi
}

# Publish complete copies without following destination symlinks or directories.
copy_env() {
	local source="$1" target="$2" temporary
	[[ ! -d "$target" ]] || return 1
	temporary=$(mktemp "${target}.XXXXXX") || return 1
	if ! cp -p -- "$source" "$temporary" || ! mv -T -- "$temporary" "$target"; then
		rm -f -- "$temporary"
		return 1
	fi
}

finish_configuration() {
	rm -f -- "$ENV_BACKUP.pending" || error_msg "Removing the recovery backup failed. Preserve $ENV_BACKUP.pending before retrying."
}

check_status() {
	if [ $1 -eq 0 ]; then
		report_ok
	else
		error_msg "$2"
	fi
}

# Returns true if the backup .env exists and contains app secrets
has_backup_with_secrets() {
	[[ -f "$ENV_BACKUP" ]] &&
		[[ -n "$(get_env "DB_USER" "$ENV_BACKUP")" ]] &&
		[[ -n "$(get_env "DB_PASS" "$ENV_BACKUP")" ]] &&
		[[ -n "$(get_env "DJANGO_SECRET_KEY" "$ENV_BACKUP")" ]]
}

error_msg() {
	report_error
	echo -e ${RED}${1}${NON}
	echo -e ${RED}"Check logs at $LOG_FILE"${NON}
	exit 1
}

error_msg_with_continue() {
	if [[ "$non_interactive" == true ]]; then
		error_msg "Cannot continue in non-interactive mode: $1"
	fi
	report_error
	echo -ne ${RED}${1}${NON}
	read reply
	if [[ ! $reply =~ ^[Yy]$ ]]; then
		exit 1
	fi
}

apt_install() {
	local options=(--yes)
	if [[ "$non_interactive" == true ]]; then
		options+=(-o Dpkg::Options::=--force-confold)
	fi
	apt "${options[@]}" install "$@"
}

apt_dependenices_setup() {
	start_step "Setting up dependencies..."
	apt_install python3 python3-pip git python3-dev gawk libffi-dev libssl-dev gcc make curl jq &>>"$LOG_FILE"
	check_status $? "Python dependencies installation failed."
}

get_version_from_user() {
	if [[ -z "$openwisp_version" ]]; then
		echo -ne "${GRN}OpenWISP Version (leave blank for latest stable release): ${NON}"
		read -r openwisp_version || [[ -n "$openwisp_version" ]] || error_msg "No version input received."
		# Trim CRLF and any whitespace before the carriage return in piped answers.
		openwisp_version="${openwisp_version%"${openwisp_version##*[![:space:]]}"}"
	fi
	if [[ -z "$openwisp_version" ]]; then
		openwisp_version=$(curl -L --silent https://api.github.com/repos/openwisp/docker-openwisp/releases/latest | jq -r .tag_name)
	fi
}

setup_docker() {
	start_step "Setting up docker..."
	docker info &>/dev/null
	if [ $? -eq 0 ]; then
		report_ok
	else
		curl -fsSL 'https://get.docker.com' -o "${USER_INSTALL_PATH}/get-docker.sh" &>>"$LOG_FILE"
		sh "${USER_INSTALL_PATH}/get-docker.sh" &>>"$LOG_FILE"
		docker info &>/dev/null
		check_status $? "Docker installation failed."
	fi
}

download_docker_openwisp() (
	local version="$1"
	local remote_refs ref download_dir
	local pending="$ENV_BACKUP.pending"
	local ref_exists=false
	start_step "Downloading docker-openwisp..."
	if [ -z "$GIT_BRANCH" ]; then
		if [[ "$version" == "edge" ]]; then
			GIT_BRANCH="master"
		else
			GIT_BRANCH="$version"
		fi
	fi

	if ! git check-ref-format "refs/heads/$GIT_BRANCH" &>>"$LOG_FILE" ||
		! remote_refs=$(git ls-remote --exit-code -- "$GIT_PATH" "refs/heads/$GIT_BRANCH" "refs/tags/$GIT_BRANCH" 2>>"$LOG_FILE"); then
		error_msg "Cannot find or access version/branch '$GIT_BRANCH'."
	fi
	printf '%s\n' "$remote_refs" >>"$LOG_FILE"
	# ls-remote patterns also match suffixes, so check the returned full ref names.
	while read -r _ ref; do
		if [[ "$ref" == "refs/heads/$GIT_BRANCH" || "$ref" == "refs/tags/$GIT_BRANCH" ]]; then
			ref_exists=true
			break
		fi
	done <<<"$remote_refs"
	[[ "$ref_exists" == true ]] || error_msg "Cannot find or access version/branch '$GIT_BRANCH'."

	# A failed checkout may leave a default .env. Keep it away from live settings
	# so a retry cannot mistake it for the configuration that needs backing up.
	download_dir=$(mktemp -d "${INSTALL_PATH}.download.XXXXXX") || error_msg "Creating the download directory failed."
	trap 'rm -rf -- "$download_dir"' EXIT
	trap 'exit 1' HUP INT TERM
	if ! git clone --depth 1 --branch "$GIT_BRANCH" -- "$GIT_PATH" "$download_dir/checkout" &>>"$LOG_FILE"; then
		error_msg "docker-openwisp download failed. The existing checkout and backup were not replaced. Fix the download and retry."
	fi
	# A pending copy remains authoritative across interrupted restores and retries.
	if [[ -e "$pending" || -L "$pending" ]]; then
		if [[ ! -f "$pending" || -L "$pending" ]]; then
			error_msg "Invalid recovery backup at $pending. Preserve it and inspect the installation before retrying."
		fi
	elif [[ -f "$INSTALL_PATH/.env" ]]; then
		if ! copy_env "$INSTALL_PATH/.env" "$pending" &>>"$LOG_FILE"; then
			error_msg "Saving the recovery configuration failed."
		fi
	fi
	if [[ -f "$pending" ]]; then
		if ! copy_env "$pending" "$ENV_BACKUP" &>>"$LOG_FILE"; then
			error_msg "Saving the existing configuration failed."
		fi
		if ! rm -rf -- "$INSTALL_PATH" &>>"$LOG_FILE"; then
			error_msg "Removing the old checkout failed. Saved settings are in $pending."
		fi
	elif [[ -e "$INSTALL_PATH" || -L "$INSTALL_PATH" ]]; then
		# An empty destination is safe to replace; never remove an unknown checkout.
		if ! rmdir -- "$INSTALL_PATH" &>>"$LOG_FILE"; then
			error_msg "The installation directory is not empty and has no .env. Check $INSTALL_PATH before retrying."
		fi
	fi
	if ! mv -T -- "$download_dir/checkout" "$INSTALL_PATH" &>>"$LOG_FILE"; then
		error_msg "Moving the downloaded checkout failed. Check $INSTALL_PATH and preserve any backup.env before retrying."
	fi
	rmdir -- "$download_dir"
)

setup_docker_openwisp() {
	local use_env_file=false
	echo -e ${GRN}"\nOpenWISP Configuration:"${NON}
	get_version_from_user
	if [[ -z "$env_path" ]]; then
		echo -ne ${GRN}"Do you have .env file? Enter filepath (leave blank for ad-hoc configuration): "${NON}
		read -r env_path || [[ -n "$env_path" ]] || error_msg "No configuration input received."
		env_path="${env_path%"${env_path##*[![:space:]]}"}"
	fi
	if [[ ! -f "$env_path" && "$non_interactive" != true ]]; then
		# Prevent issues when users reinstall carelessly
		if [[ ! -f "$INSTALL_PATH/.env" ]] && ! has_backup_with_secrets && docker volume inspect "docker-openwisp_postgres_data" &>/dev/null; then
			{
				echo -e "${RED}ERROR: Database volume exists but .env is missing.${NON}"
				echo ""
				echo "Generating new credentials would break access to the existing database."
				echo ""
				echo "Option 1 - Restore your previous .env and re-run this script."
				echo "Option 2 - Wipe the database and start fresh (ALL DATA WILL BE LOST), e.g.:"
				echo -e "  ${YLW}cd $INSTALL_PATH && docker compose down --volumes${NON}"
			} | tee -a "$LOG_FILE"
			exit 1
		fi
		# Dashboard Domain
		echo -ne ${GRN}"(1/5) Enter dashboard domain: "${NON}
		read dashboard_domain
		domain=$(echo "$dashboard_domain" | cut -f2- -d'.')
		# API Domain
		echo -ne ${GRN}"(2/5) Enter API domain (blank for api.${domain}): "${NON}
		read api_domain
		# VPN domain
		echo -ne ${GRN}"(3/5) Enter OpenVPN domain (blank for openvpn.${domain}, N to disable module): "${NON}
		read vpn_domain
		# Site manager email
		echo -ne ${GRN}"(4/5) Site manager email: "${NON}
		read django_default_email
		# SSL Configuration
		echo -ne ${GRN}"(5/5) Use Let's Encrypt SSL? (y/N, blank for no): "${NON}
		read use_letsencrypt
	else
		if ! copy_env "$env_path" "$ENV_USER" &>>"$LOG_FILE"; then
			error_msg "Copying the supplied .env to the staging file failed."
		fi
		use_env_file=true
	fi
	echo ""

	download_docker_openwisp "$openwisp_version" || exit 1

	cd "$INSTALL_PATH" &>>"$LOG_FILE"
	check_status $? "docker-openwisp download failed."

	# The original path may no longer exist after replacing the checkout.
	if [[ "$use_env_file" == false ]]; then
		# Dashboard Domain
		set_env "DASHBOARD_DOMAIN" "$dashboard_domain"
		# API Domain
		if [[ -z "$api_domain" ]]; then
			set_env "API_DOMAIN" "api.${domain}"
		else
			set_env "API_DOMAIN" "$api_domain"
		fi
		# Respect an explicit Radius setting and enable it by default for new installs.
		case "${USE_OPENWISP_RADIUS-True}" in
		True) set_env "USE_OPENWISP_RADIUS" "True" ;;
		False) set_env "USE_OPENWISP_RADIUS" "False" ;;
		*) error_msg "USE_OPENWISP_RADIUS must be True or False." ;;
		esac
		# VPN domain
		if [[ -z "$vpn_domain" ]]; then
			set_env "VPN_DOMAIN" "openvpn.${domain}"
			set_env CELERY_SERVICE_NETWORK_MODE "service:openvpn"
		elif [[ "${vpn_domain,,}" == "n" ]]; then
			set_env "VPN_DOMAIN" ""
			set_env CELERY_SERVICE_NETWORK_MODE ""
		else
			set_env "VPN_DOMAIN" "$vpn_domain"
		fi
		# Site manager email
		set_env "EMAIL_DJANGO_DEFAULT" "$django_default_email"
		# Set new secrets only if not previously set
		if has_backup_with_secrets; then
			for config in DB_USER DB_PASS DJANGO_SECRET_KEY; do
				value=$(get_env "$config" "$ENV_BACKUP")
				set_env "$config" "$value"
			done
		else
			python3 "$INSTALL_PATH/build.py" change-secret-key >/dev/null
			python3 "$INSTALL_PATH/build.py" change-database-credentials >/dev/null
		fi
		# SSL Configuration
		use_letsencrypt_lower=$(echo "$use_letsencrypt" | tr '[:upper:]' '[:lower:]')
		if [[ "$use_letsencrypt_lower" == "y" || "$use_letsencrypt_lower" == "yes" ]]; then
			set_env "SSL_CERT_MODE" "Yes"
		else
			set_env "SSL_CERT_MODE" "SelfSigned"
		fi
		# Other
		hostname=$(echo "$django_default_email" | cut -d @ -f 2)
		set_env "POSTFIX_ALLOWED_SENDER_DOMAINS" "$hostname"
		set_env "POSTFIX_MYHOSTNAME" "$hostname"
	else
		copy_env "$ENV_USER" "$INSTALL_PATH/.env" &>>"$LOG_FILE" || error_msg "Restoring the staged configuration failed. Preserve $ENV_USER before retrying."
	fi
	# The selected version takes precedence over a supplied .env image tag.
	set_env "OPENWISP_VERSION" "$openwisp_version"
	set_env "DEV_MODE" "False"

	start_step "Configuring docker-openwisp..."
	report_ok
	start_step "Starting images docker-openwisp (this will take a while)..."
	make start -C "$INSTALL_PATH/" &>>"$LOG_FILE"
	check_status $? "Starting openwisp failed."
	finish_configuration
	if [[ "$use_env_file" == true ]]; then
		rm -f -- "$ENV_USER" || error_msg "Removing the staging file failed."
	fi
}

upgrade_docker_openwisp() {
	local compose_version
	if ! compose_version=$(docker compose version --short 2>>"$LOG_FILE") ||
		! dpkg --compare-versions "${compose_version#v}" ge 2.33.1; then
		error_msg "Docker Compose 2.33.1 or later is required. Upgrade the Docker Compose plugin and retry."
	fi
	echo -e ${GRN}"\nOpenWISP Configuration:"${NON}
	get_version_from_user
	echo ""

	download_docker_openwisp "$openwisp_version" || exit 1

	cd "$INSTALL_PATH" &>>"$LOG_FILE"
	check_status $? "docker-openwisp download failed."

	start_step "Configuring docker-openwisp..."
	# Copy settings from the backup and ignore comments or invalid lines.
	while IFS= read -r line || [[ -n "$line" ]]; do
		[[ "$line" =~ ^([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]] || continue
		set_env "${BASH_REMATCH[1]}" "${BASH_REMATCH[2]}"
	done <"$ENV_BACKUP" || error_msg "Reading the saved configuration failed."
	# Apply the selected version last so the backup cannot restore the old image tag.
	set_env "OPENWISP_VERSION" "$openwisp_version"
	set_env "DEV_MODE" "False"
	report_ok

	# Download before shutdown so image pulls do not extend service downtime.
	if [[ "${SKIP_PULL:-false}" == "false" ]]; then
		start_step "Downloading OpenWISP images..."
		make pull -C "$INSTALL_PATH/" &>>"$LOG_FILE"
		check_status $? "Downloading OpenWISP images failed."
		# make pull excludes dependencies. Match startup's reuse of cached images.
		start_step "Downloading dependency images..."
		docker compose pull --ignore-buildable --policy missing &>>"$LOG_FILE"
		check_status $? "Downloading dependency images failed."
	fi
	# Recreate networks as well as containers when upgrade settings change.
	start_step "Stopping OpenWISP services..."
	docker compose down &>>"$LOG_FILE"
	check_status $? "Stopping OpenWISP services failed."

	start_step "Starting images docker-openwisp (this will take a while)..."
	make start -C "$INSTALL_PATH/" SKIP_PULL=true &>>"$LOG_FILE"
	check_status $? "Starting openwisp failed."
	finish_configuration
}

give_information_to_user() {
	dashboard_domain=$(get_env "DASHBOARD_DOMAIN" "$INSTALL_PATH/.env")
	db_user=$(get_env "DB_USER" "$INSTALL_PATH/.env")
	db_pass=$(get_env "DB_PASS" "$INSTALL_PATH/.env")

	echo -e ${GRN}"\nYour setup is ready, your dashboard should be available on https://${dashboard_domain} in 2 minutes.\n"
	if [[ "$non_interactive" == true ]]; then
		echo "Change the default dashboard login after installation. Database credentials are stored in $INSTALL_PATH/.env."
		return
	fi
	echo -e "You can login on the dashboard with"
	echo -e "    username: admin"
	echo -e "    password: admin"
	echo -e "Please remember to change these credentials.\n"
	echo -e "Random database user and password generate by the script:"
	echo -e "    username: ${db_user}"
	echo -e "    password: ${db_pass}"
	echo -e "Please note them, might be helpful for accessing postgresql data in future.\n"${NON}
}

upgrade_debian() {
	apt_dependenices_setup
	upgrade_docker_openwisp
	dashboard_domain=$(get_env "DASHBOARD_DOMAIN" "$INSTALL_PATH/.env")
	echo -e ${GRN}"\nYour upgrade was successfully done."
	echo -e "Your dashboard should be available on https://${dashboard_domain} in 2 minutes.\n"${NON}
}

install_debian() {
	apt_dependenices_setup
	setup_docker
	setup_docker_openwisp
	give_information_to_user
}

init_setup() {
	if [[ "$1" == "upgrade" ]]; then
		echo -e ${GRN}"Welcome to OpenWISP auto-upgradation script."
		echo -e "You are running the upgrade option to change version of"
		echo -e "OpenWISP already setup with this script.\n"${NON}
	else
		echo -e ${GRN}"Welcome to OpenWISP auto-installation script."
		echo -e "Please ensure following requirements:"
		echo -e "  - Fresh instance"
		echo -e "  - 2GB RAM (Minimum)"
		echo -e "  - Root privileges"
		echo -e "  - Supported systems"
		echo -e "    - Debian: 11, 12 & 13"
		echo -e "    - Ubuntu 22.04, 24.04 & 26.04"
		echo -e ${YLW}"\nUse -u, --upgrade [path] to upgrade an existing installation.\n"${NON}
	fi

	if [ "$EUID" -ne 0 ]; then
		echo -e ${RED}"Please run with root privileges."${NON}
		exit 1
	fi

	mkdir -p "$USER_INSTALL_PATH"
	echo "" >"$LOG_FILE"

	start_step "Checking your system capabilities..."
	apt update &>>"$LOG_FILE"
	apt_install lsb-release &>>"$LOG_FILE"
	system_id=$(lsb_release --id --short)
	system_release=$(lsb_release --release --short)
	incompatible_message="$system_id $system_release is not supported. Installation might fail, continue anyway? (Y/n): "

	if [[ "$system_id" == "Debian" || "$system_id" == "Ubuntu" ]]; then
		case "$system_release" in
		22.04 | 24.04 | 26.04 | 11 | 12 | 13)
			if [[ "$1" == "upgrade" ]]; then
				report_ok && upgrade_debian
			else
				report_ok && install_debian
			fi
			;;
		*)
			error_msg_with_continue "$incompatible_message"
			install_debian
			;;
		esac
	else
		error_msg_with_continue "$incompatible_message"
		install_debian
	fi
}

init_help() {
	echo -e ${GRN}"Welcome to OpenWISP auto-installation script.\n"

	echo -e "Please ensure following requirements:"
	echo -e "  - Fresh instance"
	echo -e "  - 2GB RAM (Minimum)"
	echo -e "  - Root privileges"
	echo -e "  - Supported systems"
	echo -e "    - Debian: 11, 12 & 13"
	echo -e "    - Ubuntu 22.04, 24.04 & 26.04\n"
	echo -e "  -i, --install [path]: (default) Install OpenWISP. Default path is /opt/openwisp"
	echo -e "  -u, --upgrade [path]: Change an OpenWISP installation deployed with this script"
	echo -e "  --version <version>: OpenWISP release tag or edge"
	echo -e "  --env-file <path>: Existing .env file for installation (not upgrades)"
	echo -e "  --non-interactive: Never prompt; requires --version and, for installation, --env-file"
	echo -e "  -h, --help: See this help message"
	echo -e ${NON}
}

valid_version() {
	local name="$1" component
	local LC_ALL=C
	case "$name" in
	'' | -* | /* | */ | *..* | *//* | *'@{'* | *[[:cntrl:][:space:]~^:?*\\\[]* | *.) return 1 ;;
	esac
	while [[ -n "$name" ]]; do
		component=${name%%/*}
		[[ "$component" != .* && "$component" != *.lock ]] || return 1
		[[ "$name" == */* ]] || break
		name=${name#*/}
	done
}

## Parse command line arguments
non_interactive=false
openwisp_version=''
env_path=''
while test $# != 0; do
	case "$1" in
	-i | --install) action='install' ;;
	-u | --upgrade) action='upgrade' ;;
	-h | --help)
		action='help'
		break
		;;
	--non-interactive) non_interactive=true ;;
	--version | --env-file)
		if [[ -z "$2" || "$2" == -* ]]; then
			printf '%s requires a value.\n' "$1" >&2
			exit 1
		fi
		if [[ "$1" == "--version" ]]; then
			openwisp_version="$2"
		else
			env_path="$2"
		fi
		shift
		;;
	*)
		printf 'Unknown option: %s\n' "$1" >&2
		exit 1
		;;
	esac
	case "$1" in
	-i | --install | -u | --upgrade)
		if [[ -n "$2" && "$2" != -* ]]; then
			USER_INSTALL_PATH=$(realpath -m "$2")
			shift
		fi
		;;
	esac
	shift
done

# Validate options before creating directories, installing packages, or replacing files.
if [[ "$action" != "help" ]]; then
	if [[ -n "$openwisp_version" ]] && ! valid_version "$openwisp_version"; then
		echo "Invalid --version: $openwisp_version" >&2
		exit 1
	fi
	if [[ "$non_interactive" == true && -z "$openwisp_version" ]]; then
		echo "--version is required in non-interactive mode." >&2
		exit 1
	fi
	if [[ "$action" == "upgrade" && -n "$env_path" ]]; then
		echo "--env-file cannot be used with --upgrade; existing settings are preserved." >&2
		exit 1
	fi
	if [[ "$non_interactive" == true && "$action" != "upgrade" && -z "$env_path" ]]; then
		echo "--env-file is required for non-interactive installation." >&2
		exit 1
	fi
	if [[ -n "$env_path" ]]; then
		if [[ ! -f "$env_path" || ! -r "$env_path" ]]; then
			echo "Cannot read --env-file: $env_path" >&2
			exit 1
		fi
		# A marker keeps command substitution from stripping newlines in filenames.
		env_path=$(realpath -- "$env_path" && printf '.') || exit 1
		env_path=${env_path%$'\n.'}
		if [[ "$env_path" -ef "${USER_INSTALL_PATH}/autoinstall.log" ]]; then
			echo "--env-file cannot point to the installer log. Move the configuration file and retry." >&2
			exit 1
		fi
	fi
fi

if [[ "$non_interactive" == true ]]; then
	export GIT_TERMINAL_PROMPT=0
fi

# Define dependent paths after the installation path is decided.
export INSTALL_PATH="${USER_INSTALL_PATH}/docker-openwisp"
export LOG_FILE="${USER_INSTALL_PATH}/autoinstall.log"
export ENV_USER="${USER_INSTALL_PATH}/config.env"
export ENV_BACKUP="${USER_INSTALL_PATH}/backup.env"

## Init script
if [[ "$action" == "help" ]]; then
	init_help
elif [[ "$action" == "upgrade" ]]; then
	init_setup upgrade
else
	init_setup
fi
