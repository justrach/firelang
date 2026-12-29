#!/bin/sh
# Build a relocatable Apple Silicon kit from the installed, trusted compiler.
# Copy an explicit file list, never .fire-build state, sessions or profiles.
set -eu
[ "$#" = 1 ] && [ -n "$1" ] || { echo 'usage: ./firec code package NEW_DIRECTORY' >&2; exit 2; }
# Keep an explicit allowlist so local experiments cannot enter a release.
compiler_sources='arm array atomics bytebuf bytesum canonical climb console core errors
fold frame generate give grid gridarm grideval gridmetal heap heap_proof
heapcode leaf loop mapcode matrix nat neon neon_bytes object ownership
parallel parse proof proofcache proofint rootarm scalar services simdmix slice
stmt threshold tool_eval types wave while workers x64 xbytes xbytesum
xfunction xgenerate xgrid xinterval xloop xobject xscalar'
if [ "$1" = --check-sources ]; then
    cd "$(dirname "$0")/.."
    export LC_ALL=C
    listed=$(for name in $compiler_sources; do printf 'bootstrap/%s.fire\n' "$name"; done | sort)
    actual=$(printf '%s\n' bootstrap/*.fire | sort)
    if [ "$listed" != "$actual" ]; then
        echo 'Fire Code bootstrap list is out of date. Check compiler_sources in tools/package_code.sh.' >&2
        exit 1
    fi
    exit 0
fi
case $1 in /*) out=$1 ;; *) out=$PWD/$1 ;; esac
[ ! -e "$out" ] && [ ! -L "$out" ] || { echo 'Choose a new directory.' >&2; exit 2; }
cd "$(dirname "$0")/.."
mkdir -p "$(dirname "$out")"
work=$(mktemp -d "$(dirname "$out")/.fire-kit.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
trap 'exit 1' HUP INT TERM
mkdir "$work/bin" "$work/.fire-build" "$work/lib" "$work/harness" "$work/harness/lab" \
      "$work/bootstrap" "$work/examples" "$work/examples/tools" "$work/examples/tools/core" "$work/examples/tools/pure" "$work/examples/tools/nav" "$work/bench" "$work/runtime"
cp .fire-build/code .fire-build/fire-deadline "$work/bin/"
pure_tools='fgrep ffd fdu fjq fawk fsed'
for name in $pure_tools fnav; do cp ".fire-build/tools/$name" "$work/bin/"; done
cp .fire-build/firec "$work/.fire-build/"
export GOOS=darwin GOARCH=arm64
CGO_ENABLED=0 GOWORK=off go build -trimpath -ldflags='-s -w' -o "$work/.fire-build/firepkg" bootstrap/packages.go
CGO_ENABLED=0 GOWORK=off go build -trimpath -ldflags='-s -w' -o "$work/bin/fire-acp" harness/acp/*.go
build_launcher() {
    /usr/bin/xcrun --sdk macosx clang -arch arm64 -std=c11 -Os -Wall -Wextra -Werror \
        -DFIRE_CODE="$2" tools/launchers/macos.c -o "$work/$1"
}
build_launcher firelang 0
build_launcher firecode 1
goroot=$(go env GOROOT)
if [ ! -f "$goroot/LICENSE" ]; then goroot=$goroot/..; fi
cp "$goroot/LICENSE" "$work/lib/go-LICENSE"
cp firec VERSION LICENSE README.md SECURITY.md "$work/"
mkdir "$work/docs" "$work/docs/assets"
cp docs/assets/fire.png docs/assets/ring.svg docs/assets/shell.svg "$work/docs/assets/"
cp docs/fire-code.md docs/language.md docs/native.md docs/tools.md "$work/docs/"
mkdir "$work/examples/codemode"
cp examples/codemode/errors.firecode "$work/examples/codemode/"
# Optional portable driver and preview lab; not on the native agent path.
mkdir "$work/proofs"
for name in Replay Extract Frame JumpThread BranchCse X64Probe CodegenSafety LoopLowering SimdBytes LoopReg LoopInline LoopBranchBuf LoopCoalesce SliceBufLoop; do
    cp "proofs/$name.lean" "$work/proofs/"
done
cp "$(command -v z3)" "$work/lib/z3"
cp fire syntax.py check.py proof.py verify.py lint.py backend.py native.py leaf.py arm64.py macho.py darwin.py \
   zig_port.py zig_bindings.py wasm.py wasm_bindings.py "$work/"
mkdir -p "$work/std/new"
cp std/std.fire std/builtins.txt std/help.txt std/help.awk std/list.awk std/guide.md "$work/std/"
cp std/new/main.fire std/new/test.fire std/new/AGENTS.md "$work/std/new/"
cp harness/launch.sh "$work/harness/"
for name in agent answer anthropic base codegraff codemode codetext context demo events execution files http interactions local main models preview process provider routes stream swarm swarmpatch swarmplan swarmtool swarmview terminal tool toolbox websocket wire workspace wsadvisers; do
    cp "harness/$name.fire" "$work/harness/"
done
for name in archive.py fixtures.py lab.py policy.py worker.js worker.sb; do cp "harness/lab/$name" "$work/harness/lab/"; done
for name in $compiler_sources; do
    cp "bootstrap/$name.fire" "$work/bootstrap/"
done
mkdir "$work/runtime/tools"
for name in bytes column common count du_bulk_darwin du_bulk_linux find jcount jsum library lines names select size sum sys_darwin sys_linux; do cp "runtime/tools/$name.fire" "$work/runtime/tools/"; done
cp runtime/tools/linux_sys.c "$work/runtime/tools/"
cp bootstrap/tools-runtime.sh bootstrap/link.sh bootstrap/linux_rt.py bootstrap/sys-codec-runtime.sh bootstrap/build-cache.sh bootstrap/proofcache.c bootstrap/run.c bootstrap/console.tbd bootstrap/project.sh bootstrap/tune.py "$work/bootstrap/"
cp runtime/heap.c runtime/heap.h runtime/os.c runtime/os.h runtime/os_win.c runtime/float.c runtime/float.h runtime/disk.c runtime/distances.c runtime/grid.h runtime/cache.c runtime/deadline.c runtime/http.c runtime/chatgpt.c runtime/websocket.m runtime/metal.h runtime/metal.m runtime/parallel.m runtime/plan.h runtime/tune.m runtime/sys_services.h runtime/sys_store.c runtime/sys_io.c runtime/sys_math.c runtime/sys_codec.fire runtime/sys_codec_abi.c runtime/sys_image.m runtime/sys_metal_internal.h runtime/sys_metal_core.m runtime/sys_metal_queue.m runtime/sys_metal_buf.m runtime/sys_metal_src.m runtime/sys_metal_tex.m runtime/sys_metal_rt.m runtime/sys_metal_rt_dyn.m runtime/sys_metal_graph.m runtime/sys_metal_ane_mil.h runtime/sys_metal_ane_mil.c runtime/sys_metal_ane.m "$work/runtime/"
cp bench/eval_providers.py bench/eval_responses.py bench/eval_interactions.py bench/eval_anthropic.py bench/eval_codemode.py bench/eval_swarm.py bench/eval_auto_swarm.py bench/eval_swarm_edit.py "$work/bench/"
cp bench/climb_codemode.py bench/climb_swarm.py bench/climb_swarm_edit.py bench/code_walkthrough.py "$work/bench/"
cp bench/diagonal.fire bench/levenshtein.fire bench/metal.fire bench/pairs.fire bench/levenshtein.m "$work/bench/"
cp examples/broken.fire examples/queens.fire examples/ring.fire "$work/examples/"
cp examples/tools/sample.csv examples/tools/sample.json examples/tools/README.md examples/tools/LICENSE-UNICODE "$work/examples/tools/"
for name in bytes grep awk jq tree; do cp "examples/tools/core/$name.fire" "$work/examples/tools/core/"; done
cp examples/tools/core/tools_os.c "$work/examples/tools/core/"
for name in $pure_tools; do cp "examples/tools/pure/$name.fire" "$work/examples/tools/pure/"; done
for name in fnav fault tree library use million; do cp "examples/tools/$name.fire" "$work/examples/tools/"; done
for name in index query rank proof climb; do cp "examples/tools/nav/$name.fire" "$work/examples/tools/nav/"; done
cp "$(pkg-config --variable=libdir libcjson)/../LICENSE" "$work/lib/cjson-LICENSE"
# Only the compiler needs the solver. Relocate the linked dylib and re-sign
# the copies, never the developer's installed compiler or package manager files.
solver=$(/usr/bin/otool -L .fire-build/firec | sed -n 's/^[[:space:]]*\(\/.*\/libz3[^ ]*\.dylib\) .*/\1/p')
[ -f "$solver" ] || { echo 'Expected a local Z3 dylib.' >&2; exit 1; }
cp -L "$solver" "$work/lib/libz3.dylib"
cp "$(dirname "$solver")/../LICENSE.txt" "$work/lib/z3-LICENSE"
cd "$work"
chmod u+w .fire-build/firec lib/libz3.dylib
/usr/bin/install_name_tool -id @loader_path/libz3.dylib lib/libz3.dylib
/usr/bin/install_name_tool -change "$solver" @loader_path/../lib/libz3.dylib .fire-build/firec
/usr/bin/codesign -f -s - lib/libz3.dylib
/usr/bin/codesign -f -s - .fire-build/firec
/usr/bin/codesign --verify --strict firelang firecode .fire-build/firec .fire-build/firepkg lib/libz3.dylib bin/*
cat > fire-code <<'EOF'
#!/bin/sh
exec "$(dirname "$0")/firec" code "$@"
EOF
chmod 755 fire-code
# All paths in this fixed allowlist are whitespace-free and relative.
files=$(/usr/bin/find . -type f -print | LC_ALL=C sort)
printf '%s\n' "$files" | /usr/bin/xargs /usr/bin/shasum -a 256 > SHA256SUMS
/usr/bin/shasum -a 256 -c SHA256SUMS > /dev/null
cd /
[ ! -e "$out" ] && [ ! -L "$out" ] || exit 2
mv "$work" "$out"
trap - EXIT INT TERM HUP
echo "Packaged Fire Code in $out"
