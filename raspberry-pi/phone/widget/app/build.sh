#!/usr/bin/env bash
# Build the steps widget APK in Docker, without Gradle: aapt2, javac, d8, zipalign, apksigner. Needs only Docker.
# Usage: bash build.sh            -> build/steps-widget.apk
#        bash build.sh install    -> also adb install -r (phone on USB with USB debugging on)
# Kept outside the repo: the Android SDK (~/.cache/steps-widget-sdk, about 200 MB, downloaded once) and the signing
# key (~/.android/steps-widget/). Keep the key: Android only installs an update signed with the same key.
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
SDK=${STEPS_WIDGET_SDK:-$HOME/.cache/steps-widget-sdk}
KEYS=${STEPS_WIDGET_KEYS:-$HOME/.android/steps-widget}
mkdir -p "$SDK" "$KEYS" "$HERE/build"
chmod 700 "$KEYS"
IMG=steps-widget-build:1
docker image inspect "$IMG" > /dev/null 2>&1 || docker build -q -t "$IMG" - <<'EOF'
FROM eclipse-temurin:17-jdk
RUN apt-get update -q && apt-get install -yq --no-install-recommends zip unzip curl && rm -rf /var/lib/apt/lists/*
EOF

docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -e VCODE="$(date +%y%m%d%H)" \
  -v "$HERE:/src:ro" -v "$HERE/build:/out" -v "$SDK:/sdk" -v "$KEYS:/keys" "$IMG" bash -euo pipefail -c '
BT=/sdk/build-tools/34.0.0; JAR=/sdk/platforms/android-34/android.jar
if [ ! -x $BT/aapt2 ] || [ ! -f $JAR ]; then
  echo "== Android SDK: first download"
  curl -fsSL -o /tmp/ct.zip https://dl.google.com/android/repository/commandlinetools-linux-11076708_latest.zip
  mkdir -p /sdk/cmdline-tools && unzip -qo /tmp/ct.zip -d /sdk/cmdline-tools && rm -rf /sdk/cmdline-tools/latest && mv /sdk/cmdline-tools/cmdline-tools /sdk/cmdline-tools/latest
  (yes || true) | /sdk/cmdline-tools/latest/bin/sdkmanager --sdk_root=/sdk --licenses > /dev/null
  /sdk/cmdline-tools/latest/bin/sdkmanager --sdk_root=/sdk "build-tools;34.0.0" "platforms;android-34" > /dev/null
fi
W=/tmp/w; rm -rf $W; mkdir -p $W/gen $W/classes $W/dex
$BT/aapt2 compile --dir /src/res -o $W/res.zip
$BT/aapt2 link -I $JAR --manifest /src/AndroidManifest.xml --java $W/gen -o $W/base.apk $W/res.zip \
  --min-sdk-version 31 --target-sdk-version 34 --version-code "$VCODE" --version-name "1.0.$VCODE"
javac -Xlint:-options -source 8 -target 8 -encoding UTF-8 -bootclasspath $JAR -d $W/classes \
  $(find /src/src $W/gen -name "*.java")
$BT/d8 --release --min-api 31 --lib $JAR --output $W/dex $(find $W/classes -name "*.class")
cp $W/base.apk $W/u.apk && (cd $W/dex && zip -q $W/u.apk classes.dex)
$BT/zipalign -f 4 $W/u.apk $W/a.apk
if [ ! -f /keys/key.jks ]; then
  echo "== new signing key in ~/.android/steps-widget (keep it: updates need the same key)"
  head -c 24 /dev/urandom | base64 | tr -d "/+=" > /keys/pass && chmod 600 /keys/pass
  keytool -genkeypair -keystore /keys/key.jks -alias w -keyalg RSA -keysize 2048 -validity 20000 \
    -storepass:file /keys/pass -keypass:file /keys/pass -dname "CN=steps widget" > /dev/null 2>&1
fi
$BT/apksigner sign --ks /keys/key.jks --ks-pass file:/keys/pass --ks-key-alias w --out /out/steps-widget.apk $W/a.apk
$BT/apksigner verify /out/steps-widget.apk && echo "== built steps-widget.apk, version $VCODE"
'
ls -l "$HERE/build/steps-widget.apk"
if [ "${1:-}" = install ]; then adb install -r "$HERE/build/steps-widget.apk"; fi
