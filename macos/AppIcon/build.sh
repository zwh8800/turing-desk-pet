#!/bin/sh
# 由 render.swift 重新生成 TuringDeskPet 的应用图标（macos/TuringDeskPet/AppIcon.icns）。
set -eu
here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/../.." && pwd)"
mkdir -p "$root/build"
xcrun swiftc -swift-version 5 -O "$here/render.swift" -o "$root/build/render-app-icon"
"$root/build/render-app-icon" "$root/build/AppIcon-1024.png"

iconset="$root/build/AppIcon.iconset"
rm -rf "$iconset"
mkdir -p "$iconset"
sips -z 16 16 "$root/build/AppIcon-1024.png" --out "$iconset/icon_16x16.png" >/dev/null
sips -z 32 32 "$root/build/AppIcon-1024.png" --out "$iconset/icon_16x16@2x.png" >/dev/null
sips -z 32 32 "$root/build/AppIcon-1024.png" --out "$iconset/icon_32x32.png" >/dev/null
sips -z 64 64 "$root/build/AppIcon-1024.png" --out "$iconset/icon_32x32@2x.png" >/dev/null
sips -z 128 128 "$root/build/AppIcon-1024.png" --out "$iconset/icon_128x128.png" >/dev/null
sips -z 256 256 "$root/build/AppIcon-1024.png" --out "$iconset/icon_128x128@2x.png" >/dev/null
sips -z 256 256 "$root/build/AppIcon-1024.png" --out "$iconset/icon_256x256.png" >/dev/null
sips -z 512 512 "$root/build/AppIcon-1024.png" --out "$iconset/icon_256x256@2x.png" >/dev/null
sips -z 512 512 "$root/build/AppIcon-1024.png" --out "$iconset/icon_512x512.png" >/dev/null
cp "$root/build/AppIcon-1024.png" "$iconset/icon_512x512@2x.png"
iconutil -c icns "$iconset" -o "$root/macos/TuringDeskPet/AppIcon.icns"
echo "已生成 $root/macos/TuringDeskPet/AppIcon.icns"
