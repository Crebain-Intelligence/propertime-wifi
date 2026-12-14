#!/bin/zsh
set -euo pipefail

SOURCE_ROOT="${0:A:h}"
ENGINE_ROOT="${SOURCE_ROOT:h}"
OUTPUT_ROOT="$ENGINE_ROOT/dist"
APP_PATH="$OUTPUT_ROOT/ProperTime Wi-Fi.app"
CONTENTS="$APP_PATH/Contents"
VERSION="$(tr -d '[:space:]' < "$ENGINE_ROOT/VERSION")"
PYTHON="$ENGINE_ROOT/.venv/bin/python"
BUILD_WORK="$(mktemp -d)"
trap 'rm -rf "$BUILD_WORK"' EXIT

SDK="$BUILD_WORK/sparkle"
"$ENGINE_ROOT/scripts/prepare-sparkle.sh" "$SDK"

rm -rf "$APP_PATH"
mkdir -p "$CONTENTS/MacOS" "$CONTENTS/Resources/engine"

MINIMUM_MACOS="$(plutil -extract LSMinimumSystemVersion raw "$SOURCE_ROOT/Info.plist")"
xcrun swiftc \
  -target "$(uname -m)-apple-macosx$MINIMUM_MACOS" \
  -swift-version 5 \
  -F "$SDK" -framework Sparkle -Xlinker -rpath -Xlinker @executable_path/../Frameworks \
  -framework SwiftUI \
  -framework AppKit \
  -framework UserNotifications \
  -o "$CONTENTS/MacOS/ProperTimeWiFi" \
  "$SOURCE_ROOT/ReleaseNotes.swift" \
  "$SOURCE_ROOT/AssignmentSelection.swift" \
  "$SOURCE_ROOT/AppUpdate.swift" \
  "$SOURCE_ROOT/main.swift" \
  "$SOURCE_ROOT/StatusClock.swift" \
  "$SOURCE_ROOT/SetupAssistant.swift" \
  "$SOURCE_ROOT/ProperTimeWiFiApp.swift"

mkdir -p "$CONTENTS/Frameworks"
ditto "$SDK/Sparkle.framework" "$CONTENTS/Frameworks/Sparkle.framework"
cp "$ENGINE_ROOT/CHANGELOG.md" "$CONTENTS/Resources/CHANGELOG.md"
cp "$SDK/LICENSE" "$CONTENTS/Resources/Sparkle-LICENSE.txt"
cp "$SOURCE_ROOT/Info.plist" "$CONTENTS/Info.plist"
plutil -replace CFBundleShortVersionString -string "$VERSION" "$CONTENTS/Info.plist"
plutil -replace CFBundleVersion -string "$VERSION" "$CONTENTS/Info.plist"
cp "$ENGINE_ROOT/config.example.json" "$CONTENTS/Resources/engine/config.example.json"
cp "$ENGINE_ROOT/requirements.txt" "$CONTENTS/Resources/engine/requirements.txt"
rsync -a --prune-empty-dirs --include '*/' --include '*.py' --exclude '*' \
  "$ENGINE_ROOT/propertime_wifi/" "$CONTENTS/Resources/engine/propertime_wifi/"

"$PYTHON" "$ENGINE_ROOT/scripts/bundle-dependencies.py" \
  "$ENGINE_ROOT/requirements.txt" "$CONTENTS/Resources/engine/vendor/"

ICONSET="$BUILD_WORK/AppIcon.iconset"
mkdir -p "$ICONSET"
for spec in \
  '16 icon_16x16.png' \
  '32 icon_16x16@2x.png' \
  '32 icon_32x32.png' \
  '64 icon_32x32@2x.png' \
  '128 icon_128x128.png' \
  '256 icon_128x128@2x.png' \
  '256 icon_256x256.png' \
  '512 icon_256x256@2x.png' \
  '512 icon_512x512.png' \
  '1024 icon_512x512@2x.png'; do
  size="${spec%% *}"
  name="${spec#* }"
  sips -z "$size" "$size" "$SOURCE_ROOT/Assets/AppIcon.png" \
    --out "$ICONSET/$name" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$CONTENTS/Resources/AppIcon.icns"

codesign --force --deep --sign - "$APP_PATH"
print "Built $APP_PATH"

