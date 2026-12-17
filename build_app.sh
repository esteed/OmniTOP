#!/bin/bash
# Assemble OmniTOP.app: a self-contained bundle that runs the desktop app from
# its Resources folder. It carries its own interpreter - a copy of the system
# Python's binary plus its core library, the whole stdlib and pywebview with
# everything it needs - so it runs on a vanilla Mac: no Xcode, no command line
# tools, no installed Python, no pip packages. Building needs the system Python
# (to copy from) and network access (to fetch the pywebview wheels).
# Output: dist/OmniTOP.app
set -euo pipefail
cd "$(dirname "$0")"

APP=dist/OmniTOP.app
VERSION=$(sed -n 's/^VERSION = "\(.*\)"/\1/p' server.py)

PY3=/usr/bin/python3
[ -x "$PY3" ] || PY3="$(command -v python3)"
FW=$("$PY3" -c 'import os, sys; print(os.path.dirname(os.path.dirname(os.path.realpath(sys.executable))))')
STUB="$FW/Resources/Python.app/Contents/MacOS/Python"      # the interpreter binary of a framework build
STDLIB=$("$PY3" -c 'import os; print(os.path.dirname(os.__file__))')   # .../lib/python3.x
STDLIB_NAME=$(basename "$STDLIB")
PYVER=$("$PY3" -c 'import sys; print("%d.%d" % sys.version_info[:2])')
PYABI=$("$PY3" -c 'import sys; print("cp%d%d" % sys.version_info[:2])')
WV=$("$PY3" -c 'import importlib.metadata as md; print("pywebview==" + md.version("pywebview"))' 2>/dev/null || echo "pywebview")

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/omnitop" "$APP/Contents/lib"
cp desktop.py server.py sysmon.py perfmon.py gpumon.py netwatch.py pcapcap.py agent.py settings.py latency.py discover.py pushinstall.py "$APP/Contents/Resources/omnitop/"
cp -R web "$APP/Contents/Resources/omnitop/web"
mkdir -p "$APP/Contents/Resources/omnitop/linux"
cp linux/omnitop-agent.py "$APP/Contents/Resources/omnitop/linux/omnitop-agent.py"

# A real copy of the stdlib: on another Mac the framework it came from may not
# exist. The compiled modules inside don't reference the framework's path (they
# take Python's symbols from the loaded core library and use the system's own
# /usr/lib libraries), so the copy needs no fixing up.
cp -R "$STDLIB" "$APP/Contents/lib/$STDLIB_NAME"
SITEPKG="$APP/Contents/lib/$STDLIB_NAME/site-packages"
rm -rf "$SITEPKG"                                          # drop the build's copy; the bundle gets its own

# pywebview with everything it needs. The pyobjc pieces come as universal2
# wheels, so the same bundle also runs on Intel Macs; the pure-python ones
# (pywebview, bottle, proxy_tools, typing_extensions) work everywhere as is.
"$PY3" -m pip install --quiet --only-binary=:all: \
    --platform macosx_11_0_universal2 --python-version "$PYVER" --implementation cp --abi "$PYABI" \
    --target "$SITEPKG" pyobjc-core pyobjc-framework-Cocoa pyobjc-framework-Quartz \
    pyobjc-framework-security pyobjc-framework-UniformTypeIdentifiers pyobjc-framework-WebKit
"$PY3" -m pip install --quiet --no-deps --target "$SITEPKG" \
    "$WV" bottle proxy_tools typing_extensions

if [ -x "$STUB" ]; then
    # Framework build (every usual macOS Python): copy the binary and the core
    # library it loads, and point the copy at the library next to it.
    cp "$STUB" "$APP/Contents/MacOS/Python"
    cp "$FW/Python3" "$APP/Contents/Python3"
    install_name_tool -change "@executable_path/../../../../Python3" "@executable_path/../Python3" \
        "$APP/Contents/MacOS/Python" 2>/dev/null
    codesign -f -s - "$APP/Contents/MacOS/Python"
else
    # Plain unix-style build: the binary carries its paths inside, so a copy works as is.
    cp "$("$PY3" -c 'import os, sys; print(os.path.realpath(sys.executable))')" "$APP/Contents/MacOS/Python"
fi

cat > "$APP/Contents/MacOS/omniTop" <<LAUNCH
#!/bin/bash
# Run the omniTop desktop app from the bundle's resources, with the bundled
# interpreter: the process then lives inside this bundle and macOS calls the
# app by its name instead of "Python".
DIR="\$(cd "\$(dirname "\$0")/../Resources/omnitop" && pwd)"
exec "\$(dirname "\$0")/Python" "\$DIR/desktop.py" "\$@"
LAUNCH
chmod +x "$APP/Contents/MacOS/omniTop"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>CFBundleName</key><string>omniTop</string>
	<key>CFBundleDisplayName</key><string>omniTop</string>
	<key>CFBundleIdentifier</key><string>local.omnitop</string>
	<key>CFBundleVersion</key><string>$VERSION</string>
	<key>CFBundleShortVersionString</key><string>$VERSION</string>
	<key>CFBundleExecutable</key><string>omniTop</string>
	<key>CFBundlePackageType</key><string>APPL</string>
	<key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
	<key>LSMinimumSystemVersion</key><string>11.0</string>
	<key>NSHighResolutionCapable</key><true/>
	<key>NSPrincipalClass</key><string>NSApplication</string>
</dict>
</plist>
PLIST

echo "built $APP (version $VERSION)"
