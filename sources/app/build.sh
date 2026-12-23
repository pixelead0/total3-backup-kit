#!/usr/bin/env bash
# Build postest v2: AOSP GSI, self-contained, POSIL over /dev/socket/posrelay.
# No androidx, no com.pos.sdk, no <uses-library>, no bundled native libs - only android.jar public
# APIs (LocalSocket for POSIL, FileOutputStream for the panel node, Camera2).
#   host tests -> aapt2 link -> javac -> d8 -> self-containment checks -> zipalign -> sign -> verify
set -euo pipefail
cd "$(dirname "$0")"

ANDROID_JAR="${ANDROID_JAR:-${TOTAL3_CACHE:-$HOME/.cache/total3}/sdk/platforms/android-30/android.jar}"
KEYSTORE="${TOTAL3_APP_KEYSTORE:-${XDG_CONFIG_HOME:-$HOME/.config}/total3/app-signing.keystore}"   # this machine's key, never in git
for t in aapt2 d8 dexdump zipalign apksigner javac java keytool; do
  command -v "$t" >/dev/null || { echo "missing $t (SDK build-tools on PATH: . setup/env.sh; a JDK)"; exit 1; }
done
OUT=out

echo "[*] android.jar = $ANDROID_JAR"
[ -f "$ANDROID_JAR" ] || { echo "android.jar not found"; exit 1; }
rm -rf "$OUT"; mkdir -p "$OUT/classes"

echo "[0/8] host unit tests (pure-Java POSIL codec, no android.jar)"
./test/run_host_tests.sh > "$OUT/hosttest.log" 2>&1 || { cat "$OUT/hosttest.log"; echo "FATAL: host tests failed"; exit 1; }
tail -n 1 "$OUT/hosttest.log"

echo "[1/8] aapt2 link (manifest -> base.apk)"
rm -rf "$OUT/res.zip"
aapt2 compile --dir res -o "$OUT/res.zip"
aapt2 link --manifest AndroidManifest.xml -I "$ANDROID_JAR" "$OUT/res.zip" \
  --min-sdk-version 24 --target-sdk-version 29 -o "$OUT/base.apk"

echo "[2/8] javac (app only, against android.jar)"
javac -encoding UTF-8 -d "$OUT/classes" -classpath "$ANDROID_JAR" --release 11 \
  $(find src -name '*.java')

echo "[3/8] d8 -> classes.dex"
d8 --min-api 24 --lib "$ANDROID_JAR" --output "$OUT" \
  $(find "$OUT/classes" -name '*.class')

echo "[4/8] self-containment check (no com.pos.sdk / com.kozen in dex)"
dexdump "$OUT/classes.dex" > "$OUT/dexdump.txt" 2>/dev/null
if grep -qE "Lcom/pos/sdk/|Lcom/kozen/|com\.pos\.sdk|com\.kozen" "$OUT/dexdump.txt"; then
  echo "    FATAL: dex references OEM libraries"; exit 1
fi
grep "Class descriptor" "$OUT/dexdump.txt" | sed -E "s/.*'L(.*);'/\1/" | sort > "$OUT/dex_classes.txt"
# allowed outside our package: only D8's synthetic, code-free lambda annotation (also in the aosp_port dex)
if grep -vE '^(com/clip/postest/|com/android/tools/r8/annotations/LambdaMethod$)' "$OUT/dex_classes.txt"; then
  echo "    FATAL: dex defines unexpected classes outside com.clip.postest (listed above)"; exit 1
fi
echo "    ok - $(grep -c '^com/clip/postest/' "$OUT/dex_classes.txt") app classes under com/clip/postest (+ D8 synthetic LambdaMethod annotation), no com.pos.sdk / com.kozen"

echo "[5/8] inject dex + zipalign"
cp "$OUT/base.apk" "$OUT/unsigned.apk"
python3 - "$OUT/unsigned.apk" "$OUT/classes.dex" <<'PY'
import sys, zipfile
apk, dex = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(apk, 'a', zipfile.ZIP_DEFLATED) as z:
    z.write(dex, 'classes.dex')
print("    added classes.dex")
PY
zipalign -f -p 4 "$OUT/unsigned.apk" "$OUT/aligned.apk"

echo "[6/8] sign ($KEYSTORE: created on first use; keep it to install later builds as updates)"
if [ ! -f "$KEYSTORE" ]; then
  mkdir -p "$(dirname "$KEYSTORE")"; chmod 700 "$(dirname "$KEYSTORE")"
  keytool -genkeypair -keystore "$KEYSTORE" -storepass android -keypass android \
    -alias debug -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=POSTestAOSP" >/dev/null 2>&1
  chmod 600 "$KEYSTORE"
fi
apksigner sign --ks "$KEYSTORE" --ks-pass pass:android --ks-key-alias debug \
  --min-sdk-version 24 --out "$OUT/app.apk" "$OUT/aligned.apk"

echo "[7/8] verify signature"
apksigner verify --verbose --min-sdk-version 24 "$OUT/app.apk" | tee "$OUT/apksigner_verify.txt" | grep -E "^Verifies|Verified using" || true
grep -q '^Verifies$' "$OUT/apksigner_verify.txt" || { echo "FATAL: apksigner verify failed"; exit 1; }

echo "[8/8] package contents (no native libs)"
python3 - "$OUT/app.apk" <<'PY'
import sys, zipfile
names = zipfile.ZipFile(sys.argv[1]).namelist()
bad = [n for n in names if n.startswith('lib/') or n.endswith('.so')]
print("    entries:", ", ".join(names))
if bad:
    print("    FATAL: native libs in APK:", bad); sys.exit(1)
print("    ok - no lib/ or .so entries")
PY

echo "[OK] built $OUT/app.apk"
ls -la "$OUT/app.apk"
sha256sum "$OUT/app.apk"
