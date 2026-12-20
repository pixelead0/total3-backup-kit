# setup/env.sh: where setup put everything the flasher needs. Sourced by ./provision and the build
# scripts; source it yourself to run a factory step by hand:  . setup/env.sh
# Every value can be overridden from the environment. It must always end with status 0: the scripts that
# source it run under 'set -e', and a failing last test here would end them silently.
if [ -z "${TOTAL3_CACHE:-}" ]; then              # ./kit setup --cache DIR remembers DIR in .cache-path
  _t3r=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
  if [ -f "$_t3r/.cache-path" ]; then TOTAL3_CACHE=$(cat "$_t3r/.cache-path"); fi
  unset _t3r
fi
TOTAL3_CACHE=${TOTAL3_CACHE:-$HOME/.cache/total3}
export TOTAL3_CACHE
export NDK=${NDK:-$TOTAL3_CACHE/android-ndk-r27c}
export ANDROID_JAR=${ANDROID_JAR:-$TOTAL3_CACHE/sdk/platforms/android-30/android.jar}
export TOTAL3_BUILD_TOOLS=${TOTAL3_BUILD_TOOLS:-$TOTAL3_CACHE/sdk/build-tools/37.0.0}
export SELINUX_TOOLS=${SELINUX_TOOLS:-$TOTAL3_CACHE/selinux/bin}
export SEINFO=${SEINFO:-$TOTAL3_CACHE/setools-venv/bin/seinfo}
export TOTAL3_GSI_IMG=${TOTAL3_GSI_IMG:-$TOTAL3_CACHE/gsi/system.img}
export TOTAL3_APP_KEYSTORE=${TOTAL3_APP_KEYSTORE:-${XDG_CONFIG_HOME:-$HOME/.config}/total3/app-signing.keystore}
case ":$PATH:" in
  *":$TOTAL3_BUILD_TOOLS:"*) ;;
  *) if [ -d "$TOTAL3_BUILD_TOOLS" ]; then export PATH="$TOTAL3_BUILD_TOOLS:$PATH"; fi ;;
esac
true
