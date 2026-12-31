#!/bin/bash
# Build a signed APK. Keep housedj.jks and keystore.properties: updates must use the same key.
set -e
cd "$(dirname "$0")"
B=$HOME/.local/share/android-build
export JAVA_HOME=$B/jdk ANDROID_HOME=$B/sdk PATH=$B/jdk/bin:$B/gradle-8.9/bin:$PATH
cp ../static/icon.svg app/src/main/assets/icon.svg
gradle assembleRelease
cp app/build/outputs/apk/release/app-release.apk HouseDJ.apk
code=$(sed -n "s/.*versionCode \([0-9]*\).*/\1/p" app/build.gradle | head -1)
name=$(sed -n "s/.*versionName '\([^']*\)'.*/\1/p" app/build.gradle | head -1)
python3 - "$code" "$name" <<'PY'
import json, sys
notes = open("notes.txt").read().strip()
json.dump({"versionCode": int(sys.argv[1]), "versionName": sys.argv[2], "file": "HouseDJ.apk", "notes": notes}, open("HouseDJ.json", "w"))
PY
