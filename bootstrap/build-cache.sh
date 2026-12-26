# shellcheck shell=sh
# The caller supplies the build paths. Darwin's /bin/sh sets UID and HOSTTYPE.
# shellcheck disable=SC2154,SC3028
# Sourced by firec and link.sh on macOS, and by the two scripts that build
# checked runtimes on macOS and Linux. Keep all cache state beside the
# trusted compiler, never in an arbitrary project. A read-only kit still works.

# Resolve the install name, which can point outside pkg-config's current
# prefix. The release kit uses paths relative to the executable. Decline
# reuse for a dynamic search path we cannot resolve unambiguously.
cache_dylib() {
    otool=${3:-/usr/bin}/otool
    [ -x "$otool" ] || otool=/usr/bin/otool
    links=$(exec "$otool" -L "$1" 2>/dev/null) || return 1
    path=
    while IFS= read -r line; do
        case $line in
            [[:space:]]*".dylib (compatibility "*)
                name=${line% "("*}
                case ${name##*/} in *lib"$2"*.dylib) ;; *) continue ;; esac
                [ -z "$path" ] || return 1
                path=${name#"${name%%[![:space:]]*}"} ;;
        esac
    done <<EOF
$links
EOF
    case $path in
        @loader_path/*|@executable_path/*) path=${1%/*}/${path#*/} ;;
        /*|'') ;;
        *) return 1 ;;
    esac
    printf '%s' "$path"
}

cache_solver() {
    case $1 in
        Darwin)
            [ -z "${DYLD_LIBRARY_PATH-}${DYLD_INSERT_LIBRARIES-}" ] || return 1
            cache_dylib "$2" z3 "${3-}" ;;
        Linux)
            ldd "$2" 2>/dev/null | sed -n 's|.*libz3[^ ]* => \(/.*\) (0x.*|\1|p' ;;
        *) return 1 ;;
    esac
}

# Once per driver invocation, including a project with many test files.
# The compiler itself also reports the version of its loaded solver.
cache_solver_digest() {
    # A prepared native build already resolved the compiler's install name.
    if [ -z "$cache" ]; then solver=$(cache_solver "$(uname -s)" "$1") || return 1; fi
    if [ -n "$solver" ]; then library_digest "$solver"; fi
}

cache_setup() {
    cache=
    link_tools=/usr/bin
    [ -z "${TOOLCHAINS-}${C_INCLUDE_PATH-}${OBJC_INCLUDE_PATH-}${DYLD_LIBRARY_PATH-}${DYLD_INSERT_LIBRARIES-}${CCC_OVERRIDE_OPTIONS-}" ] || return 0
    # Replace each command-substitution shell instead of forking another process.
    developer=$(exec /usr/bin/xcode-select -p) || return 0
    tools=$developer/Toolchains/XcodeDefault.xctoolchain/usr/bin
    sdk_dir=$developer/Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk
    if [ ! -d "$tools" ]; then
        tools=$developer/usr/bin
        sdk_dir=$developer/SDKs/MacOSX.sdk
    fi
    # xcrun also sets these defaults when it launches other developer tools.
    [ -z "${SDKROOT-}" ] || [ "$SDKROOT" -ef "$sdk_dir" ] || return 0
    # Skip repeated xcrun dispatch via /usr/bin/{nm,ld} on standard layouts.
    [ -x "$tools/nm" ] && [ -x "$tools/ld" ] || return 0
    # Used by the linker, including when firec sources it directly.
    # shellcheck disable=SC2034
    link_tools=$tools
    [ "${FIRE_CACHE:-1}" = 1 ] && [ -x /usr/bin/openssl ] || return 0
    store=$root/.fire-build/cache
    if [ ! -d "$store" ]; then (umask 077; /bin/mkdir -p "$store") 2>/dev/null || return 0; fi
    [ ! -L "$store" ] && [ -w "$store" ] || return 0
    # System libraries live in the dyld shared cache. Track the OS build,
    # SDK and actual toolchain, not the nonexistent /usr/lib files.
    set -- "${1:-$root/bootstrap/link.sh}" "$store" "$tools/clang" "$tools/ld" "$sdk_dir/SDKSettings.plist" /System/Library/CoreServices/SystemVersion.plist
    if [ "${prepared-}" = --await-plan ]; then
        set -- "$@" "$tools/nm" /usr/bin/xcrun /usr/bin/xcode-select
    fi
    solver=$(cache_solver Darwin "$root/.fire-build/firec" "$tools") || return 0
    if [ -n "$solver" ]; then set -- "$@" "$solver"; fi
    stamp=$(exec /usr/bin/stat -Lf '%z:%u:%Lp:%i:%Fm:%Fc' "$@" 2>/dev/null) || return 0
    # The largest source, with 64 KiB for the library behind it.
    [ "${stamp%%:*}" -le 1114112 ] || return 0
    # Omit the input and cache directory timestamps (the latter changes
    # on every write). Only an owner-private directory can supply objects.
    nl='
'
    stamp=${stamp#*"$nl"}
    case ${stamp#*:} in "${UID-}:700:"*) ;; *) return 0 ;; esac
    stamp=$developer$nl$solver$nl${stamp#*"$nl"}
    # Empty and relative components of compiler search paths depend on cwd.
    # Record each variable separately; a colon can belong to either list.
    case ${CPATH-}${LIBRARY_PATH-} in
        *"$nl"*) return 0 ;;
        ?*) stamp="$stamp$nl$PWD$nl${CPATH-}$nl${LIBRARY_PATH-}" ;;
    esac
    cache=$store
}

cache_key() {
    digest=$(printf '%s\0' "$stamp" "${MACOSX_DEPLOYMENT_TARGET-}" "${CPATH-}" "${LIBRARY_PATH-}" "$@" | /usr/bin/openssl dgst -sha256 -r) || return 1
    printf '%s' "${digest%% *}"
}

# Only called inside command substitution.
cache_hashes() {
    exec /usr/bin/openssl dgst -sha256 -r "$@" "$root/bootstrap/link.sh" "$root/bootstrap/build-cache.sh" "$root/bootstrap/sys-codec-runtime.sh" \
        "$root/runtime/metal.m" "$root/runtime/metal.h" "$root/runtime/plan.h" "$root/runtime/parallel.m" \
        "$root/runtime/heap.c" "$root/runtime/heap.h" "$root/runtime/os.c" "$root/runtime/os.h" \
        "$root/runtime/float.c" "$root/runtime/float.h" "$root/runtime/disk.c" "$root/runtime/distances.c" "$root/runtime/grid.h" \
        "$root/runtime/sys_services.h" "$root/runtime/sys_store.c" "$root/runtime/sys_io.c" "$root/runtime/sys_math.c" \
        "$root/runtime/sys_codec.fire" "$root/runtime/sys_codec_abi.c" "$root/runtime/sys_image.m" \
        "$root/runtime/sys_metal_internal.h" "$root/runtime/sys_metal_core.m" "$root/runtime/sys_metal_queue.m" "$root/runtime/sys_metal_buf.m" "$root/runtime/sys_metal_src.m" "$root/runtime/sys_metal_tex.m" "$root/runtime/sys_metal_rt.m" "$root/runtime/sys_metal_rt_dyn.m" "$root/runtime/sys_metal_graph.m" "$root/runtime/sys_metal_ane_mil.h" "$root/runtime/sys_metal_ane_mil.c" "$root/runtime/sys_metal_ane.m" \
        "$root/bench/levenshtein.m"
}

# Copy first, then verify the exact bytes the linker will see. A missing or
# mismatched digest (including interrupted writes) just causes a recompile.
cache_restore_object() {
    cached=$cache/$runtime_key-$1.o
    [ -f "$cached" ] && [ -f "$cached.sha256" ] || return 1
    IFS= read -r expected < "$cached.sha256" || return 1
    cp "$cached" "$bridge/$1.o" || return 1
    actual=$(/usr/bin/openssl dgst -sha256 -r < "$bridge/$1.o") && [ "$actual" = "$expected" ]
}

cache_save_object() {
    cached=$cache/$runtime_key-$1.o
    /usr/bin/openssl dgst -sha256 -r < "$bridge/$1.o" > "$bridge/hash" &&
        cp "$bridge/$1.o" "$bridge/copy" && mv -f "$bridge/copy" "$cached" &&
        mv -f "$bridge/hash" "$cached.sha256"
}

# A receipt is a fingerprint, never a cached executable. Open both files by
# descriptor so the private snapshot and final output have identical names.
cache_receipt() {
    # One slot per absolute output path, not one per edit. Two worktrees
    # producing identical programs must not evict one another's receipts.
    # Lines in order: destination key, object (empty on initial lookup),
    # checked source, executable, then toolchain and runtime inputs.
    hashes=$(cache_hashes /dev/fd/5 /dev/fd/6 /dev/fd/3 /dev/fd/4 "$compiler" \
        "$root/firec" "$root/bootstrap/console.tbd" 3< "$1" 4< "$2" 6< "${3:-/dev/null}" 5<<EOF
$out
EOF
    ) || return 1
    digest=${hashes%% *}
    hashes=${hashes#*"$nl"}
    object_hash=${hashes%%"$nl"*}
    hashes=${hashes#*"$nl"}
    case $digest in ''|*[!0-9a-f]*) return 1 ;; esac
    # A plain build may skip the checker. Never let an incremental proof
    # populate that slot, even for the same output, input and profile.
    receipt=$cache/$digest-$profile-$optimization-$incremental.ok
    actual="$hashes
$stamp
${HOSTTYPE-}:${MACOSX_DEPLOYMENT_TARGET-}"
}

# The link step records which optional inputs matter, including static GMP.
# On lookup, re-resolve the link choices as well as any actual install name.
cache_extras() {
    binary=$1
    shift
    case $needs in -|-g|-t|-gt) ;; *) return 1 ;; esac
    case $needs in *g*)
        libdir=$(pkg-config --variable=libdir gmp) || return 1
        case $libdir in /*) ;; *) return 1 ;; esac
        for candidate in "$libdir/libgmp.tbd" "$libdir/libgmp.dylib" "$libdir/libgmp.a"; do
            if [ -f "$candidate" ]; then set -- "$@" "$candidate"; fi
        done
        [ "$#" -gt 0 ] || return 1
        linked=$(cache_dylib "$binary" gmp "$link_tools") || return 1
        if [ -n "$linked" ]; then set -- "$@" "$linked"
        elif [ ! -f "$libdir/libgmp.a" ]; then return 1; fi ;;
    esac
    case $needs in *t*)
        if [ -f "$root/THIRD_PARTY_NOTICES.txt" ]; then
            [ ! -L "$root/runtime/tools.a" ] || return 1
            set -- "$@" "$root/runtime/tools.a"
        else
            core=$root/examples/tools/core
            set -- "$@" "$root/bootstrap/tools-runtime.sh" "$core"/*.fire "$core/tools_os.c"
        fi ;;
    esac
    if [ "$#" -gt 0 ]; then
        extra=$(library_digest "$@") || return 1
        actual=$actual$nl$extra
    fi
}

# With no object only an exact source match permits a shortcut. After
# checking, require the new object to match and allow only the source to differ.
cache_hit() {
    [ -f "$out" ] && [ -x "$out" ] && [ ! -L "$out" ] || return 1
    cache_receipt "$input" "$out" "${1-}" || return 1
    [ -f "$receipt" ] && [ ! -L "$receipt" ] || return 1
    # Darwin's sh reads a file directly, without spawning cat.
    # shellcheck disable=SC3034
    expected=$(< "$receipt")
    if [ "$#" -gt 0 ] && [ "$object_hash" != "${expected%%"$nl"*}" ]; then return 1; fi
    rest=${expected#*"$nl"}
    needs=${rest%%"$nl"*}
    cache_extras "$out" || return 1
    previous=${rest#*"$nl"}
    if [ "$actual" = "$previous" ]; then return 0; fi
    [ "$#" -gt 0 ] && [ "${actual#*"$nl"}" = "${previous#*"$nl"}" ] && cache_publish
}

cache_publish() {
    printf '%s\n' "$object_hash" "$needs" "$actual" > "$work/receipt" && mv -f "$work/receipt" "$receipt"
}

cache_save() {
    [ ! -f "$work/external" ] || return 1
    cache_receipt "$input" "$work/program" "$work/main.o" || return 1
    needs=-
    if [ -f "$work/gmp" ]; then needs=${needs}g; fi
    if [ -f "$work/tools" ]; then needs=${needs}t; fi
    cache_extras "$work/program" || return 1
    cache_publish
}

library_digest() {
    if [ -x /usr/bin/openssl ]; then /usr/bin/openssl dgst -sha256 -r "$@"; else sha256sum "$@"; fi
}

# tools-runtime.sh and sys-codec-runtime.sh prove and compile the same sources
# for every program, so they keep the finished archive. Its name is a digest of
# everything it depends on: the options (words before --), the files (after it),
# Fire's compiler and solver, and the C compiler, which is the first word.
# A release build sets ZERO_AR_DATE and always starts from the sources.
library_find() {
    library=
    [ "${FIRE_CACHE:-1}" = 1 ] && [ -z "${ZERO_AR_DATE-}" ] || return 1
    c_path=$(command -v "$1") || return 1
    case $(uname -s) in
        Darwin)
            cache_setup
            [ -n "$cache" ] || return 1
            stamp="$stamp $(/usr/bin/stat -Lf '%z %Fm %i' "$c_path")" || return 1 ;;
        Linux)
            cache=$root/.fire-build/cache
            [ -d "$cache" ] || (umask 077; mkdir "$cache") 2>/dev/null || return 1
            [ ! -L "$cache" ] && [ "$(stat -c %u:%a "$cache" 2>/dev/null)" = "$(id -u):700" ] || return 1
            # An upgrade replaces the compiler, the C library's headers or Z3.
            solver=$(cache_solver Linux "$compiler") || return 1
            stamp=$(stat -Lc '%n %s %Y %i' "$c_path" /usr/include/features.h "$root"/.fire-build/libz3.* /usr/lib/*/libz3.so /usr/local/lib/libz3.so 2>/dev/null) || : ;;
        *) return 1 ;;
    esac
    words=
    while [ "$1" != -- ]; do words="$words$1 "; shift; done
    shift
    if [ -n "$solver" ]; then set -- "$@" "$solver"; fi
    files=$(library_digest "$compiler" "$root/bootstrap/build-cache.sh" "$@") || return 1
    library=$(printf '%s\n' "$words" "$files" "$stamp" "${CPATH-}" "${C_INCLUDE_PATH-}" "${LIBRARY_PATH-}" "${COMPILER_PATH-}" "${GCC_EXEC_PREFIX-}" "${MACOSX_DEPLOYMENT_TARGET-}" | library_digest) || return 1
    library=$cache/${library%% *}-library.a
}

# Copy first, then check the exact bytes the linker will see.
library_restore() {
    [ -n "$library" ] && [ -f "$library" ] && [ -f "$library.sha256" ] && cp "$library" "$1" &&
        [ "$(library_digest < "$1")" = "$(cat "$library.sha256")" ]
}

library_save() {
    [ -n "$library" ] || return 0
    fresh=$(mktemp -d "$cache/new.XXXXXXXX") || return 0
    cp "$1" "$fresh/a" && library_digest < "$fresh/a" > "$fresh/sum" &&
        mv -f "$fresh/a" "$library" && mv -f "$fresh/sum" "$library.sha256" || :
    rm -rf "$fresh"
}
