#!/bin/sh
# Build "Agent Awake.app" from app/ into dist/. Needs the Xcode Command Line Tools, not Xcode.
# The app is signed ad hoc: fine on the Mac that built it. To hand it to others it would have to be
# signed with a Developer ID and notarised by Apple.
set -eu
root=$(cd "$(dirname "$0")/.." && pwd)
build=${BUILD_DIR:-"$root/app/.build"}
out=${DIST_DIR:-"$root/dist"}
version=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' "$root/agent_awake/__init__.py")
[ -n "$version" ] || { echo "no version found" >&2; exit 1; }

cd "$root/app"
# Without the prefix maps the program would contain the path of this folder, and with it a user name.
set -- -c release --product AgentAwake --scratch-path "$build" \
  -Xswiftc -file-prefix-map -Xswiftc "$root=." -Xswiftc -file-prefix-map -Xswiftc "$build=.build"
swift build "$@"
bin=$(swift build "$@" --show-bin-path)

app="$out/Agent Awake.app"
id=io.github.iosyyy.agent-awake
if [ -e "$app" ] && [ "$(plutil -extract CFBundleIdentifier raw "$app/Contents/Info.plist" 2>/dev/null)" != "$id" ]; then
  echo "$app is something else; not replacing it" >&2
  exit 1
fi
mkdir -p "$out"
stage=$(mktemp -d "$out/.build.XXXXXX")
trap 'rm -rf "$stage"' EXIT
new="$stage/Agent Awake.app"
mkdir -p "$new/Contents/MacOS"
cp "$bin/AgentAwake" "$new/Contents/MacOS/AgentAwake"
# The program itself, so that the app can install it. -B: writing into the app would break its signature.
mkdir -p "$new/Contents/Resources/program"
languages=en
for folder in "$root"/app/Languages/*.lproj; do
  plutil -lint -s "$folder/Localizable.strings"
  cp -R "$folder" "$new/Contents/Resources/"
  languages="$languages $(basename "$folder" .lproj)"
done
(cd "$root" && find agent_awake -name '*.py' | cpio -pdm --quiet "$new/Contents/Resources/program")
cat > "$new/Contents/Resources/agent-awake" <<'RUN'
#!/bin/sh
here=$(cd "$(dirname "$0")" && pwd) || exit 1
for python in /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
  [ -x "$python" ] || continue
  # Without Apple's developer tools /usr/bin/python3 only asks to install them.
  if [ "$python" = /usr/bin/python3 ] && ! /usr/bin/xcode-select -p >/dev/null 2>&1; then continue; fi
  "$python" -I -S -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null || continue
  exec "$python" -B -I -S "$here/program/agent_awake" "$@"
done
echo "Python 3.9 or newer is needed. Run this in Terminal, then try again: xcode-select --install" >&2
exit 1
RUN
chmod 755 "$new/Contents/Resources/agent-awake"
strip -S -x "$new/Contents/MacOS/AgentAwake"
cat > "$new/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Agent Awake</string>
  <key>CFBundleIdentifier</key><string>$id</string>
  <key>CFBundleExecutable</key><string>AgentAwake</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$version</string>
  <key>CFBundleVersion</key><string>$version</string>
  <key>CFBundleDevelopmentRegion</key><string>en</string>
  <key>CFBundleLocalizations</key><array>$(printf '<string>%s</string>' $languages)</array>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>LSUIElement</key><true/>
  <key>NSHumanReadableCopyright</key><string>MIT License</string>
</dict></plist>
PLIST
codesign --force --sign - "$new"
codesign --verify --strict "$new"
strings - "$new/Contents/MacOS/AgentAwake" > "$stage/strings"
found=0
grep -F -e "$HOME/" -e "$root/" -e "$build/" "$stage/strings" >&2 || found=$?
case $found in
  1) ;; # none of them
  0) echo "the program contains a path from this Mac" >&2; exit 1 ;;
  *) echo "could not look for paths in the program" >&2; exit 1 ;;
esac
if [ -e "$app" ]; then mv "$app" "$stage/old.app"; fi
if ! mv "$new" "$app"; then
  if [ -e "$stage/old.app" ] && ! mv "$stage/old.app" "$app"; then
    trap - EXIT
    echo "your previous app is now in $stage" >&2
  fi
  exit 1
fi
echo "built $app ($version)"
