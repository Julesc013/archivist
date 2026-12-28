#!/bin/sh
# Compare a sequence of separate CLI processes with the Python rehearsal.
# All paths belong to a fresh private test tree. No device operations.
set -eu
PY=${PYTHON:-python3}
kit=$(CDPATH='' cd "${1:?Supply the extracted Archivist directory}" && pwd -P)
case "$kit" in /*) ;; *) exit 2;; esac
test -r "$kit/archivist.py"
export LANG=C.UTF-8
root=$(mktemp -d /tmp/archivist-separate-XXXXXXXXXX)
test -d "$root"
trap 'rm -rf "$root"' EXIT
export ARCHIVIST_CONFIG_HOME="$root/settings"
cd "$root"
run_step() {
    printf 'COMMAND %s\n' "$*" >&2
    "$PY" -ISB "$kit/archivist.py" --workspace "$root/workspace" --quiet --json --yes "$@" >last.json
    test -s last.json
}
field() {
    "$PY" -ISB -c 'import json,sys;print(json.load(open("last.json"))[sys.argv[1]])' "$1"
}
mkdir -p source/Photos source/Projects/empty scratch
printf 'Unicode filename, ordinary bytes.\n' >source/Photos/café.txt
printf 'Installed archive recovery fixture.\n' >source/Projects/readme.txt
"$PY" -ISB -c 'open("source/binary.bin","wb").write(bytes(range(256))*8)'
(cd source && sha256sum Photos/café.txt Projects/readme.txt binary.bin) >expected
run_step scan "$root/source" --backend filesystem --hash-files
scan=$(field snapshot_id)
mv source away
run_step plan "$scan" --minimum 0 --target 1048576 --maximum 2097152 --codec none
plan=$(field id)
mv away source
run_step build "$plan" --output "$root/bundle"
test "$(field state)" = COMPLETE
run_step verify "$root/bundle"
test "$(field state)" = CONTENTS_VERIFIED
mv source away
run_step dest "$root/first" --label first
id=$(field id)
run_step copy "$root/bundle" --destination "$id"
test "$(field state)" = COPY_READBACK
rid=$(field replica_id)
first=$(field path)
mv bundle offline-stage
run_step dest "$root/final" --label last
id=$(field id)
run_step copy "$first" --destination "$id" --source-replica "$rid"
test "$(field state)" = COPY_READBACK
last=$(field path)
mv first offline-first
mv workspace offline-control
echo "READBACKS=2"
"$PY" -ISB "$last/RESTORE.py" "$last" --to "$root/recovered" --scratch "$root/scratch" --yes >last.json 2>reader.log || {
    cat reader.log >&2
    exit 1
}
test "$(field state)" = RESTORED_VERIFIED
test -z "$(ls -A scratch)"
set -- recovered/*
test "$#" = 1
test -d "$1/Projects/empty"
test -z "$(ls -A "$1/Projects/empty")"
(cd "$1" && sha256sum -c "$root/expected")
test "$(find recovered -type f | wc -l)" -eq 3
echo MANUAL_RESTORE_MATCH
