#!/bin/bash
# Exercise dpkg's real conffile handling in a temporary installation root.
source <(sed '/^## Init script$/,$d' "$AUTO_INSTALL_SCRIPT")
export LOG_FILE="$TEST_DIRECTORY/install.log"
for version in 1 2; do
	package="$TEST_DIRECTORY/package-$version"
	mkdir -p "$package/DEBIAN" "$package/etc"
	printf 'Package: openwisp-config-test\nVersion: %s\nArchitecture: all\nMaintainer: Test <test@example.com>\nDescription: Conffile test\n' "$version" >"$package/DEBIAN/control"
	printf '/etc/openwisp-config-test.conf\n' >"$package/DEBIAN/conffiles"
	printf 'packaged version %s\n' "$version" >"$package/etc/openwisp-config-test.conf"
	dpkg-deb --build "$package" "$TEST_DIRECTORY/$version.deb" >/dev/null || exit 1
done
dpkg --log="$TEST_DIRECTORY/dpkg.log" --force-not-root --root="$TEST_DIRECTORY/root" --install "$TEST_DIRECTORY/1.deb" >/dev/null || exit 1
printf 'operator configuration\n' >"$TEST_DIRECTORY/root/etc/openwisp-config-test.conf"
apt() {
	local argument
	local options=()
	for argument; do
		case "$argument" in
		Dpkg::Options::=*) options+=("${argument#*=}") ;;
		esac
	done
	dpkg --log="$TEST_DIRECTORY/dpkg.log" --force-not-root --root="$TEST_DIRECTORY/root" "${options[@]}" --install "$TEST_DIRECTORY/2.deb"
}
apt_dependenices_setup
