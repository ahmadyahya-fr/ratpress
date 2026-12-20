#!/usr/bin/env bash
# Incremental pure-Rattle build of bin/ratpress via Anthropic's stage0.sh.
# Keeps core, global, alloc, bump, and os cached in $WORK
# so rebuilds of src/main.rt only recompile the ratpress crate.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RATTLE="${RATTLE:-/workspace/rattle-lang/rattle}"
ANTT="${ANTT:-/workspace/rattle-lang/antt/target/release/antt}"
WORK="${WORK:-/workspace/rattle-lang/stage0-work}"
ANTT_CACHE_DIR="${ANTT_CACHE_DIR:-/workspace/rattle-lang/antt-cache}"

mkdir -p "$ROOT/bin" "$WORK"

cat > "$ROOT/bin/crates" <<END
core $RATTLE/library/core/src/lib.rt
global $RATTLE/library/global/src/lib.rt
alloc $RATTLE/library/alloc/src/lib.rt global
bump $RATTLE/library/bump/src/lib.rt
os $ROOT/sys/src/lib.rt
hybrid $ROOT/sys/src/hybrid.rt bump
ratpress $ROOT/src/main.rt alloc bump os hybrid
END

forget() {
  [ -d "$WORK" ] || return 0
  (cd "$WORK"
   start=$( { head -c 200 "Crate_$1" 2>/dev/null || :; } | sed -En '1s/^[^=]*= \[\]; count = ([0-9]+).*/\1/p')
   for f in Mir*; do
     n=${f#Mir}; n=${n%.log}
     [[ $n =~ ^[0-9]+$ ]] && [ -n "$start" ] && ((n >= start)) && rm -f "$f" "src/$f.antt" "src/Step$f.antt"
   done
   # Imported_<crate> is the intermediate stage0.sh writes for crates of 400 kB or more; if it
   # is left behind, every later build silently links the previous build's code.
   rm -rf Syntax*_"$1"* src/*Syntax*_"$1".antt pieces/"$1".* Part*_"$1"* src/*Part*_"$1".antt \
     Imported_"$1"* src/*Imported_"$1".antt \
     Crate_"$1"* src/*Crate_"$1".antt src/Seen_"$1".antt src/Every.antt Ends* src/StepEnds.antt \
     BuiltIn* Definers* Main* src/{,Step}{BuiltIn,Definers,Main,Whole}.antt statics skipped Uncompiled uncompiled \
     Linked* Image* Program* code* stubs 2>/dev/null || true)
}

if [ "${FORGET_OS:-0}" = "1" ]; then
  forget os
  forget hybrid
fi
forget smoke
forget folio
forget ratpress

export ANTT ANTT_CACHE_DIR WORK
export JOBS="${JOBS:-4}"
export JOB_MEMORY="${JOB_MEMORY:-3}"

"$RATTLE/reference/stage0/stage0.sh" --unproved "$ROOT/bin/crates" "$ROOT/bin/ratpress"
ls -lh "$ROOT/bin/ratpress"
