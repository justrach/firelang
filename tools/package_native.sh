#!/bin/sh
# On a bootstrapped Mac: /bin/sh tools/package_native.sh [NEW_DIRECTORY]
# Uses the local SDK, Zig and six local Z3 inputs; never downloads anything.
set -eu
export LC_ALL=C TZ=UTC COPYFILE_DISABLE=1
umask 022
die() { echo "package_native: $*" >&2; exit 1; }
[ "$#" -le 1 ] || die 'usage: tools/package_native.sh [NEW_DIRECTORY]'
case ${1-} in /*) out=$1 ;; '') out= ;; *) out=$PWD/$1 ;; esac
cd "$(dirname "$0")/.."
out=${out:-$PWD/dist/native}
[ ! -e "$out" ] && [ ! -L "$out" ] || die "choose a new directory: $out"
[ "$(uname -s)" = Darwin ] || die 'packaging requires a Mac with Xcode Command Line Tools'
[ -x .fire-build/firec ] || die 'bootstrap .fire-build/firec first'
version=$(cat VERSION)
case $version in ''|*[!0-9.]*) die 'expected a numeric release in VERSION' ;; esac
sdk=$(xcrun --sdk macosx --show-sdk-path)
sdk_version=$(xcrun --sdk macosx --show-sdk-version)
z3dir=$(pkg-config --variable=libdir z3)
# Release builds supply verified Z3 archives, including the CLI for lint.
solvers=${FIRE_Z3_DIR:-}
mkdir -p "$(dirname "$out")"
work=$(mktemp -d "$(dirname "$out")/.fire-package.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
trap 'exit 1' HUP INT TERM
release=$work/native
mkdir "$release"

# Only listed drivers, release metadata, binaries and runtimes are shipped.
# In particular, never recurse through the checkout or copy a build directory.
drivers='firec firec.cmd bootstrap/driver.ps1 bootstrap/windows.ps1 bootstrap/link.sh bootstrap/linux_rt.py bootstrap/sys-codec-runtime.sh bootstrap/build-cache.sh bootstrap/proofcache.c bootstrap/run.c bootstrap/console.tbd bootstrap/project.sh bootstrap/project.ps1 bootstrap/help.ps1 std/std.fire std/builtins.txt std/help.txt std/help.awk std/list.awk std/guide.md std/new/main.fire std/new/test.fire std/new/AGENTS.md VERSION LICENSE runtime/heap.c runtime/heap.h runtime/os.c runtime/os.h runtime/os_win.c runtime/float.c runtime/float.h runtime/disk.c runtime/distances.c runtime/grid.h runtime/metal.m runtime/metal.h runtime/plan.h runtime/parallel.m runtime/sys_services.h runtime/sys_store.c runtime/sys_io.c runtime/sys_math.c runtime/sys_codec.fire runtime/sys_codec_abi.c runtime/sys_image.m runtime/sys_metal_internal.h runtime/sys_metal_core.m runtime/sys_metal_queue.m runtime/sys_metal_buf.m runtime/sys_metal_src.m runtime/sys_metal_tex.m runtime/sys_metal_rt.m runtime/sys_metal_rt_dyn.m runtime/sys_metal_graph.m runtime/sys_metal_ane_mil.h runtime/sys_metal_ane_mil.c runtime/sys_metal_ane.m bench/levenshtein.m'
# The arm64 kit links tools from a single static archive. Its trusted
# build inputs are part of the release consistency check, not the kit.
tool_inputs='bootstrap/tools-runtime.sh examples/tools/core/bytes.fire examples/tools/core/grep.fire examples/tools/core/awk.fire examples/tools/core/jq.fire examples/tools/core/tree.fire examples/tools/core/tools_os.c'
# Refuse a mixed release if the compiler, CLI or tools change during packaging.
# shellcheck disable=SC2086
shasum -a 256 .fire-build/firec bootstrap/*.fire bootstrap/try/* bootstrap/packages.go $drivers $tool_inputs runtime/tools/*.fire > "$work/inputs"
cp VERSION tools/install.sh tools/install.ps1 "$release/"
python3 -I tools/package_fire.py "$release/fire.pyz" >/dev/null
chmod 755 "$release/install.sh"
LC_ALL=C sed '/^[[:blank:]]*--/d' bootstrap/*.fire > "$work/compiler.fire"
awk -f bootstrap/try/shake.awk bootstrap/try/*.fire bootstrap/*.fire > "$work/try.fire"
for target in macos-arm64 macos-x64 linux-arm64 linux-x64 windows-arm64 windows-x64; do
    echo "Packaging Fire $version for $target"
    name=fire-$version-$target
    kit=$work/$name
    bin=$kit/.fire-build
    compiler=$bin/firec
    obj=$work/$target.o
    mkdir -p "$kit/bootstrap" "$kit/std/new" "$kit/runtime" "$kit/bench" "$bin"
    for file in $drivers; do cp "$file" "$kit/$file"; done
    cp "$kit/firec" "$kit/fire"
    cp "$release/fire.pyz" "$bin/"
    cp tools/native/THIRD_PARTY_NOTICES.txt "$kit/"
    files="$drivers fire LICENSE-Z3.txt THIRD_PARTY_NOTICES.txt .fire-build/fire.pyz"
    .fire-build/firec "--$target" --system < "$work/compiler.fire" > "$obj"
    case $target in
        macos-arm64)
            arch=arm64; source=$z3dir/libz3.dylib
            tool_imports=$(printf '_fire_tools_%s\n' count sum find bytes select lines column size names jcount jsum)
            ZERO_AR_DATE=1 /bin/sh bootstrap/tools-runtime.sh "$PWD" "$kit/runtime" "$tool_imports"
            xcrun lipo "$kit/runtime/tools.a" -verify_arch arm64 || die 'expected arm64 tool runtime'
            files="$files runtime/tools.a"
            ;;
        macos-x64) arch=x86_64; source=.fire-build/matrix/macos-x64/libz3.dylib ;;
        linux-x64)
            arch=x86_64; source=.fire-build/x64/linux/libz3.so
            tool_imports=$(printf 'fire_tools_%s\n' count sum find bytes select lines column size names jcount jsum)
            FIRE_TOOLS_ZIG_TRIPLE=x86_64-linux-gnu.2.34 ZERO_AR_DATE=1 /bin/sh bootstrap/tools-runtime.sh "$PWD" "$kit/runtime" "$tool_imports" "$target"
            files="$files runtime/tools.a"
            ;;
        linux-arm64)
            arch=aarch64; source=.fire-build/arm-lab/libz3.so
            tool_imports=$(printf 'fire_tools_%s\n' count sum find bytes select lines column size names jcount jsum)
            FIRE_TOOLS_ZIG_TRIPLE=aarch64-linux-gnu.2.34 ZERO_AR_DATE=1 /bin/sh bootstrap/tools-runtime.sh "$PWD" "$kit/runtime" "$tool_imports" "$target"
            files="$files runtime/tools.a"
            ;;
        windows-arm64) arch=aarch64; source=.fire-build/matrix/windows-arm64/libz3.dll ;;
        windows-x64) arch=x86_64; source=.fire-build/x64/windows/libz3.dll ;;
    esac
    if [ -n "$solvers" ]; then
        source=$solvers/$target/${source##*/}
        tool=z3
        case $target in windows-*) tool=z3.exe ;; esac
        cp "$solvers/$target/LICENSE.txt" "$kit/LICENSE-Z3.txt"
        cp "$solvers/$target/$tool" "$bin/$tool"
        files="$files .fire-build/$tool"
    else
        cp "$z3dir/../LICENSE.txt" "$kit/LICENSE-Z3.txt"
    fi
    [ -f "$source" ] || die "missing $source"
    case $target in
        macos-*)
            # Change only the staged copy. Linking against its new ID keeps both
            # Homebrew and build paths out of the compiler's load commands.
            solver=$bin/libz3.dylib
            cp -L "$source" "$solver"
            chmod u+w "$solver"
            minimum=$(otool -l "$solver" | awk '$1 == "minos" {print $2}')
            [ -n "$minimum" ] || die "cannot determine deployment target of $source"
            printf '\nMinimum macOS version: %s.\n' "$minimum" >> "$kit/THIRD_PARTY_NOTICES.txt"
            /usr/bin/strip -x "$solver"
            install_name_tool -id @loader_path/libz3.dylib "$solver"
            codesign -f -s - "$solver"
            /usr/bin/ld -arch "$arch" -platform_version macos "$minimum" "$sdk_version" \
                -syslibroot "$sdk" "$obj" -lSystem -dead_strip_dylibs "$solver" -o "$compiler"
            codesign -f -s - "$compiler"
            codesign --verify --strict "$solver" "$compiler"
            ;;
        linux-*)
            # A real file named by DT_SONAME, not a symlink back to the sysroot.
            soname=$(objdump -p "$source" | awk '$1 == "SONAME" {print $2}')
            case $soname in libz3.so|libz3.so.4|libz3.so.4.13) ;; *) die "unexpected Z3 SONAME: $soname" ;; esac
            solver=$bin/$soname
            if command -v llvm-strip >/dev/null; then llvm-strip -o "$solver" "$source"
            else cp -L "$source" "$solver"; fi
            # shellcheck disable=SC2016
            zig cc -target "$arch-linux-gnu" -s "$obj" "$solver" '-Wl,-rpath,$ORIGIN' -o "$compiler"
            ;;
        windows-*)
            solver=$bin/libz3.dll
            compiler=$bin/firec.exe
            cp "$source" "$solver"
            zig cc -target "$arch-windows-gnu" -s "$obj" "$solver" -o "$compiler"
            cp "$kit/firec.cmd" "$kit/fire.cmd"
            files="$files fire.cmd"
            ;;
    esac
    # firetry explains failed proofs. It needs no solver. The Windows driver does not call it yet.
    finder=$bin/firetry
    case $target in
        macos-*)
            .fire-build/firec "--$target" --system < "$work/try.fire" > "$work/try.o"
            /usr/bin/ld -arch "$arch" -platform_version macos "$minimum" "$sdk_version" \
                -syslibroot "$sdk" "$work/try.o" -lSystem -o "$finder"
            codesign -f -s - "$finder"
            files="$files .fire-build/firetry" ;;
        linux-*)
            .fire-build/firec "--$target" --system < "$work/try.fire" > "$work/try.o"
            zig cc -target "$arch-linux-gnu" -s "$work/try.o" -o "$finder"
            files="$files .fire-build/firetry" ;;
    esac
    os=${target%-*}; cpu=${target#*-}; helper=$bin/firepkg
    case $os in macos) os=darwin ;; windows) helper=$helper.exe ;; esac
    if [ "$cpu" = x64 ]; then cpu=amd64; fi
    GOOS=$os GOARCH=$cpu CGO_ENABLED=0 GOWORK=off go build -trimpath -ldflags='-s -w' -o "$helper" bootstrap/packages.go
    goroot=$(go env GOROOT)
    if [ ! -f "$goroot/LICENSE" ]; then goroot=$goroot/..; fi
    cp "$goroot/LICENSE" "$kit/LICENSE-Go.txt"
    files="$files LICENSE-Go.txt .fire-build/${helper##*/} .fire-build/${compiler##*/} .fire-build/${solver##*/}"
    # One explicit list for both formats; no AppleDouble entries, owner names,
    # arbitrary hidden files, linker side products or adjacent Windows DLLs.
    set --
    for file in $files; do
        chmod 644 "$kit/$file"
        touch -t 200001010000 "$kit/$file"
        set -- "$@" "$name/$file"
    done
    chmod 755 "$kit/fire" "$kit/firec" "$kit/bootstrap/link.sh" "$compiler" "$helper"
    [ ! -f "$finder" ] || chmod 755 "$finder"
    if [ -n "$solvers" ]; then chmod 755 "$bin/$tool"; fi
    case $target in
        windows-*) (cd "$work" && zip -X -q "$release/$name.zip" "$@") ;;
        *) (cd "$work" && /usr/bin/tar --format=ustar --uid 0 --gid 0 --uname root --gname root \
               -cf archive.tar "$@" && gzip -nc archive.tar > "$release/$name.tar.gz") ;;
    esac
done
shasum -a 256 -c "$work/inputs" >/dev/null || die 'compiler or driver changed; rerun packaging'
(cd "$release" && shasum -a 256 VERSION install.sh install.ps1 fire.pyz fire-*.tar.gz fire-*.zip > SHA256SUMS &&
    shasum -a 256 -c SHA256SUMS)
[ ! -e "$out" ] && [ ! -L "$out" ] || die "destination exists: $out"
mv "$release" "$out"
echo "Packaged Fire in $out"
