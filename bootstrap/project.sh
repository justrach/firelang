# Project-only helpers sourced by firec, which owns the shared driver variables.
# shellcheck shell=sh disable=SC2034,SC2154
export LC_ALL=C

safe_path() {
    # Check each component before creating directories or replacing files.
    while [ -n "$1" ]; do
        if [ -L "$1" ]; then
            # The system temporary directories on macOS are aliases.
            case $1 in /tmp|/var) [ "$1" -ef "/private$1" ] && return ;; esac
            fail "refusing symbolic link: $1"
        fi
        case $1 in */*) set -- "${1%/*}" ;; *) break ;; esac
    done
}
valid_name() {
    case $1 in ''|-*|*[!a-zA-Z0-9_-]*) return 1 ;; esac
}
project_worktree() {
    command -v git >/dev/null || fail 'worktree requires Git'
    [ -z "${GIT_DIR-}${GIT_WORK_TREE-}${GIT_COMMON_DIR-}${GIT_INDEX_FILE-}" ] || fail 'unset Git path overrides before using worktree'
    case ${1:-} in
        list)
            [ $# -eq 1 ] || { [ $# -eq 2 ] && [ "$2" = --porcelain ]; } || usage
            git worktree "$@" ;;
        add)
            [ $# -eq 2 ] || usage
            valid_name "$2" || usage
            top=$(git rev-parse --show-toplevel) || fail 'worktree add requires a Git checkout'
            [ "$top" -ef . ] || fail 'run worktree add from the checkout root'
            tree=$top-$2
            [ ! -e "$tree" ] && [ ! -L "$tree" ] || fail "already exists: $tree"
            git worktree add -q -b "agent/$2" -- "$tree" HEAD
            printf '%s\n' "$tree" ;;
        *) usage ;;
    esac
}
init_project() {
    case $1 in ''|-*) usage ;; esac
    safe_path "$1"
    dir=$1
    while [ "${dir%/}" != "$dir" ]; do dir=${dir%/}; done
    name=${dir##*/}
    if [ "$name" = . ]; then name=${PWD##*/}; valid_name "$name" || name=app; fi
    valid_name "$name" || fail 'invalid project name (use letters, digits, _ or -)'
    for sub in src tests; do
        safe_path "$dir/$sub"
        [ ! -e "$dir/$sub" ] || [ -d "$dir/$sub" ] || fail "not a directory: $dir/$sub"
    done
    set -- fire.toml src/main.fire tests/main.fire
    if [ "$action" = ainit ]; then set -- "$@" AGENTS.md; fi
    for file do
        [ ! -e "$dir/$file" ] && [ ! -L "$dir/$file" ] || fail "already exists: $dir/$file"
    done
    mkdir -p "$dir/src" "$dir/tests"
    set -C
    printf '[package]\nname = "%s"\nversion = "0.1.0"\nedition = "2026"\n' "$name" > "$dir/fire.toml"
    cat "$root/std/new/main.fire" > "$dir/src/main.fire"
    cat "$root/std/new/test.fire" > "$dir/tests/main.fire"
    if [ ! -e "$dir/.gitignore" ] && [ ! -L "$dir/.gitignore" ]; then
        printf '/target/\n' > "$dir/.gitignore"
    fi
    if [ "$action" = ainit ]; then
        cat "$root/std/new/AGENTS.md" "$root/std/guide.md" > "$dir/AGENTS.md"
    fi
    printf 'created %s in %s\n' "$name" "$dir"
}

read_manifest() {
    safe_path fire.toml
    [ -f fire.toml ] || fail 'no fire.toml here; pass a file or run fire init'
    # Deliberately small TOML subset. Return just two validated fields, not flags.
    metadata=$(exec awk '
        function invalid(reason) { print "fire.toml: " reason; bad=1; exit 2 }
        {
            sub(/#.*/, ""); sub(/^[ \t]+/, ""); sub(/[ \t\r]+$/, "")
            if ($0 == "") next
            if (/^\[[ \t]*(package|profile\.release)[ \t]*\]$/) {
                section=$0; gsub(/[][ \t]/, "", section)
                if (seen[section]++) invalid("duplicate table")
                next
            }
            if (!section || !/^[a-z]+[ \t]*=/) invalid("unsupported entry on line " NR)
            key=$0; sub(/[ \t]*=.*/, "", key); sub(/^[^=]*=[ \t]*/, "")
            if (seen[section,key]++) invalid("duplicate " key)
            if (section == "profile.release" && key == "proofs") {
                if ($0 != "true") invalid("proofs must be true")
                next
            }
            if (!/^"[^"]*"$/) invalid("expected a quoted string for " key)
            value=substr($0, 2, length($0)-2)
            if (section == "package" && key == "name") name=value
            else if (section == "package" && (key == "version" || key == "edition")) next
            else if (section == "profile.release" && key == "optimize") {
                if (value == "speed") mode="fast"
                else if (value == "size") mode="small"
                else invalid("optimize must be speed or size")
            } else invalid("unsupported key " key)
        }
        END { if (!bad) print name ":" mode }
    ' < fire.toml) || fail "$metadata"
    name=${metadata%:*}
    valid_name "$name" || fail 'fire.toml: invalid or missing package name'
    if [ "$profile" = release ] && [ -n "${metadata##*:}" ]; then optimization=${metadata##*:}; fi
}

project_inputs() {
    project=no
    if [ -z "$input" ]; then
        project=yes
        read_manifest
        input=src/main.fire
    fi
    safe_path "$input"
    [ -f "$input" ] || fail "not a regular file: $input"
    if [ "$action" = build ]; then
        if [ -z "$out" ]; then
            dir=target/${target:+$target/}$profile
            safe_path "$dir"
            [ -d "$dir" ] || mkdir -p "$dir"
            out=$dir/$name
        else
            safe_path "$out"
            [ ! "$out" -ef fire.toml ] || fail 'invalid output path'
        fi
    fi
}

format_file() {
    # BSD awk silently truncates a record at a NUL; never rewrite binary data.
    tr -d '\000' < "$1" > "$work/text"
    cmp -s "$1" "$work/text" || fail "not a readable text file: $1"
    awk '{ sub(/\r$/, ""); gsub(/[ \t]*\r/, "\n"); sub(/[ \t]+$/, ""); print }
         END { if (!NR) print "" }' < "$work/text" > "$work/formatted"
    if cmp -s "$1" "$work/formatted"; then return; else [ "$?" = 1 ] || fail "cannot compare $1"; fi
    if [ "$fmt_check" = yes ]; then
        printf 'needs formatting: %s\n' "$1" >&2
        result=1
    else
        cp -p "$1" "$work/updated"
        cat "$work/formatted" > "$work/updated"
        mv -f "$work/updated" "$1"
        printf 'formatted %s\n' "$1"
    fi
}

test_file() {
    source=$work/test.fire
    if [ "$1" = "$input" ]; then add_std "$input" "$source"
    else
        # An error behind the program belongs to the test file.
        second=$1 first=$(($(wc -l < "$input") + 1))
        { cat "$input"; printf '\n'; cat "$1"; } > "$work/both.fire"
        add_std "$work/both.fire" "$source"
    fi
    printf 'testing %s\n' "${second:-$original_input}"
    # Ordinary compilation proves the program too. Only run the main examples
    # again if the additional test file contributes an example of its own.
    examples=$(awk '{ gsub(/\r/, "\n"); gsub(/"[^"\n]*"/, ""); gsub(/--[^\n]*/, "")
                      if (/#eval/) { print 1; exit } }' < "$1")
    if [ -n "$examples" ]; then
        native_program "$source" program
        # The examples must never write to the JSON cache statistics pipe.
        if [ "${FIRE_INTERNAL_CHECK_STATS-}" = 3 ]; then "$work/program" 3>&-
        else "$work/program"; fi
    else
        compile "$source" "$compiler" --check
    fi
    second='' first=''
}
project_files() {
    set -- "$input"
    if [ "$project" = yes ]; then
        safe_path tests
        [ ! -e tests ] || [ -d tests ] || fail 'not a directory: tests'
        for file in tests/*.fire; do
            safe_path "$file"
            [ -e "$file" ] || continue
            [ -f "$file" ] || fail "not a regular file: $file"
            set -- "$@" "$file"
        done
    fi
    new_work "${TMPDIR:-/tmp}"
    result=0
    for file do
        if [ "$action" = test ]; then test_file "$file"; else format_file "$file"; fi
    done
    if [ "$action" = test ]; then echo 'tests passed'; fi
    exit "$result"
}

doctor() {
    printf 'native compiler: %s (requires Z3)\n' "$compiler"
    for tool in cc ld nm pkg-config zig python3; do
        printf '%s: %s\n' "$tool" "$(command -v "$tool" || echo 'not found')"
    done
    if pkg-config --exists gmp 2>/dev/null; then echo 'GMP: found via pkg-config'
    else echo 'GMP: not detected via pkg-config'; fi
    echo 'Optional: Zig for cross-linking, GMP for nat, Python for portable tools.'
    ensure_compiler
    new_work "${TMPDIR:-/tmp}"
    printf '%s\n' 'def main() : u64 := 42' '#eval main()' 'theorem answer() : main() = 42 := by decide' > "$work/probe.fire"
    "$compiler" --check < "$work/probe.fire"
    echo 'proof check: ok'
    native_program "$work/probe.fire" program
    answer=$("$work/program")
    [ "$answer" = 'main() = 42' ] || fail 'unexpected result running native program'
    echo 'native build and run: ok'
}

json_report() {
    # Run the normal driver with errexit intact, capturing bootstrap and linker
    # diagnostics as well. Neither shell expansion nor awk interprets the text.
    for arg do shift; [ "$arg" = --json ] || set -- "$@" "$arg"; done
    status=0
    message=$(/bin/sh "$root/firec" "$action" "$@" 2>&1) || status=$?
    if [ "$status" = 0 ]; then ok=true; key=output
    else ok=false; key=diagnostic; message=${message:-"$action failed"}; fi
    # Unix paths can include invalid UTF-8 bytes. Drop those before JSON encoding.
    case $message in *[![:print:][:space:]]*)
        message=$(printf '%s' "$message" | command -p iconv -c -f UTF-8 -t UTF-8) || message="$action: non-UTF-8 output" ;;
    esac
    # shellcheck disable=SC2016 # $0 below is the awk record.
    printf '%s\n' "$message" | command -p awk -v cmd="$action" -v ok="$ok" -v key="$key" '
        BEGIN {
            printf "{\"command\":\"%s\",\"ok\":%s,\"%s\":\"", cmd, ok, key
            for (i=1; i<32; ++i) escape[sprintf("%c",i)]=sprintf("\\u%04x",i)
            escape["\""]="\\\""; escape["\\"]="\\\\"
        }
        NR>1 { printf "\\n" }
        { for (i=1; i<=length; ++i) { c=substr($0,i,1); printf "%s", (c in escape ? escape[c] : c) } }
        END { print "\"}" }
    '
    exit "$status"
}
