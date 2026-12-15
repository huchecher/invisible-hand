#!/usr/bin/env bash
# Build commercial-grade macOS .dmg & portable .zip for Invisible Hand Pro v5.4.0
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
RELEASE_DIR="$ROOT_DIR/releases"
STAGE_DIR="$(mktemp -d /tmp/ihand-dmg-stage.XXXXXX)"
INSTALLER_APP="$STAGE_DIR/安装无形之手 Pro.app"
DMG_OUT="$RELEASE_DIR/InvisibleHandPro-v5.4.dmg"
ZIP_OUT="$RELEASE_DIR/invisible-hand-pro-v5.4-macos.zip"

trap 'rm -rf "$STAGE_DIR"' EXIT
mkdir -p "$RELEASE_DIR" "$INSTALLER_APP/Contents/MacOS" "$INSTALLER_APP/Contents/Resources/payload"

echo "[1/4] 编译图形化一键安装器 (安装无形之手 Pro.app)..."
swiftc -O "$ROOT_DIR/ui/InvisibleHandInstaller.swift" \
  -framework SwiftUI -framework AppKit \
  -o "$INSTALLER_APP/Contents/MacOS/InvisibleHandInstaller"

cp "$ROOT_DIR/assets/AppIcon.icns" "$INSTALLER_APP/Contents/Resources/AppIcon.icns"
cp "$ROOT_DIR/assets/icon-256.png" "$INSTALLER_APP/Contents/Resources/icon-256.png"

cat > "$INSTALLER_APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>安装无形之手 Pro</string>
  <key>CFBundleDisplayName</key><string>安装无形之手 Pro</string>
  <key>CFBundleIdentifier</key><string>com.hucheche.invisible-hand-installer</string>
  <key>CFBundleVersion</key><string>5.4.0</string>
  <key>CFBundleShortVersionString</key><string>5.4.0</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleExecutable</key><string>InvisibleHandInstaller</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
PLIST

echo "[2/4] 注入无形之手 Pro v5.4.0 源码载荷..."
rsync -a \
  --exclude '.git' \
  --exclude 'releases' \
  --exclude '__pycache__' \
  --exclude '*.pyc' \
  --exclude '.pytest_cache' \
  "$ROOT_DIR/" "$INSTALLER_APP/Contents/Resources/payload/"

# Strip extended attributes (FinderInfo/provenance) so codesign --verify --deep --strict passes cleanly!
xattr -cr "$INSTALLER_APP"
codesign --force --deep --sign - "$INSTALLER_APP"
codesign --verify --deep --strict "$INSTALLER_APP"
cp "$ROOT_DIR/FRIEND_GUIDE.md" "$STAGE_DIR/使用与接入指南.md"

echo "[3/4] 封装 macOS 磁盘映像 InvisibleHandPro-v5.4.dmg..."
rm -f "$DMG_OUT"
hdiutil create \
  -volname "无形之手 Pro v5.4" \
  -srcfolder "$STAGE_DIR" \
  -ov -format UDZO \
  "$DMG_OUT" >/dev/null

echo "[4/4] 同步生成便携源码压缩包 invisible-hand-pro-v5.4-macos.zip..."
rm -f "$ZIP_OUT"
(cd "$ROOT_DIR" && git archive --format=zip --prefix=invisible-hand-pro/ HEAD -o "$ZIP_OUT" 2>/dev/null || \
  zip -rq "$ZIP_OUT" ihand bin ui assets scripts skills tests install.sh FRIEND_GUIDE.md README.md pyproject.toml -x "*/__pycache__/*")

ls -lh "$DMG_OUT" "$ZIP_OUT"
