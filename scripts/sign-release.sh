#!/bin/zsh
set -euo pipefail

root="${0:A:h:h}"
version="$(tr -d '[:space:]' < "$root/VERSION")"
sdk="$root/build/sparkle-sdk"
account=ProperTimeWiFi
archive="ProperTime-WiFi-$version.zip"
url="https://github.com/Crebain-Intelligence/propertime-wifi/releases/download/v$version/"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

"$root/scripts/prepare-sparkle.sh" "$sdk"
expected="$(plutil -extract SUPublicEDKey raw "$root/mac_app/Info.plist")"
if [[ "$("$sdk/bin/generate_keys" --account "$account" -p)" != "$expected" ]]; then
  print -u2 "Restore the app's Sparkle signing key to the Keychain before signing."
  exit 1
fi
ln "$root/dist/$archive" "$work/$archive" 2>/dev/null || cp "$root/dist/$archive" "$work/$archive"
"$sdk/bin/generate_appcast" --account "$account" --download-url-prefix "$url" "$work"
feed="$work/appcast.xml"
"$sdk/bin/sign_update" --account "$account" --verify "$feed"
signature="$(/usr/bin/python3 - "$feed" "$url$archive" "$version" "$work/$archive" <<'PY'
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

feed, url, version, archive = sys.argv[1:]
sparkle = "{http://www.andymatuschak.org/xml-namespaces/sparkle}"
item, = ET.parse(feed).findall("./channel/item")
enclosure = item.find("enclosure")
if (item.findtext(sparkle + "version") != version or enclosure.get("url") != url
        or int(enclosure.get("length")) != Path(archive).stat().st_size):
    sys.exit("The appcast does not match the release archive.")
print(enclosure.attrib[sparkle + "edSignature"])
PY
)"
"$sdk/bin/sign_update" --account "$account" --verify "$work/$archive" "$signature"
mv "$feed" "$root/dist/appcast.xml"
