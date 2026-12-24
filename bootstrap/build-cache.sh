# shellcheck shell=sh
# The caller supplies the build paths. Darwin's /bin/sh sets UID and HOSTTYPE.
# shellcheck disable=SC2154,SC3028
# Sourced by firec and link.sh on macOS. Keep all cache state beside the
# trusted compiler, never in an arbitrary project. A read-only kit still works.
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
    [ "${CPATH:-/usr/local/include}" = /usr/local/include ] && [ "${LIBRARY_PATH:-/usr/local/lib}" = /usr/local/lib ] || return 0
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
    for solver in "$root/.fire-build/libz3.dylib" /opt/homebrew/opt/z3/lib/libz3.dylib /usr/local/opt/z3/lib/libz3.dylib; do
        if [ -f "$solver" ]; then set -- "$@" "$solver"; fi
    done
    stamp=$(exec /usr/bin/stat -Lf '%z:%u:%Lp:%i:%Fm:%Fc' "$@" 2>/dev/null) || return 0
    # The largest source, with 64 KiB for the library behind it.
    [ "${stamp%%:*}" -le 1114112 ] || return 0
    # Omit the input and cache directory timestamps (the latter changes
    # on every write). Only an owner-private directory can supply objects.
    nl='
'
    stamp=${stamp#*"$nl"}
    case ${stamp#*:} in "${UID-}:700:"*) ;; *) return 0 ;; esac
    stamp=$developer$nl${stamp#*"$nl"}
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
    receipt=$cache/$digest-$profile-$optimization.ok
    actual="$hashes
$stamp
${HOSTTYPE-}:${MACOSX_DEPLOYMENT_TARGET-}:${CPATH-}:${LIBRARY_PATH-}"
}

cache_hit() {
    [ -f "$out" ] && [ -x "$out" ] || return 1
    cache_receipt "$input" "$out" || return 1
    [ -f "$receipt" ] && [ ! -L "$receipt" ] || return 1
    # Darwin's sh reads a file directly, without spawning cat.
    # shellcheck disable=SC3034
    expected=$(< "$receipt")
    previous=${expected#*"$nl"}
    [ "$actual" = "$previous" ]
}

cache_publish() {
    printf '%s\n' "$object_hash" "$actual" > "$work/receipt" && mv -f "$work/receipt" "$receipt"
}

# An edit always runs the checker. If only the source hash changed, keep
# the linked executable, but only after matching the new object as well.
cache_link_hit() {
    [ -n "${previous-}" ] && [ -f "$out" ] && [ -x "$out" ] && [ ! -L "$out" ] || return 1
    cache_receipt "$work/source.fire" "$out" "$work/main.o" || return 1
    [ "$object_hash" = "${expected%%"$nl"*}" ] && [ "${actual#*"$nl"}" = "${previous#*"$nl"}" ] || return 1
    cache_publish
}

cache_save() {
    [ ! -f "$work/external" ] || return 1
    cache_receipt "$work/source.fire" "$work/program" "$work/main.o" || return 1
    cache_publish
}
