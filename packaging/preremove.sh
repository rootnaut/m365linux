#!/bin/sh
# deb passes "upgrade", rpm passes 1 on upgrade: keep the profile then. Arch runs this on removal only.
case "$1" in upgrade|1) exit 0 ;; esac
if [ -f /etc/apparmor.d/m365linux ]; then
    command -v apparmor_parser >/dev/null 2>&1 && apparmor_parser -R /etc/apparmor.d/m365linux 2>/dev/null
    rm -f /etc/apparmor.d/m365linux
fi
exit 0
