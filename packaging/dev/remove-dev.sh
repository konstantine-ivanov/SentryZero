#!/bin/sh
# Take the developer version of SentryZero out of the app list again (needs sudo).
set -e
APPLAUNCH=/usr/share/APPLaunch
rm -f "$APPLAUNCH/applications/sentryzero-dev.desktop" "$APPLAUNCH/bin/sentryzero-dev" \
      "$APPLAUNCH/share/images/sentryzero-dev.png"
echo "SentryZero (developer version) removed from the app list."
