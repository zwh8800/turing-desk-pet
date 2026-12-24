#!/bin/sh
# 由 C 版画橘猫源图重新生成 TuringDeskPet 的应用图标（macos/TuringDeskPet/AppIcon.icns）。
# 源图必须是不透明、满幅的 1024×1024 PNG；圆角与投影由 macOS 裁切，不预烘焙。
set -eu
here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/../.." && pwd)"
source="$here/riso-cat-1024.png"
master="$root/build/AppIcon-1024.png"
mkdir -p "$root/build"
cp "$source" "$master"

iconset="$root/build/AppIcon.iconset"
rm -rf "$iconset"
mkdir -p "$iconset"
sips -z 16 16 "$master" --out "$iconset/icon_16x16.png" >/dev/null
sips -z 32 32 "$master" --out "$iconset/icon_16x16@2x.png" >/dev/null
sips -z 32 32 "$master" --out "$iconset/icon_32x32.png" >/dev/null
sips -z 64 64 "$master" --out "$iconset/icon_32x32@2x.png" >/dev/null
sips -z 128 128 "$master" --out "$iconset/icon_128x128.png" >/dev/null
sips -z 256 256 "$master" --out "$iconset/icon_128x128@2x.png" >/dev/null
sips -z 256 256 "$master" --out "$iconset/icon_256x256.png" >/dev/null
sips -z 512 512 "$master" --out "$iconset/icon_256x256@2x.png" >/dev/null
sips -z 512 512 "$master" --out "$iconset/icon_512x512.png" >/dev/null
cp "$master" "$iconset/icon_512x512@2x.png"
iconutil -c icns "$iconset" -o "$root/macos/TuringDeskPet/AppIcon.icns"
echo "已生成 $root/macos/TuringDeskPet/AppIcon.icns"
