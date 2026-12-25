#!/bin/bash
# From the private model directory. Use "verify" for Android parity tests or "apk" for the local lab.
set -euo pipefail
: "${AAR:?}"
src="$(cd "$(dirname "$0")" && pwd)"
sdk="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
lib="$sdk/platforms/android-34/android.jar"
tools="$sdk/build-tools/34.0.0"
export JAVA_HOME="$(dirname "$(dirname "$(which javac)")")"
mkdir -p build
cd build
unzip -oq "$AAR" classes.jar 'jni/arm64-v8a/*'
case "$1" in
    verify) main=Verify ;;
    apk) main=LabActivity ;;
    *) exit 2 ;;
esac
mkdir -p "$main"
javac --release 11 -cp "classes.jar:$lib" -d "$main" "$src/ActivityClassifier.java" "$src/$main.java"
"$tools/d8" --min-api 31 --lib "$lib" --output "$main" "$main"/org/timeboxlab/classifier/*.class classes.jar
if [[ "$main" = Verify ]]; then
    : "${SERIAL:?}"
    phone() { adb -s "$SERIAL" "$@"; }
    d=$(phone shell 'mktemp -d /data/local/tmp/timebox-local.XXXXXXXX')
    [[ "$d" =~ ^/data/local/tmp/timebox-local\.[a-zA-Z0-9]+$ ]]
    trap 'phone shell "rm -rf $d && test ! -e $d"' EXIT
    (cd Verify && zip -q ../verify.jar classes.dex)
    phone push verify.jar jni/arm64-v8a/*.so ../{classifier.bin,tokenizer.json,model_quantized.onnx,queries.json} "$d/"
    phone shell "cd $d && chmod 444 verify.jar && LD_LIBRARY_PATH=$d CLASSPATH=$d/verify.jar app_process /system/bin org.timeboxlab.classifier.Verify" > ../device.log
    tail -1 ../device.log
    exit
fi
"$tools/aapt2" link -o unsigned.apk -I "$lib" --manifest "$src/AndroidManifest.xml"
cp LabActivity/classes.dex .
mkdir -p lib/arm64-v8a
cp jni/arm64-v8a/*.so lib/arm64-v8a/
zip -q unsigned.apk classes.dex lib/arm64-v8a/*.so
"$tools/zipalign" -f 4 unsigned.apk aligned.apk
"$tools/apksigner" sign --ks "$HOME/.android/debug.keystore" --ks-key-alias androiddebugkey \
    --ks-pass pass:android --key-pass pass:android --out ../TaskTypeLab.apk aligned.apk
"$tools/apksigner" verify ../TaskTypeLab.apk
"$tools/aapt" dump badging ../TaskTypeLab.apk | grep -E 'package:|launchable-activity|uses-permission'
