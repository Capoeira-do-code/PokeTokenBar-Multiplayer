#!/bin/bash
# PokeTokenBar.app 번들 조립 + /Applications 설치
set -euo pipefail
cd "$(dirname "$0")/.."

INSTALL=1
case "$*" in
    --no-install) INSTALL=0 ;;
    "") ;;
    *) echo "Usage: $0 [--no-install]" >&2; exit 2 ;;
esac

VERSION="2.5.8"
APP_NAME="PokeTokenBar"
BUILD_DIR="build"
OUTPUT_APP="$BUILD_DIR/$APP_NAME.app"
STAGING_DIR=$(mktemp -d /tmp/poketokenbar-app.XXXXXX)
trap 'rm -rf "$STAGING_DIR"' EXIT
APP="$STAGING_DIR/$APP_NAME.app"
SOURCE_COMMIT="$(git rev-parse --verify HEAD 2>/dev/null || true)"
if [[ ! "$SOURCE_COMMIT" =~ ^[0-9a-f]{40}$ ]]; then SOURCE_COMMIT=""; fi

# README 가 Apple Silicon + Intel 지원을 약속하므로 배포 바이너리는 universal(arm64 + x86_64)이어야 한다.
# `swift build --arch arm64 --arch x86_64` 는 Xcode(xcbuild)가 필요해 Command Line Tools 만으로는 실패하므로
# 아키텍처별로 따로 빌드한 뒤 lipo 로 합친다. 로컬 개발에서 빌드 시간을 줄이려면 PTB_NATIVE_ARCH_ONLY=1.
ARCHS=(arm64 x86_64)
if [[ "${PTB_NATIVE_ARCH_ONLY:-0}" == "1" ]]; then
    [[ "${PTB_REQUIRE_STABLE_SIGN:-0}" == "1" ]] && { echo "   ✗ 릴리스 빌드는 PTB_NATIVE_ARCH_ONLY 를 쓸 수 없다 (universal 필수)." >&2; exit 1; }
    ARCHS=("$(uname -m)")
fi
SWIFT_BUILD_DIR="${PTB_SWIFT_BUILD_DIR:-.build}"
SLICES=()
for arch in "${ARCHS[@]}"; do
    echo "==> swift build -c release --arch $arch"
    # Xcode 27 uses the same Products/Release path for both targets.
    # Keep each slice in its own build directory until lipo combines them.
    ARCH_BUILD_DIR="$SWIFT_BUILD_DIR/universal/$arch"
    swift build --scratch-path "$ARCH_BUILD_DIR" -c release --arch "$arch" --product "$APP_NAME"
    SLICES+=("$(swift build --scratch-path "$ARCH_BUILD_DIR" -c release --arch "$arch" --product "$APP_NAME" --show-bin-path)/$APP_NAME")
done

echo "==> $APP 조립"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
lipo -create "${SLICES[@]}" -output "$APP/Contents/MacOS/$APP_NAME"
# llvm-lipo accepts a single architecture per verification on Xcode 27.
for arch in "${ARCHS[@]}"; do
    lipo "$APP/Contents/MacOS/$APP_NAME" -verify_arch "$arch"
done
echo "   archs: $(lipo -archs "$APP/Contents/MacOS/$APP_NAME")"
# 심볼 strip — 릴리스 바이너리 1.84MB → 0.80MB(-57%). codesign 전에 수행(서명 무효화 방지).
strip -rSTx "$APP/Contents/MacOS/$APP_NAME" 2>/dev/null || strip -rSx "$APP/Contents/MacOS/$APP_NAME"
cp LICENSE "$APP/Contents/Resources/LICENSE-PokeTokenBar"
cp ../LICENSE "$APP/Contents/Resources/LICENSE-Multiplayer"
cp assets/AppIcon.icns "$APP/Contents/Resources/AppIcon.icns"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleIdentifier</key><string>io.github.chattymin.poketokenbar</string>
    <key>CFBundleName</key><string>$APP_NAME</string>
    <key>CFBundleExecutable</key><string>$APP_NAME</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>$VERSION</string>
    <key>CFBundleVersion</key><string>$VERSION</string>
    <key>PTBSourceCommit</key><string>$SOURCE_COMMIT</string>
    <key>LSMinimumSystemVersion</key><string>14.0</string>
    <key>CFBundleIconFile</key><string>AppIcon</string>
    <key>LSUIElement</key><true/>
    <key>NSLocalNetworkUsageDescription</key><string>Connect to nearby trainers and sync your game with your own devices.</string>
    <key>NSHighResolutionCapable</key><true/>
    <key>CFBundleURLTypes</key>
    <array>
        <dict>
            <key>CFBundleURLName</key><string>io.github.chattymin.poketokenbar.agent</string>
            <key>CFBundleURLSchemes</key><array><string>poketokenbar</string></array>
        </dict>
    </array>
</dict>
</plist>
PLIST

# Keep the old LaunchAgent definition so SMAppService can query and unregister it
# when upgrading. New login items register the main app.
mkdir -p "$APP/Contents/Library/LaunchAgents"
cat > "$APP/Contents/Library/LaunchAgents/io.github.chattymin.poketokenbar.login.plist" <<AGENT
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>io.github.chattymin.poketokenbar.login</string>
    <key>ProgramArguments</key>
    <array>
        <string>/Applications/$APP_NAME.app/Contents/MacOS/$APP_NAME</string>
    </array>
    <key>RunAtLoad</key><true/>
    <key>KeepAlive</key>
    <dict>
        <key>SuccessfulExit</key><false/>
    </dict>
    <key>ThrottleInterval</key><integer>10</integer>
    <key>LimitLoadToSessionType</key><string>Aqua</string>
    <key>ProcessType</key><string>Interactive</string>
</dict>
</plist>
AGENT

echo "==> codesign"
# The repository may be managed by Finder/File Provider under Documents. Build
# and sign in /tmp so those services cannot reattach FinderInfo between cleanup
# and codesign.
xattr -cr "$APP"
SIGN_IDENTITY="${CODESIGN_IDENTITY:-PokeTokenBar Local}"
# 안정적 Keychain ACL 을 위해서는 인증서 존재가 아니라 유효한 codesigning identity 가 필요하다.
if security find-identity -v -p codesigning | grep -F "\"$SIGN_IDENTITY\"" >/dev/null; then
    # 안정적 자체 서명 신원 → 재빌드해도 Keychain "항상 허용" 유지
    codesign --force -s "$SIGN_IDENTITY" "$APP"
else
    # 인증서 없음 → ad-hoc (빌드마다 cdhash 변경 = Keychain 재프롬프트 가능)
    if [[ "${PTB_REQUIRE_STABLE_SIGN:-0}" == "1" ]]; then
        # 릴리스 경로(release.sh 가 세팅). ad-hoc 릴리스는 사용자 Keychain 승인을 깨므로 절대 금지.
        echo "   ✗ PTB_REQUIRE_STABLE_SIGN=1 인데 '$SIGN_IDENTITY' 유효 identity 없음 → ad-hoc 금지, 중단." >&2
        echo "     ./scripts/create-signing-cert.sh 실행 후 다시 시도하세요." >&2
        exit 1
    fi
    echo "   ('$SIGN_IDENTITY' 유효 codesigning identity 없음 → ad-hoc 서명 — 로컬 개발용)"
    echo "   반복 Keychain 허용 프롬프트를 줄이려면 ./scripts/create-signing-cert.sh 실행 후 다시 빌드하세요."
    codesign --force -s - "$APP"
fi

# File Provider may attach FinderInfo again under Documents. Perform the strict
# check and create the ZIP from the clean signed staging bundle.
codesign --verify --deep --strict "$APP"
echo "==> $OUTPUT_APP"
mkdir -p "$BUILD_DIR"
rm -rf "$OUTPUT_APP"
COPYFILE_DISABLE=1 cp -R "$APP" "$OUTPUT_APP"
codesign --verify --deep "$OUTPUT_APP"
if [[ "$INSTALL" == "0" ]]; then
    ZIP="$BUILD_DIR/$APP_NAME-macOS.zip"
    ditto -c -k --norsrc --keepParent "$APP" "$STAGING_DIR/$APP_NAME.zip"
    ditto -x -k "$STAGING_DIR/$APP_NAME.zip" "$STAGING_DIR/check"
    codesign --verify --deep --strict "$STAGING_DIR/check/$APP_NAME.app"
    mv -f "$STAGING_DIR/$APP_NAME.zip" "$ZIP"
    echo "Bundle ready: $OUTPUT_APP and $ZIP"
    exit 0
fi
pkill -x "$APP_NAME" 2>/dev/null || true
rm -rf "/Applications/$APP_NAME.app"
COPYFILE_DISABLE=1 cp -R "$APP" /Applications/

echo "완료: open /Applications/$APP_NAME.app"
