#!/bin/sh
# Put the developer version of SentryZero into the CardputerZero's app list (needs sudo):
#
#   sudo sh <checkout>/packaging/dev/install-dev.sh "<checkout>" "$USER"
#
# It always starts the code in <checkout>, so updating that folder updates the app.
# The Store package will replace this.
set -e
REPO="${1:?usage: sudo sh install-dev.sh <checkout> <user>}"
APP_USER="${2:?usage: sudo sh install-dev.sh <checkout> <user>}"
APPLAUNCH=/usr/share/APPLaunch

mkdir -p "$APPLAUNCH/applications" "$APPLAUNCH/bin" "$APPLAUNCH/share/images"

# a small starter script, the way M5Stack's own Python example installs apps
cat > "$APPLAUNCH/bin/sentryzero-dev" <<EOF
#!/bin/sh
exec "$REPO/.venv/bin/python" -m sentryzero app "\$@"
EOF
chmod 0755 "$APPLAUNCH/bin/sentryzero-dev"

"$REPO/.venv/bin/python" -c "from sentryzero.ui.icon import render_icon; render_icon(128).save('$APPLAUNCH/share/images/sentryzero-dev.png')"

cat > "$APPLAUNCH/applications/sentryzero-dev.desktop" <<EOF
[Desktop Entry]
Name=SentryZero
Exec=$APPLAUNCH/bin/sentryzero-dev
Terminal=false
Icon=share/images/sentryzero-dev.png
Type=Application
EOF

# the app draws on the screen and reads the keyboard
for grp in video input; do
    if getent group "$grp" >/dev/null; then usermod -aG "$grp" "$APP_USER" || true; fi
done

echo "SentryZero is now in the app list."
echo "Remove it with: sudo sh $REPO/packaging/dev/remove-dev.sh"
