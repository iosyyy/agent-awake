#!/bin/sh
# Run the tests of the menu bar app. The same as `swift test` in app/, plus the path of the compiler plugin
# behind @Test: with only the Command Line Tools, SwiftPM 6.4 sometimes leaves it out and the build fails.
set -eu
cd "$(dirname "$0")/../app"
plugins="$(dirname "$(dirname "$(xcrun --find swiftc)")")/lib/swift/host/plugins/testing"
if [ -d "$plugins" ]; then set -- -Xswiftc -plugin-path -Xswiftc "$plugins" "$@"; fi
exec swift test "$@"
