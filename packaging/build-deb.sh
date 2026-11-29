#!/bin/sh
# Build the CardputerZero Store package on the CardputerZero itself (it never needs sudo):
#
#   sh packaging/build-deb.sh              a test build: placeholders allowed
#   sh packaging/build-deb.sh --release    the release build: any problem stops it
#
# It writes dist/sentryzero_<version>_arm64.deb and runs every Store check on it.
exec python3 "$(dirname "$0")/build_deb.py" "$@"
