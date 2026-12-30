#!/bin/sh
# Link only the runtimes imported by a native .o. Heap maps don't need Metal.
set -eu
kind=$1
obj=$2
out=$3
prepared=${4-}
# /bin/sh on Apple Silicon already knows the architecture. Use uname on
# other shells and on Intel where HOSTTYPE may be i386 even in 64-bit mode.
# shellcheck disable=SC3028
case ${OSTYPE-}:${HOSTTYPE-} in
    darwin*:arm64) host='Darwin arm64' ;;
    *) host=$(uname -sm) ;;
esac
profile=${FIRE_PROFILE:-dev}
# firec sources this file after setting root. $0 is then firec itself.
[ "$prepared" = --prepared ] ||
root=$(CDPATH='' cd "${0%/*}/.." && pwd)
# The C runtimes are the same for every program, so compile them once for each
# set of flags. Fail if there is no private cache; the caller then compiles as
# usual, and reports any error. Like the macOS cache, this one lives beside the
# trusted compiler, and only an owner-private directory can supply objects.
linux_objects() {
    [ "${FIRE_CACHE:-1}" = 1 ] || return 1
    level=; flags=; names=
    for arg do
        case $arg in
            "${0%/*}"/../runtime/*.c) arg=${arg##*/}; names="$names ${arg%.c}" ;;
            -O*) level=$arg ;; # The last one applies to every source.
            -std=*|-D*|-f*|-pthread) flags="$flags $arg" ;;
        esac
    done
    [ -n "$names" ] && cc_path=$(command -v "${CC:-cc}") || return 1
    store=$root/.fire-build/cache
    [ -d "$store" ] || (umask 077; mkdir "$store") 2>/dev/null || return 1
    [ ! -L "$store" ] && [ "$(stat -c %u:%a "$store" 2>/dev/null)" = "$(id -u):700" ] || return 1
    # An upgrade replaces the compiler or the C library's headers.
    key=$({
        printf '%s\n' "$cc_path" "$level$flags" "$names" "${CPATH-}" "${C_INCLUDE_PATH-}" "${COMPILER_PATH-}" "${GCC_EXEC_PREFIX-}"
        stat -Lc '%s %Y %i' "$cc_path" /usr/include/features.h 2>/dev/null
        cd "$root/runtime" && cat ./*.h && for name in $names; do cat "$name.c" || exit 1; done
    } | sha256sum) || return 1
    key=${key%% *}
    [ -n "$key" ] || return 1
    objects() { (cd "$store" && for name in $names; do sha256sum "$key-$name.o" || exit 1; done) 2>/dev/null; }
    if [ -f "$store/$key.ok" ] && [ "$(objects)" = "$(cat "$store/$key.ok")" ]; then return 0; fi
    (
        fresh=$(mktemp -d "$store/new.XXXXXXXX") || exit 1
        trap 'rm -rf "$fresh"' EXIT
        trap 'exit 1' INT TERM HUP
        pids=
        for name in $names; do
            # shellcheck disable=SC2086
            "$cc_path" $level $flags -c "$root/runtime/$name.c" -o "$fresh/$key-$name.o" 2>/dev/null &
            pids="$pids $!"
        done
        for compile_pid in $pids; do wait "$compile_pid" || exit 1; done
        # Each move replaces a file in one step. The list of digests comes last.
        mv -f "$fresh"/*.o "$store" && objects > "$fresh/ok" && mv -f "$fresh/ok" "$store/$key.ok"
    )
}
if [ "${host%% *}" = Linux ]; then
    tool_work=
    codec_work=
    case $kind in
        compiler) set -- -lz3 ;;
        program)
            set --
            imports=$(nm -u "$obj")
            # Linux x86-64 programs whose undefined symbols are libc-shaped
            # become standalone static syscall ELFs: no glibc, no ld-linux.
            static_ok=yes
            case ${host#* } in x86_64|amd64) ;; *) static_ok=no ;; esac
            case $imports in *fire_*|*__gmp*|*__libc*) static_ok=no ;; esac
            if [ "$static_ok" = yes ]; then
                while IFS= read -r sym; do
                    [ -z "$sym" ] && continue
                    case $sym in
                        write|read|exit|_exit|abort|mmap|brk|open|close|lseek|memcpy|memmove|memset|memcmp|memchr|strlen|strcmp|strncmp|strcpy|strncpy|strcat|strchr|strrchr|atoi|atol|malloc|calloc|free|realloc|putchar|printf) ;;
                        *) static_ok=no; break ;;
                    esac
                done <<EOF
$(printf '%s\n' "$imports" | awk '{print $NF}')
EOF
            fi
            if [ "$static_ok" = yes ]; then
                # GNU ld records a local FILE symbol for runtime labels.
                # Keep the object basename stable across unstripped links.
                rt_dir=$(mktemp -d "$(dirname "$obj")/fire-linux-rt.XXXXXXXXXX")
                rt=$rt_dir/runtime.o
                trap 'rm -f "$rt"; rmdir "$rt_dir"' EXIT
                python3 -I -B "$root/bootstrap/linux_rt.py" "$rt"
                set -- -nostdlib -static -e _start -z noexecstack -z separate-code --gc-sections --build-id=none
                case $profile in
                    release|fast|small) set -- "$@" -s ;;
                esac
                ld "$@" "$obj" "$rt" -o "$out"
                exit $?
            fi
            os=no; sys_store=no; sys_io=no; sys_math=no; sys_codec=no
            case $imports in *fire_os_*) os=yes ;; esac
            case $imports in *fire_sys_store_*) sys_store=yes ;; esac
            case $imports in *fire_sys_cli_*|*fire_sys_clock_*|*fire_sys_console_*|*fire_sys_mmap_*|*fire_sys_read_store*|*fire_sys_file_*|*fire_sys_dir_*) sys_io=yes; sys_store=yes; os=yes ;; esac
            case $imports in *fire_sys_store_crc32*|*fire_sys_store_adler32*|*fire_sys_store_base64*|*fire_sys_store_fnv1a64*|*fire_sys_f32_to_f16_bits*|*fire_sys_f32_to_bf16_bits*) sys_codec=yes; sys_store=yes ;; esac
            if printf '%s\n' "$imports" | grep -qE 'fire_sys_f32_(rsqrt|parse|add|sub|mul|div|sqrt|sin|cos|tan|atan2|acos|pow|exp|log|floor|abs|neg|min|max|lt|le|from|to_i64|to_u64|format)'; then
                sys_math=yes; sys_store=yes
            fi
            case $imports in *fire_tools_*)
                if [ -f "$root/THIRD_PARTY_NOTICES.txt" ]; then
                    tool_lib=$root/runtime/tools.a
                    if [ ! -f "$tool_lib" ] || [ -L "$tool_lib" ]; then
                        echo 'Fire tool runtime missing or linked. Reinstall the Linux kit.' >&2
                        exit 1
                    fi
                else
                    tool_work=$(mktemp -d "$(dirname "$obj")/fire-tools.XXXXXXXX")
                    trap 'rm -rf ${tool_work:+"$tool_work"} ${codec_work:+"$codec_work"}' EXIT
                    trap 'exit 1' INT TERM HUP
                    /bin/sh "$root/bootstrap/tools-runtime.sh" "$root" "$tool_work" "$imports"
                    tool_lib=$tool_work/tools.a
                fi
                set -- "$@" "$tool_lib" ;;
            esac
            if [ "$sys_codec" = yes ]; then
                codec_work=$(mktemp -d "$(dirname "$obj")/fire-codec.XXXXXXXX")
                trap 'rm -rf ${tool_work:+"$tool_work"} ${codec_work:+"$codec_work"}' EXIT
                trap 'exit 1' INT TERM HUP
                case ${host#* } in aarch64|arm64) codec_arch=arm64 ;; *) codec_arch=x64 ;; esac
                /bin/sh "$root/bootstrap/sys-codec-runtime.sh" "$root" "$codec_work" "$imports" "linux-$codec_arch"
                set -- "$@" "$codec_work/sys_codec.a"
            fi
            case $imports in *__gmp*) set -- "$@" -lgmp ;; esac
            if [ "$sys_store" = yes ]; then set -- "$@" -O2 "${0%/*}/../runtime/sys_store.c"; fi
            if [ "$sys_io" = yes ]; then set -- "$@" -std=c11 -O2 "${0%/*}/../runtime/sys_io.c"; fi
            if [ "$sys_math" = yes ]; then set -- "$@" -O2 "${0%/*}/../runtime/sys_math.c" -lm; fi
            case $imports in *fire_disk_*) set -- "$@" -O2 "${0%/*}/../runtime/disk.c" ;; esac
            case $imports in *fire_heap_*) set -- "$@" -O3 "${0%/*}/../runtime/heap.c" ;; esac
            if [ "$os" = yes ]; then set -- "$@" -std=c11 -O2 "${0%/*}/../runtime/os.c"; fi
            case $imports in *fire_f64_*) set -- "$@" -std=c11 -O2 "${0%/*}/../runtime/float.c" -lm ;; esac
            case $imports in *fire_distances*) set -- "$@" -O3 -DFIRE_GRID_CPU_ONLY "${0%/*}/../runtime/distances.c" ;; esac
            if [ "$os" = yes ]; then
                set -- "$@" -pthread
            else
                case $imports in *fire_heap_*|*fire_disk_*|*fire_tools_*|*fire_distances*) set -- "$@" -pthread ;; esac
            fi
            set -- "$@" -fPIE -pie -fstack-protector-strong -Wl,-z,relro,-z,now,-z,noexecstack
            case $profile in
                release|fast) set -- "$@" -Wl,-O1 -s ;;
                small) set -- "$@" -Wl,--gc-sections -Wl,-O1 -s ;;
            esac ;;
        *) echo 'tune and evolve require Apple Silicon' >&2; exit 1 ;;
    esac
    status=0
    if [ "$kind" = program ] && linux_objects "$@"; then
        # Same command, with each runtime source replaced by its object.
        for arg do
            shift
            case $arg in "${0%/*}"/../runtime/*.c) arg=${arg##*/}; arg=$store/$key-${arg%.c}.o ;; esac
            set -- "$@" "$arg"
        done
    fi
    "${CC:-cc}" "$obj" -o "$out" "$@" || status=$?
    exit "$status"
fi
arch=${host#* }
os=$(/usr/sbin/sysctl -n kern.osproductversion)
minimum=${MACOSX_DEPLOYMENT_TARGET:-${os%%.*}.0}
set -- -arch "$arch" "$obj" -o "$out"
if [ "$prepared" != --prepared ]; then
    link_tools=/usr/bin
    cache=
    if [ "$kind" != compiler ] && [ -r "$root/bootstrap/build-cache.sh" ]; then
        # shellcheck source=bootstrap/build-cache.sh
        . "$root/bootstrap/build-cache.sh"
        cache_setup
    fi
fi
# The resident macOS driver starts discovery while the compiler works.
# EOF means the compiler failed. Do not read or link a partial object.
# A program with no imports can still use the stub without an SDK.
sdk=; version=; live_plan=; selected=
if [ "$prepared" = --await-object ] || [ "$prepared" = --await-plan ]; then
    sdk=$(/usr/bin/xcrun --sdk macosx --show-sdk-path 2>/dev/null) || sdk=
    version=$(/usr/bin/xcrun --sdk macosx --show-sdk-version 2>/dev/null) || version=
    if [ "$prepared" = --await-plan ]; then
        # The private pipe carries the canonical toolchain and arguments
        # to the controller. Disable capture for untracked search paths.
        exec 3>&1 1>&2
        if [ -n "$cache" ] && [ -n "$sdk" ] && [ -n "$version" ] &&
           [ "${CPATH:-/usr/local/include}" = /usr/local/include ] &&
           [ "${LIBRARY_PATH:-/usr/local/lib}" = /usr/local/lib ]; then
            live_plan=yes
            printf '%s\0' "$developer" "$sdk_dir" "$sdk" "$link_tools" "$solver" >&3
        else
            printf '\0' >&3
        fi
    fi
    IFS= read -r ready && [ "$ready" = ready ] || exit 1
fi
# Record exactly the native linker invocation, with unambiguous boundaries
# even for whitespace and newlines in a path. No string is shell-evaluated.
link_record() {
    if [ -n "$live_plan" ]; then
        printf '%s\0' "$selected" "$imports" "$@" >&3
    fi
}
if [ "$kind" != compiler ]; then imports=$("$link_tools/nm" -uj "$obj"); fi
if [ -n "$live_plan" ]; then
    # Only ordinary runtime components are eligible. Package libraries,
    # frameworks and tool drivers always use the original path.
    while IFS= read -r sym; do
        case "$sym" in
            ''|_fire_heap_*|_fire_disk_*|_fire_os_*|_fire_f64_*|_printf|_putchar|_exit|_malloc|_free|_memcpy|_memset) ;;
            *) live_plan=; break ;;
        esac
    done <<EOF
$imports
EOF
    if [ -n "$live_plan" ]; then set -- "$@" -dependency_info "$obj.deps"; fi
fi
if [ "$kind" = program ]; then
    case $profile in
        fast|release) set -- "$@" -dead_strip -no_exported_symbols ;;
        small) set -- "$@" -dead_strip -no_exported_symbols -no_function_starts -no_data_in_code_info ;;
    esac
    # With no imports the loader only needs the libSystem install name.
    # Leave all symbol binding (including stdio) to the selected SDK.
    stub=$root/bootstrap/console.tbd
    if [ -z "$imports" ] && [ -f "$stub" ]; then
        set -- "$@" -platform_version macos "$minimum" "$os" "$stub" -x
        link_record "$@"
        exec "$link_tools/ld" "$@"
    fi
fi
[ -n "$sdk" ] || sdk=$(/usr/bin/xcrun --sdk macosx --show-sdk-path)
[ -n "$version" ] || version=$(/usr/bin/xcrun --sdk macosx --show-sdk-version)
set -- "$@" -platform_version macos "$minimum" "$version" -syslibroot "$sdk" -lSystem -dead_strip_dylibs
if [ "$kind" = compiler ]; then
    set -- "$@" "-L$(pkg-config --variable=libdir z3)" -lz3
fi
if [ "$kind" = program ] || [ "$kind" = tune ] || [ "$kind" = evolve ]; then
    case "$imports" in *__gmp*)
        if [ "$prepared" = --prepared ]; then : > "$work/gmp"; fi
        set -- "$@" "-L$(pkg-config --variable=libdir gmp)" -lgmp ;;
    esac
    case "$imports" in *_fire_tools_*)
        if [ "$kind" != program ] || [ "$arch" != arm64 ]; then
            echo 'tool evaluations require an Apple Silicon program' >&2
            exit 1
        fi
        if [ "$prepared" = --prepared ]; then : > "$work/tools"; fi
        if [ -f "$root/THIRD_PARTY_NOTICES.txt" ]; then
            tool_work=$root/runtime
            if [ ! -f "$tool_work/tools.a" ] || [ -L "$tool_work/tools.a" ]; then
                echo 'Fire tool runtime missing or linked. Reinstall the macOS arm64 kit.' >&2
                exit 1
            fi
        else
            tool_work=$(mktemp -d "$(dirname "$obj")/fire-tools.XXXXXXXX")
            /bin/sh "$root/bootstrap/tools-runtime.sh" "$root" "$tool_work" "$imports"
        fi
        set -- "$@" "$tool_work/tools.a" ;;
    esac
    heap=no; maps=no; disk=no; os=no; flt=no; sys_store=no; sys_io=no; sys_math=no; sys_codec=no; sys_metal=no; sys_metal_tex=no; sys_metal_rt=no; sys_metal_rt_dyn=no; sys_metal_graph=no; sys_metal_ane=no; sys_img=no
    case $imports in *_fire_disk_*) disk=yes ;; esac
    case $imports in *_fire_heap_*) heap=yes ;; esac
    case $imports in *_fire_os_*) os=yes ;; esac
    case $imports in *_fire_f64_*) flt=yes ;; esac
    case $imports in *_fire_sys_store_*) sys_store=yes ;; esac
    case $imports in *_fire_sys_cli_*|*_fire_sys_clock_*|*_fire_sys_console_*|*_fire_sys_mmap_*|*_fire_sys_read_store*|*_fire_sys_file_*|*_fire_sys_dir_*) sys_io=yes; sys_store=yes; os=yes ;; esac
    case $imports in *_fire_sys_decode_image_store*|*_fire_sys_store_decode_image*) sys_store=yes; sys_img=yes ;; esac
    case $imports in *_fire_sys_store_crc32*|*_fire_sys_store_adler32*|*_fire_sys_store_base64*|*_fire_sys_store_fnv1a64*|*_fire_sys_f32_to_f16_bits*|*_fire_sys_f32_to_bf16_bits*) sys_codec=yes; sys_store=yes ;; esac
    if printf '%s\n' "$imports" | grep -qE '_fire_sys_f32_(rsqrt|parse|add|sub|mul|div|sqrt|sin|cos|tan|atan2|acos|pow|exp|log|floor|abs|neg|min|max|lt|le|from|to_i64|to_u64|format)'; then
        sys_math=yes; sys_store=yes
    fi
    case $imports in *_fire_sys_metal_*) sys_metal=yes; sys_store=yes; sys_io=yes; os=yes ;; esac
    case $imports in *_fire_sys_metal_tex_*|*_fire_sys_metal_set_tex*) sys_metal_tex=yes ;; esac
    case $imports in *_fire_sys_metal_accel_*|*_fire_sys_metal_set_accel*) sys_metal_rt=yes ;; esac
    case $imports in *_fire_sys_metal_dyn_*) sys_metal_rt=yes; sys_metal_rt_dyn=yes ;; esac
    case $imports in *_fire_sys_metal_alloc_fast*|*_fire_sys_metal_exec_batch*) sys_metal_graph=yes ;; esac
    case $imports in *_fire_sys_metal_ane_*) sys_metal_ane=yes ;; esac
    case $imports in *_fire_parallel*|*_fire_distances*) maps=yes ;; esac
    if [ "$maps" = no ]; then
        if [ "$kind" != program ]; then echo "firec $kind requires a checked map" >&2; exit 1; fi
        if [ "$heap" = no ] && [ "$disk" = no ] && [ "$os" = no ] && [ "$flt" = no ] && [ "$sys_store" = no ] && [ "$sys_io" = no ] && [ "$sys_math" = no ] && [ "$sys_codec" = no ] && [ "$sys_img" = no ] && [ "$sys_metal" = no ]; then link_record "$@"; exec "$link_tools/ld" "$@"; fi
    fi
    pids=; fresh=
    if [ -n "$cache" ]; then
        hashes=$(cache_hashes) && runtime_key=$(cache_key "$arch" "$hashes") || cache=
    fi
    if [ -n "$live_plan" ]; then
        bridge=$obj.runtime
        trap 'for pid in $pids; do kill "$pid" 2>/dev/null || :; done; wait' EXIT
    else
        bridge=$(mktemp -d "${TMPDIR:-/tmp}/fire-map.XXXXXX")
        trap 'for pid in $pids; do kill "$pid" 2>/dev/null || :; done; wait; rm -rf "$bridge"' EXIT
    fi
    trap 'exit 1' INT TERM HUP
    runtime_object() {
        part=$1; shift
        if [ -n "$live_plan" ]; then
            selected="$selected $part"
        fi
        if [ -n "$cache" ] && cache_restore_object "$part"; then return; fi
        /usr/bin/xcrun clang -arch "$arch" "$@" -o "$bridge/$part.o" &
        pids="$pids $!"
        fresh="$fresh $part"
    }
    if [ "$disk" = yes ]; then
        runtime_object disk -O2 -fstack-protector-strong -Wall -Wextra -c "$root/runtime/disk.c"
        set -- "$@" "$bridge/disk.o"
    fi
    if [ "$heap" = yes ]; then
        runtime_object heap -O3 -fstack-protector-strong -Wall -Wextra -c "$root/runtime/heap.c"
        set -- "$@" "$bridge/heap.o"
    fi
    if [ "$os" = yes ]; then
        runtime_object os -std=c11 -O2 -fstack-protector-strong -Wall -Wextra -c "$root/runtime/os.c"
        set -- "$@" "$bridge/os.o"
    fi
    if [ "$flt" = yes ]; then
        runtime_object float -std=c11 -O2 -fstack-protector-strong -Wall -Wextra -c "$root/runtime/float.c"
        set -- "$@" "$bridge/float.o"
    fi
    if [ "$sys_codec" = yes ]; then
        /bin/sh "$root/bootstrap/sys-codec-runtime.sh" "$root" "$bridge" "$imports" "macos-$arch"
        set -- "$@" "$bridge/sys_codec.a"
    fi
    if [ "$sys_store" = yes ]; then
        runtime_object sys_store -O2 -c "$root/runtime/sys_store.c"
        set -- "$@" "$bridge/sys_store.o"
    fi
    if [ "$sys_io" = yes ]; then
        runtime_object sys_io -std=c11 -O2 -c "$root/runtime/sys_io.c"
        set -- "$@" "$bridge/sys_io.o"
    fi
    if [ "$sys_math" = yes ]; then
        runtime_object sys_math -O2 -c "$root/runtime/sys_math.c"
        set -- "$@" "$bridge/sys_math.o" -lm
    fi
    if [ "$sys_img" = yes ]; then
        runtime_object sys_img -O2 -fobjc-arc -c "$root/runtime/sys_image.m"
        set -- "$@" "$bridge/sys_img.o" -framework Foundation -framework ImageIO -framework CoreGraphics -framework CoreFoundation
        if [ "$sys_metal" = no ] && [ "$maps" = no ]; then
            set -- "$@" -lobjc
        fi
    fi
    if [ "$sys_metal" = yes ]; then
        runtime_object sys_metal_core -O2 -fobjc-arc -c "$root/runtime/sys_metal_core.m"
        runtime_object sys_metal_queue -O2 -fobjc-arc -c "$root/runtime/sys_metal_queue.m"
        runtime_object sys_metal_buf -O2 -fobjc-arc -c "$root/runtime/sys_metal_buf.m"
        runtime_object sys_metal_src -O2 -fobjc-arc -c "$root/runtime/sys_metal_src.m"
        set -- "$@" "$bridge/sys_metal_core.o" "$bridge/sys_metal_queue.o" "$bridge/sys_metal_buf.o" "$bridge/sys_metal_src.o"
        if [ "$sys_metal_tex" = yes ]; then
            runtime_object sys_metal_tex -O2 -fobjc-arc -c "$root/runtime/sys_metal_tex.m"
            set -- "$@" "$bridge/sys_metal_tex.o"
        fi
        if [ "$sys_metal_rt" = yes ]; then
            runtime_object sys_metal_rt -O2 -fobjc-arc -c "$root/runtime/sys_metal_rt.m"
            set -- "$@" "$bridge/sys_metal_rt.o"
        fi
        if [ "$sys_metal_rt_dyn" = yes ]; then
            runtime_object sys_metal_rt_dyn -O2 -fobjc-arc -c "$root/runtime/sys_metal_rt_dyn.m"
            set -- "$@" "$bridge/sys_metal_rt_dyn.o"
        fi
        if [ "$sys_metal_graph" = yes ]; then
            runtime_object sys_metal_graph -O2 -fobjc-arc -c "$root/runtime/sys_metal_graph.m"
            set -- "$@" "$bridge/sys_metal_graph.o"
        fi
        if [ "$sys_metal_ane" = yes ]; then
            runtime_object sys_metal_ane_mil -std=c11 -O2 -c "$root/runtime/sys_metal_ane_mil.c"
            runtime_object sys_metal_ane -O2 -fobjc-arc -c "$root/runtime/sys_metal_ane.m"
            set -- "$@" "$bridge/sys_metal_ane_mil.o" "$bridge/sys_metal_ane.o" -framework CoreML -framework CoreVideo -framework IOSurface -framework CoreFoundation
        fi
        if [ "$maps" = no ] || [ "$arch" = x86_64 ]; then
            set -- "$@" -framework Foundation -framework Metal -lobjc
        fi
    fi
    if [ "$maps" = yes ] && [ "$arch" = x86_64 ]; then
        runtime_object pairs -O3 -DFIRE_GRID_CPU_ONLY -c "$root/runtime/distances.c"
        set -- "$@" "$bridge/pairs.o"
    elif [ "$maps" = yes ]; then
        runtime_object resources -O2 -fobjc-arc -c "$root/runtime/metal.m"
        case "$imports" in *_fire_parallel*)
            runtime_object map -O2 -fobjc-arc -c "$root/runtime/parallel.m"
            set -- "$@" "$bridge/map.o" ;;
        esac
        case "$imports" in *_fire_distances*)
            runtime_object metal -O2 -fobjc-arc -c "$root/bench/levenshtein.m"
            runtime_object pairs -O3 -c "$root/runtime/distances.c"
            set -- "$@" "$bridge/metal.o" "$bridge/pairs.o" ;;
        esac
        set -- "$@" -framework Foundation -framework Metal -lobjc
    fi
    if [ "$sys_metal" = yes ] || [ "$sys_img" = yes ] || [ "$maps" = yes ]; then
        # Objective-C @available(...) checks lower to ___isPlatformVersionAtLeast in libclang_rt.osx.a.
        clang_rt=$(/usr/bin/xcrun clang --print-file-name=libclang_rt.osx.a 2>/dev/null) || clang_rt=
        case $clang_rt in
            /*) if [ -f "$clang_rt" ]; then set -- "$@" "$clang_rt"; fi ;;
        esac
    fi
    failed=0
    for pid in $pids; do wait "$pid" || failed=1; done
    pids=
    [ "$failed" = 0 ] || exit 1
    if [ -n "$cache" ]; then
        for part in $fresh; do cache_save_object "$part" || :; done
    fi
    link_record "$@"
    if [ "$maps" = no ] || [ "$arch" = x86_64 ]; then "$link_tools/ld" "$@"; exit 0; fi
    "$link_tools/ld" "$@" "$bridge/resources.o"
    if [ "$kind" != program ]; then
        xcrun clang -O2 -arch arm64 -fobjc-arc -DFIRE_TUNED -c "$root/runtime/metal.m" -o "$bridge/profile.o"
        xcrun clang -O2 -arch arm64 -fobjc-arc -c "$root/runtime/tune.m" -o "$bridge/tune.o"
        python3 -I -B "$root/bootstrap/tune.py" "$kind" "$bridge" "$out" "$obj" "$@" "$bridge/profile.o" "$bridge/tune.o"
    fi
else
    exec "$link_tools/ld" "$@"
fi
