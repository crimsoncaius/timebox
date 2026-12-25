#!/bin/bash
# Run from a private directory containing inputs.json, tokenizer.json and model_quantized.onnx.
set -euo pipefail
: "${SERIAL:?}" "${AAR:?}" "${PATH_COUNT:?}"
src="$(cd "$(dirname "$0")" && pwd)"
sdk="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
lib="$sdk/platforms/android-34/android.jar"
export JAVA_HOME="$(dirname "$(dirname "$(which javac)")")"
unzip -oq "$AAR" classes.jar 'jni/arm64-v8a/*'
javac --release 11 -cp "classes.jar:$lib" -d . "$src/BgeBench.java"
"$sdk/build-tools/34.0.0/d8" --min-api 31 --lib "$lib" --output bench.jar BgeBench.class classes.jar
phone() { adb -s "$SERIAL" "$@"; }
d=$(phone shell 'mktemp -d /data/local/tmp/timebox-bge.XXXXXXXX')
[[ "$d" =~ ^/data/local/tmp/timebox-bge\.[a-zA-Z0-9]+$ ]]
trap 'phone shell "rm -rf $d && test ! -e $d"' EXIT
phone push bench.jar jni/arm64-v8a/*.so inputs.json tokenizer.json model_quantized.onnx "$d/"
phone shell "cd $d && chmod 444 bench.jar"
for i in 1 2 3; do
    phone shell "cd $d && LD_LIBRARY_PATH=$d CLASSPATH=$d/bench.jar app_process /system/bin BgeBench $PATH_COUNT" > "phone-$i.log"
    grep -v '^row ' "phone-$i.log"
    test "$(grep -c '^row ' "phone-$i.log")" = 300
done
