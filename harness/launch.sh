#!/bin/sh
# Build the trusted driver with our self-hosted compiler. No prompt or model
# output is ever part of the source passed to --system.
set -eu
root=$(CDPATH='' cd "$(dirname "$0")/.." && pwd)
bin="$root/.fire-build/code"
export FIRE_CODE_BASE="$root" FIRE_CODE_TOOLS="$root/.fire-build/tools"
if [ -x "$root/bin/code" ] && [ -f "$root/SHA256SUMS" ]; then
    bin="$root/bin/code"
    export FIRE_CODE_TOOLS="$root/bin"
fi
# Use the same trusted supervisor on macOS versions with and without timeout.
export FIRE_CODE_DEADLINE="${bin%/*}/fire-deadline"
if [ "$bin" = "$root/.fire-build/code" ] && { [ ! -x "$FIRE_CODE_DEADLINE" ] || [ "$root/runtime/deadline.c" -nt "$FIRE_CODE_DEADLINE" ]; }; then
    tmp=$(mktemp -d "$root/.fire-build/deadline.XXXXXX")
    trap 'rm -rf "$tmp"' EXIT
    /usr/bin/xcrun --sdk macosx clang -arch arm64 -std=c11 -Os -Wall -Wextra -Werror \
        "$root/runtime/deadline.c" -o "$tmp/fire-deadline"
    mv -f "$tmp/fire-deadline" "$FIRE_CODE_DEADLINE"
    rmdir "$tmp"
    trap - EXIT
fi
# Device sign-in is explicit and separate from inference. No browser launch.
if [ "${1:-}" = login ] && [ "${2:-}" = chatgpt ]; then
    if [ "$#" -ne 2 ]; then
        echo 'Usage: fire code login chatgpt' >&2; exit 2
    fi
    command -v codex >/dev/null || { echo 'Install the OpenAI Codex CLI for device sign-in.' >&2; exit 2; }
    exec codex login --device-auth -c 'cli_auth_credentials_store="file"'
fi
if [ "${1:-}" = lab ]; then
    shift
    exec python3 -I -B "$root/harness/lab/lab.py" "$@"
fi
for source in "$root"/harness/*.fire "$root/runtime/cache.c" "$root/runtime/http.c" "$root/runtime/chatgpt.c" "$root/runtime/websocket.m" "$root/.fire-build/firec" "$0"; do
    [ "$bin" = "$root/.fire-build/code" ] || break
    if [ ! -x "$bin" ] || [ "$source" -nt "$bin" ]; then
        pkg-config --exists libcjson || { echo 'Code Mode needs cJSON (brew install cjson)' >&2; exit 1; }
        tmp=$(mktemp -d "$root/.fire-build/code.XXXXXX")
        trap 'rm -rf "$tmp"' EXIT
        trap 'exit 1' INT TERM HUP
        # Keep the combined bootstrap input under 256 KiB without stripping inline text.
        LC_ALL=C sed '/^[[:blank:]]*--/d' "$root"/harness/*.fire > "$tmp/code.fire"
        "$root/.fire-build/firec" --system < "$tmp/code.fire" > "$tmp/code.o"
        sdk=$(/usr/bin/xcrun --sdk macosx --show-sdk-path)
        version=$(/usr/bin/xcrun --sdk macosx --show-sdk-version)
        host=$(/usr/bin/sw_vers -productVersion)
        /usr/bin/xcrun --sdk macosx clang -arch arm64 -std=c11 -Os -Wall -Wextra -Werror \
            -c "$root/runtime/http.c" -o "$tmp/http.o"
        /usr/bin/xcrun --sdk macosx clang -arch arm64 -std=c11 -Os -Wall -Wextra -Werror \
            -c "$root/runtime/cache.c" -o "$tmp/cache.o"
        /usr/bin/xcrun --sdk macosx clang -arch arm64 -std=c11 -Os -Wall -Wextra -Werror \
            $(pkg-config --cflags libcjson) -c "$root/runtime/chatgpt.c" -o "$tmp/chatgpt.o"
        /usr/bin/xcrun --sdk macosx clang -arch arm64 -fobjc-arc -fblocks -Os -Wall -Wextra -Werror \
            -c "$root/runtime/websocket.m" -o "$tmp/websocket.o"
        /usr/bin/ld -arch arm64 -platform_version macos "${host%%.*}.0" "$version" \
            -syslibroot "$sdk" "$tmp/code.o" "$tmp/http.o" "$tmp/chatgpt.o" "$tmp/cache.o" "$tmp/websocket.o" -o "$tmp/code" -lSystem -lcurl -framework Foundation -lobjc \
            "$(pkg-config --variable=libdir libcjson)/libcjson.a"
        mv -f "$tmp/code" "$bin"
        rm -rf "$tmp"
        trap - EXIT INT TERM HUP
        break
    fi
done
build_tools() {
    [ "$bin" = "$root/.fire-build/code" ] || return 0
    for tool in fgrep ffd fdu fjq fawk fsed fnav; do
        file=$FIRE_CODE_TOOLS/$tool
        for src in "$root"/examples/tools/*.fire "$root"/examples/tools/pure/*.fire "$root"/examples/tools/nav/*.fire "$root"/harness/base.fire "$root"/.fire-build/firec "$root"/examples/tools/build.sh; do
            if [ ! -x "$file" ] || [ "$src" -nt "$file" ]; then
                /bin/sh "$root/examples/tools/build.sh" >&2
                return
            fi
        done
    done
}
unset FIRE_CODE_MODE FIRE_CODE_PROVIDER FIRE_CODE_HTTP FIRE_CODE_STREAM FIRE_CODE_WS FIRE_WS_LANE FIRE_WS_FORK
case ${1:-} in
    package)
        [ "$bin" = "$root/.fire-build/code" ] || { echo 'Package from the source checkout.' >&2; exit 2; }
        build_tools
        shift
        exec /bin/sh "$root/tools/package_code.sh" "$@" ;;
    eval)
        shift
        exec python3 -I -B "$root/bench/eval_providers.py" "$root/firec" "$@" ;;
    login|--eval|--script) exec "$bin" "$@" ;;
    tool|climb|--local) build_tools; exec "$bin" "$@" ;;
esac
# No repository-supplied context path. The offline demo and help need no files.
unset FIRE_CONTEXT_DIR FIRE_CONTINUE FIRE_CODE_JSON FIRE_CODE_SWARM FIRE_SWARM_PLAN FIRE_SWARM_TRACE FIRE_SWARM_EDITS FIRE_CODE_LIMIT FIRE_CODE_TOOL_LIMIT FIRE_CODE_PREVIEW
profile=
acp=
case ${1:-} in
    acp|--acp) acp=1; export FIRE_CODE_JSON=1 FIRE_CODE_MODE=plan; shift ;;
    base|normal) profile=$1; shift ;;
esac
if [ -z "$acp" ] && [ "$#" -eq 1 ] && [ "$1" = --demo ]; then cd "$root"; exec "$bin" "$@"; fi
if [ -z "$acp" ] && [ "$#" -eq 1 ] && [ "$1" = --demo-tools ]; then
    cd "$root"
    build_tools
    exec "$bin" "$@"
fi
if [ "$#" -eq 1 ] && { [ "$1" = --help ] || [ "$1" = --providers ]; }; then exec "$bin" "$@"; fi
if [ "${1:-}" = --models ]; then exec "$bin" "$@"; fi
selected_model=
yolo=
continuing=
while [ "$#" -gt 0 ]; do
    case "$1" in
        --base|--normal)
            [ -z "$profile" ] || { echo 'Fire Code: choose one profile, base or normal.' >&2; exit 2; }
            profile=${1#--}; shift ;;
        --plan|--build) export FIRE_CODE_MODE=${1#--}; shift ;;
        --yolo) yolo=1; shift ;;
        -c|--continue) continuing=1; shift ;;
        --json) export FIRE_CODE_JSON=1; shift; continue ;;
        --stream) export FIRE_CODE_STREAM=1; shift ;;
        --no-stream) export FIRE_CODE_STREAM=0; shift ;;
        --ws|--websocket) export FIRE_CODE_WS=1 FIRE_CODE_STREAM=1; shift ;;
        --stream-id)
            [ -n "${2:-}" ] || { echo 'Fire Code: --stream-id needs a name.' >&2; exit 2; }
            export FIRE_WS_LANE="$2"; shift 2 ;;
        --ws-fork) export FIRE_WS_FORK=1; shift ;;
        --swarm-trace) export FIRE_SWARM_TRACE=1; shift ;;
        --swarm-edit)
            # Literal paths only. Colons delimit entries; no shell expansion.
            case ${2:-} in ''|/*|.*|*/.*|*//*|*/|*[!a-zA-Z0-9_./-]*)
                echo '--swarm-edit needs one visible relative file path.' >&2; exit 2 ;;
            esac
            [ "${#2}" -lt 1024 ] || { echo 'Swarm path too long.' >&2; exit 2; }
            export FIRE_SWARM_EDITS="${FIRE_SWARM_EDITS:-}$2:"; shift 2 ;;
        --swarm-plan)
            [ -n "${2:-}" ] && [ -z "${FIRE_SWARM_PLAN:-}" ] || { echo 'Use one --swarm-plan PATH.' >&2; exit 2; }
            export FIRE_SWARM_PLAN="$2"; shift 2 ;;
        --preview)
            [ -z "${FIRE_CODE_PREVIEW:-}" ] && [ -n "${2:-}" ] || { echo 'Use --preview balanced, tuned or one policy ID.' >&2; exit 2; }
            if [ "$2" = balanced ]; then
                FIRE_CODE_PREVIEW=44444444
            elif [ "$2" = tuned ]; then
                # Reviewed seed-42 split: favor the diagnostic end on failed commands.
                FIRE_CODE_PREVIEW=44441174
            else
                FIRE_CODE_PREVIEW=$(python3 -I -B "$root/harness/lab/lab.py" table "$2") || exit 2
            fi
            case "$FIRE_CODE_PREVIEW" in
                [1-7][1-7][1-7][1-7][1-7][1-7][1-7][1-7]) export FIRE_CODE_PREVIEW ;;
                *) echo 'Invalid preview table.' >&2; exit 2 ;;
            esac
            shift 2 ;;
        --http2|--http1.1)
            [ -z "${FIRE_CODE_HTTP:-}" ] || { echo 'Choose one HTTP version.' >&2; exit 2; }
            export FIRE_CODE_HTTP=${1#--http}; shift ;;
        --provider|--model|--swarm|--max-model-calls|--max-run-tool-calls)
            [ -n "${2:-}" ] || { echo "Fire Code: $1 needs a value" >&2; exit 2; }
            case "$1" in
                --provider) export FIRE_CODE_PROVIDER="$2" ;;
                --model) selected_model=$2 ;;
                --swarm) export FIRE_CODE_SWARM="$2" ;;
                --max-model-calls) export FIRE_CODE_LIMIT="$2" ;;
                --max-run-tool-calls) export FIRE_CODE_TOOL_LIMIT="$2" ;;
            esac
            shift 2 ;;
        *) break ;;
    esac
done
if [ -n "${FIRE_CODE_WS:-}" ] && [ "${FIRE_CODE_STREAM:-}" = 0 ]; then
    echo 'Fire Code: --ws requires streaming.' >&2; exit 2
fi
if [ -n "${FIRE_SWARM_EDITS:-}" ] && { [ "${FIRE_CODE_SWARM:-}" != auto ] || [ "${FIRE_CODE_MODE:-}" = plan ]; }; then
    echo '--swarm-edit requires --swarm auto in Normal build mode.' >&2; exit 2
fi
if [ -n "${FIRE_SWARM_PLAN:-}" ] && [ -n "${FIRE_CODE_SWARM:-}${FIRE_WS_FORK:-}" ]; then
    echo 'Use --swarm-plan instead of --swarm or --ws-fork.' >&2; exit 2
fi
if [ -n "${FIRE_WS_LANE:-}${FIRE_WS_FORK:-}" ] && [ -z "${FIRE_CODE_WS:-}" ]; then
    echo 'Fire Code: --stream-id and --ws-fork require --ws.' >&2; exit 2
fi
if [ -n "${FIRE_CODE_WS:-}" ] && [ -n "${FIRE_CODE_HTTP:-}" ]; then
    echo 'Fire Code: choose --ws or an explicit HTTP version, not both.' >&2
    exit 2
fi
# Normalize provider/model once, before computing a continuation key. With
# an explicit provider the model is opaque (some IDs contain slashes).
if [ -n "$selected_model" ]; then
    if [ -z "${FIRE_CODE_PROVIDER:-}" ]; then
        case $selected_model in
            ?*/?*) export FIRE_CODE_PROVIDER="${selected_model%%/*}"; selected_model=${selected_model#*/} ;;
            */*) echo 'Use --model provider/model or --provider ID --model MODEL.' >&2; exit 2 ;;
            *) export FIRE_CODE_PROVIDER=codegraff ;;
        esac
    fi
    export FIRE_MODEL="$selected_model"
elif [ -z "${FIRE_CODE_PROVIDER:-}" ]; then
    case ${FIRE_MODEL:-} in
        codegraff/) echo 'Set FIRE_MODEL=codegraff/MODEL.' >&2; exit 2 ;;
        codegraff/*) export FIRE_CODE_PROVIDER=codegraff FIRE_MODEL="${FIRE_MODEL#*/}" ;;
        chatgpt-new/*|chatgpt/*) export FIRE_CODE_PROVIDER=chatgpt FIRE_MODEL="${FIRE_MODEL#*/}" ;;
        '') if [ -z "${FIRE_API_URL:-}" ]; then export FIRE_CODE_PROVIDER=codegraff; fi ;;
        graff/*) echo 'Retired route. Set FIRE_MODEL=chatgpt-new/MODEL or choose --provider.' >&2; exit 2 ;;
    esac
fi
if [ "${FIRE_CODE_PROVIDER:-}" = codegraff ]; then
    [ -z "${FIRE_API_URL:-}" ] || { echo 'CodeGraff uses a fixed endpoint. Unset FIRE_API_URL.' >&2; exit 2; }
    export FIRE_MODEL="${FIRE_MODEL:-mimo-v2.6-pro}"
fi
if [ "${FIRE_CODE_PROVIDER:-}" = chatgpt-new ]; then export FIRE_CODE_PROVIDER=chatgpt; fi
if [ "${FIRE_CODE_PROVIDER:-}" = chatgpt ] && [ -n "${FIRE_API_URL:-}" ]; then
    echo 'ChatGPT uses a fixed endpoint. Unset FIRE_API_URL.' >&2; exit 2
fi
case ${1:-} in --demo|--demo-tools|--local|tool|climb|package) echo 'Use local operations alone.' >&2; exit 2 ;; esac
# Pass authorization only in argv. Never inherit it from the environment
# or write it to a continuation slot.
if [ -n "$yolo" ]; then
    if [ -n "${FIRE_CODE_JSON:-}${FIRE_CODE_PREVIEW:-}" ] || [ "${FIRE_CODE_MODE:-}" = plan ] || [ "${1:-}" = --allow-shell ]; then
        echo 'Fire Code: --yolo cannot be combined with --plan, --json, --preview or --allow-shell.' >&2; exit 2
    fi
    set -- --yolo "$@"
fi
if [ "${FIRE_CODE_JSON:-}" = 1 ] && [ "$#" != 0 ]; then
    echo 'Fire Code: --json reads JSON lines from stdin, not prompt arguments' >&2; exit 2
fi
if [ -n "${FIRE_CODE_MODE:-}" ]; then
    [ "$profile" != base ] || { echo 'Fire Code: --plan and --build require normal.' >&2; exit 2; }
    profile=normal
fi
profile=${profile:-${FIRE_CODE_PROFILE:-normal}}
case $profile in
    normal) export FIRE_CODE_MODE=${FIRE_CODE_MODE:-build}; build_tools ;;
    base) export FIRE_CODE_MODE=base ;;
    *) echo 'Fire Code: FIRE_CODE_PROFILE must be base or normal.' >&2; exit 2 ;;
esac
export FIRE_CODE_PROFILE=$profile
if [ -n "$acp" ]; then
    if [ "$FIRE_CODE_MODE" != plan ] || [ -n "$continuing${FIRE_CODE_SWARM:-}${FIRE_SWARM_PLAN:-}${FIRE_CODE_PREVIEW:-}" ]; then
        echo 'ACP requires Plan mode with private sessions, no swarm or preview.' >&2; exit 2
    fi
    if [ "$bin" = "$root/.fire-build/code" ]; then
        adapter=$root/.fire-build/fire-acp
        for src in "$root"/harness/acp/*.go; do
            if [ ! -x "$adapter" ] || [ "$src" -nt "$adapter" ]; then
                (cd "$root" && CGO_ENABLED=0 GOWORK=off go build -trimpath -ldflags='-s -w' -o "$adapter" harness/acp/*.go)
                break
            fi
        done
    else
        adapter=$root/bin/fire-acp
    fi
    exec "$adapter" "$bin" "$(cat "$root/VERSION")"
fi
# Ask the terminal, not the project, for the initial prose width. stty
# can fail on a pseudo-terminal that has no configured window size.
if [ -t 0 ] && [ -t 1 ] && [ -t 2 ] && [ -z "${FIRE_CODE_JSON:-}" ]; then
    size=$(/bin/stty size 2>/dev/null || :)
    export FIRE_CODE_COLUMNS="${size##* }"
fi
if [ -n "$continuing" ]; then
    # Separate Base from existing Normal sessions. Never hash credentials.
    case ${HOME:-} in /*) ;; *) echo 'Fire Code: -c requires an absolute HOME' >&2; exit 2 ;; esac
    workspace=$(pwd -P && printf .)
    key=$({
        printf '%s\0%s\0%s\0' "$workspace" "${FIRE_MODEL:-}" "${FIRE_API_URL:-}"
        if [ -n "${FIRE_CODE_PROVIDER:-}" ]; then
            printf '%s\0' "$FIRE_CODE_PROVIDER"
        fi
        if [ "$profile" = base ]; then printf 'profile:base\0'; fi
    } | /usr/bin/shasum -a 256)
    key=${key%% *}
    [ "${#key}" = 64 ] || exit 2
    base=$HOME/.fire-code
    for dir in "$base" "$base/$key"; do
        if [ ! -d "$dir" ]; then /bin/mkdir -m 700 "$dir"; fi
        if [ -L "$dir" ] || [ "$(/usr/bin/stat -f '%u:%Lp' "$dir")" != "$(/usr/bin/id -u):700" ]; then
            echo 'Fire Code: continuation needs private, owned directories' >&2; exit 2
        fi
    done
    case ${1:-} in ''|-p|--allow-shell|--yolo) ;; *) echo 'Use -c with a live session only' >&2; exit 2 ;; esac
    export FIRE_CONTEXT_DIR="$dir" FIRE_CONTINUE=1
    exec "$bin" "$@"
fi
FIRE_CONTEXT_DIR=$(/usr/bin/mktemp -d /tmp/fire-code.XXXXXXXX)
export FIRE_CONTEXT_DIR
trap 'rm -f "$FIRE_CONTEXT_DIR/transcript.json"; rmdir "$FIRE_CONTEXT_DIR" 2>/dev/null || :' EXIT
trap 'exit 1' INT TERM HUP
"$bin" "$@"
