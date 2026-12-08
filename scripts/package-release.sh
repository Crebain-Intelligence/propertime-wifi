#!/bin/zsh
set -euo pipefail

PROJECT_ROOT="${0:A:h:h}"
VERSION="$(tr -d '[:space:]' < "$PROJECT_ROOT/VERSION")"
APP_PATH="$PROJECT_ROOT/dist/ProperTime Wi-Fi.app"
ARCHIVE_PATH="$PROJECT_ROOT/dist/ProperTime-WiFi-$VERSION.zip"

if [[ ! -d "$APP_PATH" ]]; then
  "$PROJECT_ROOT/mac_app/build-app.sh"
fi

rm -f "$ARCHIVE_PATH"
ditto -c -k --sequesterRsrc --keepParent "$APP_PATH" "$ARCHIVE_PATH"
codesign --verify --deep --strict "$APP_PATH"
print "Packaged $ARCHIVE_PATH"

