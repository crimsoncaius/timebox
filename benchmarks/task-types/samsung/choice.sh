#!/bin/bash
# Run from a scratch folder with questions.json and model_int8.onnx.
set -euo pipefail
: "${SERIAL:?}" "${AAR:?}"
src="$(cd "$(dirname "$0")" && pwd)"
sdk="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
lib="$sdk/platforms/android-34/android.jar"
export JAVA_HOME="$(dirname "$(dirname "$(which javac)")")"
unzip -oq "$AAR" classes.jar 'jni/arm64-v8a/*'
javac --release 11 -cp "classes.jar:$lib" -d . "$src/ChoiceBench.java"
"$sdk/build-tools/34.0.0/d8" --min-api 31 --lib "$lib" --output choice.jar ChoiceBench.class classes.jar
phone() { adb -s "$SERIAL" "$@"; }
d=$(phone shell 'mktemp -d /data/local/tmp/timebox-choice.XXXXXXXX')
[[ "$d" =~ ^/data/local/tmp/timebox-choice\.[a-zA-Z0-9]+$ ]]
trap 'phone shell "rm -rf $d && test ! -e $d"' EXIT
phone push choice.jar jni/arm64-v8a/*.so questions.json model_int8.onnx "$d/"
phone shell "cd $d && chmod 444 choice.jar && LD_LIBRARY_PATH=$d CLASSPATH=$d/choice.jar app_process /system/bin ChoiceBench" > choice.log
test "$(wc -l < choice.log)" -eq 300
