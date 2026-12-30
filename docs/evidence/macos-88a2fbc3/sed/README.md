# GNU sed compatibility · 88a2fbc3

[Main commit](https://github.com/justrach/firelang/commit/88a2fbc3a0bd90c473ee016c48ea594e12a46786) · [Capture fix](https://github.com/justrach/firelang/commit/cf20f6c750bde63801925deb362a60cf942d6627) · [Platform workflow](https://github.com/justrach/firelang/actions/runs/52702270265) · [Example](https://github.com/justrach/firelang/blob/88a2fbc3a0bd90c473ee016c48ea594e12a46786/examples/tools/fsed.md#choose-a-dialect)

We fixed an unwanted edit to `us-node/us-cache` when the second copy of a repeated region prefix was empty. GNU mode also keeps an intermediate copy available to a backreference after mandatory copies. On `baaba`, the outer group in `((a|b|){2,4}b?b)*\2$` must capture `baab`, including the opening `b`.

| Platform | Reference | Passed |
| --- | --- | ---: |
| macOS 26 ARM64 | [xPack GNU sed 4.9](xpack.log) | 814/814 |
| macOS 26 ARM64 | [Apple sed](apple.log) | 576/576 |
| Linux ARM64 | [xPack GNU and system GNU sed](linux-arm64.txt) | 813/813 each |
| Linux x64 | [GNU sed](guests.txt) | 813/813 |
| Windows x64 | [Smoke tests](guests.txt) | 13/13 |

On the M3 Ultra the full audit passed 121 checks. All six tools compiled for seven targets. Three mutations of the new exit rule were rejected. The checked source uses [external OS calls](fsed.axioms). See the [hashes](sha256.txt), [symbols](fsed.nm) and [libraries](fsed.libraries).

The development suite still has 336 differences among 7,337 cases, down from 350. The focused checks do not establish full GNU compatibility. Nested captures, earlier empty alternatives and resource limits remain relevant. Windows rejects in-place edits and shell commands.

## One-worker performance

The [first macOS attempt](https://github.com/justrach/firelang/actions/runs/52699477265) skipped its launch after ten busy opening windows. The new workflow extracts the same public corpus into a private macOS temporary directory. The command arguments, ten-window limit and preflight and postflight requirements are unchanged.

The [output and exit checks](output.json) passed for all seven public inputs against each reference. The opening CPU check passed at 91% minimum and 97% median idle. The closing CPU check failed at 80% minimum and 93.5% median idle. All timings are excluded.

[CPU log](idle.jsonl) · [Corpus manifest](manifest.json)
