# Adds help to an error of the compiler: awk -f help.awk help.txt builtins.txt PROGRAM, with the byte offset
# and the message in the environment (at, said). driver.ps1 has the same rules for Windows.
FNR == 1 { file++ }
file == 1 {
    if (/^#/) next
    if (/^[?=] /) {
        if (!open) { blocks++; open = 1 }
        kind[blocks] = substr($0, 1, 1); keys[blocks] = keys[blocks] "\n" substr($0, 3)
    } else if ($0 != "") { text[blocks] = text[blocks] "\n  " $0; open = 0 }
    next
}
file == 2 {
    if (!/^#/ && match($0, /^[A-Za-z][A-Za-z0-9.]*\(/)) {
        line = $0; sub(/ -- .*/, "", line)
        add(substr($0, 1, RLENGTH - 1), line)
    }
    next
}
{
    if ($0 == "#std") library = 1
    program = program $0 "\n"
    line = $0
    if (match(line, /^[ \t]*(partial )?def [A-Za-z_][A-Za-z0-9_.]*\(/)) {
        name = substr(line, 1, RLENGTH - 1); sub(/.*def /, "", name)
        head = line; sub(/^[ \t]*(partial )?def /, "", head)
        if (head ~ / :=/) sub(/ :=.*/, "", head)
        if (library) { sub(/^std\./, "", name); sub(/^std\./, "", head); sub(/ requires .*/, "", head) }
        if (name !~ /_$/) add(name, head)
    }
    if (!library) variables(line)
}
function add(name, head) { if (!(name in sign)) order[++names] = name; sign[name] = head }
function variables(s) {
    while (match(s, /[A-Za-z_][A-Za-z0-9_]*[ \t]*:|(for|let)[ \t]+[A-Za-z_][A-Za-z0-9_]*/)) {
        name = substr(s, RSTART, RLENGTH); sub(/[ \t]*:$/, "", name); sub(/^(for|let)[ \t]+/, "", name)
        if (!(name in bound)) { bound[name] = 1; vars[++variable] = name }
        s = substr(s, RSTART + RLENGTH)
    }
}
function plain(s) { s = tolower(s); sub(/^(std|io)\./, "", s); gsub(/_/, "", s); return s }
function least(a, b) { return a < b ? a : b }
function distance(a, b,   i, j, m, n, up, left, keep) {
    m = length(a); n = length(b)
    for (j = 0; j <= n; j++) row[j] = j
    for (i = 1; i <= m; i++) {
        left = i; up = row[0]; row[0] = i
        for (j = 1; j <= n; j++) {
            keep = row[j]
            left = least(least(left, keep) + 1, up + (substr(a, i, 1) != substr(b, j, 1)))
            up = keep; row[j] = left
        }
    }
    return row[n]
}
# The names closest to word, at most three.
function near(word, list, count,   i, d, w, c, best, most, found, out) {
    w = plain(word); most = length(w) < 3 ? 1 : int((length(w) + 1) / 3); best = most + 1
    for (i = 1; i <= count; i++) {
        c = plain(list[i]); d = distance(w, c)
        if (d > 0 && length(w) > 3 && length(c) > 3 && (index(c, w) || index(w, c))) d = 1
        if (d < best) { best = d; found = 0 }
        if (d == best && d <= most && found < 3) out[++found] = list[i]
    }
    w = ""
    for (i = 1; i <= found; i++) w = w "\n  " (out[i] in sign && list[1] == order[1] ? sign[out[i]] : out[i])
    return w
}
function block(mark, word,   i, n, k, part) {
    for (i = 1; i <= blocks; i++) if (kind[i] == mark) {
        if (mark == "=") {
            n = split(keys[i], part, /[ \n]+/)
            for (k = 1; k <= n; k++) if (part[k] != "" && plain(part[k]) == plain(word)) return text[i]
        } else {
            n = split(keys[i], part, "\n")
            for (k = 2; k <= n; k++) if (index(word, part[k])) return text[i]
        }
    }
    return ""
}
# The function whose call contains the place p.
function call(p,   depth, c, e) {
    if (match(substr(program, p + 1), /^[A-Za-z_][A-Za-z0-9_.]*[ \t]*\(/)) {
        c = substr(program, p + 1, RLENGTH); sub(/[ \t]*\($/, "", c)
        if (said !~ /^expected/) return c
    }
    for (; p > 0; p--) {
        c = substr(program, p, 1)
        if (c == ")") depth++
        else if (c == ";" && !depth) return ""
        else if (c == "(" && depth-- == 0) {
            for (e = p - 1; e > 0 && substr(program, e, 1) ~ /[A-Za-z0-9_.]/; e--) { }
            return substr(program, e + 1, p - 1 - e)
        }
    }
    return ""
}
END {
    at = ENVIRON["at"] + 0; said = ENVIRON["said"]
    if (index(said, "unknown function `")) {
        word = said; sub(/^[^`]*`/, "", word); sub(/`.*/, "", word)
        out = block("=", word)
        if (out == "") {
            out = near(word, order, names)
            if (out != "") out = "\n  Did you mean one of these?" out
            else out = "\n  `fire std` lists the functions that every program can use."
        }
    } else if (said == "unknown variable") {
        word = substr(program, at + 1, 80)
        if (match(word, /^[A-Za-z_][A-Za-z0-9_.]*/)) word = substr(word, 1, RLENGTH)
        out = block("=", word)
        if (out == "" && word in bound) out = "\n  `" word "` ends with the block or the loop in which it begins. Begin it before: let " word " := 0;"
        if (out == "") { out = near(word, vars, variable); if (out != "") out = "\n  Did you mean one of these?" out }
        if (out == "" && word in sign) out = "\n  `" word "` is a function: " sign[word]
        if (out == "") out = "\n  A name begins as a parameter or with let NAME := VALUE; and ends with its block."
    } else out = block("?", said)
    if (said ~ /inconclusive|^cannot prove (addition|subtraction|multiplication|divisor|shift|call req|slice bounds|byte|ByteBuf|(array|word slice|buffer|atomic) index)/)
        out = out "\n  Or use --checked: fire run --checked FILE. Then the program tests this place when it runs."
    if (said ~ /^expected (u64|bool|Bytes|ByteBuf|MutBytes|MutByteBuf|Buffer|View|owned|nat)|argument|call requirement|this call|unhandled|error|service/) {
        word = call(at)
        if (word in sign) out = out "\n  " sign[word]
    }
    sub(/^\n/, "", out)
    if (out != "") print "help:\n" out
}
