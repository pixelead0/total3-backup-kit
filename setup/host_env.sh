# host_env.sh: sourced by kit, bin/mtkp, setup/setup.sh and tests/run_tests.sh. Does nothing on Linux.
# macOS: Homebrew's libusb is not on the default dyld search path (Apple silicon: /opt/homebrew/lib),
# so pyusb would not find it, and e2fsprogs (debugfs) is keg-only (not linked into PATH).
# DYLD_* variables are dropped whenever a system binary (/usr/bin/env, /bin/bash) is executed, so every
# entry script sources this file itself instead of relying on the caller's environment.
if [ "$(uname -s)" = Darwin ]; then
  KIT_BREW_PREFIX="${HOMEBREW_PREFIX:-}"
  if [ -z "$KIT_BREW_PREFIX" ]; then
    for _p in /opt/homebrew /usr/local; do
      [ -x "$_p/bin/brew" ] && { KIT_BREW_PREFIX=$_p; break; }
    done
  fi
  if [ -n "$KIT_BREW_PREFIX" ]; then
    export DYLD_FALLBACK_LIBRARY_PATH="$KIT_BREW_PREFIX/lib${DYLD_FALLBACK_LIBRARY_PATH:+:$DYLD_FALLBACK_LIBRARY_PATH}"
    for _p in "$KIT_BREW_PREFIX/opt/e2fsprogs/sbin" "$KIT_BREW_PREFIX/bin"; do
      case ":$PATH:" in *":$_p:"*) ;; *) [ -d "$_p" ] && PATH="$PATH:$_p";; esac
    done
    export PATH
  fi
  unset _p
fi
