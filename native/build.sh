#!/bin/sh
set -eu
task_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
mkdir -p "$task_root/build" "$task_root/runtime/swift-cache"
# Build beside the target and rename into place: a running helper keeps its old inode.
tmp_bin="$task_root/build/.md-helper.$$"
/usr/bin/swiftc -parse-as-library -O -module-cache-path "$task_root/runtime/swift-cache" "$task_root/native/MDHelper.swift" -o "$tmp_bin" -framework AppKit -framework ApplicationServices -framework ScreenCaptureKit
/usr/bin/codesign --force --sign - --identifier local.marvelous.mcp.helper "$tmp_bin"
mv -f "$tmp_bin" "$task_root/build/md-helper"

# Optional LaunchServices helper for MD_HELPER_MODE=app: macOS attributes Accessibility to
# "MDHelper.app" itself, independent of whether Codex, Claude or Terminal started the
# broker. Trade-off: the bundle is only ad-hoc signed, so the Accessibility grant is bound
# to this exact build (cdhash), and swiftc output is not byte-reproducible. The app is
# therefore rebuilt only when its sources change; then grant Accessibility again.
source_hash=$(cat "$task_root/native/MDHelper.swift" "$0" | /usr/bin/shasum -a 256 | cut -d' ' -f1)
stamp="$task_root/build/MDHelper.app/Contents/Resources/source-sha256"
if [ -f "$stamp" ] && [ "$(cat "$stamp")" = "$source_hash" ]; then
  echo "MDHelper.app unchanged (keeps its Accessibility grant)"
  exit 0
fi
app_tmp="$task_root/build/.MDHelper.app.$$"
rm -rf "$app_tmp"
mkdir -p "$app_tmp/Contents/MacOS" "$app_tmp/Contents/Resources"
cp "$task_root/build/md-helper" "$app_tmp/Contents/MacOS/md-helper"
printf '%s' "$source_hash" > "$app_tmp/Contents/Resources/source-sha256"
cat > "$app_tmp/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleIdentifier</key><string>local.marvelous.mcp.helper</string>
  <key>CFBundleName</key><string>MDHelper</string>
  <key>CFBundleDisplayName</key><string>Marvelous MCP Helper</string>
  <key>CFBundleExecutable</key><string>md-helper</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>0.2.0</string>
  <key>CFBundleVersion</key><string>2</string>
  <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>LSUIElement</key><true/>
</dict>
</plist>
PLIST
/usr/bin/codesign --force --sign - --identifier local.marvelous.mcp.helper "$app_tmp"
rm -rf "$task_root/build/MDHelper.app"
mv "$app_tmp" "$task_root/build/MDHelper.app"
