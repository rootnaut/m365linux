#!/bin/sh
# Starts M365 Linux with its own Python. -I: no PYTHONPATH, user site-packages or current folder on the path.
here=$(dirname "$(readlink -f "$0")")
exec "$here/python/bin/python3" -I -m m365linux "$@"
