#!/bin/sh
# Same script for deb, rpm and Arch. The AppArmor profile is loaded only where user namespaces are
# restricted (Ubuntu 23.10+): older AppArmor versions cannot parse it.
if [ -e /proc/sys/kernel/apparmor_restrict_unprivileged_userns ] && command -v apparmor_parser >/dev/null 2>&1; then
    cp /opt/m365linux/apparmor/m365linux /etc/apparmor.d/m365linux
    apparmor_parser -r /etc/apparmor.d/m365linux || echo "m365linux: could not load the AppArmor profile" >&2
fi
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database -q /usr/share/applications
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -q -t /usr/share/icons/hicolor
exit 0
