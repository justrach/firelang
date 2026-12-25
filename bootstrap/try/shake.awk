# Print the definitions of the compiler that "main" needs. A definition in
# bootstrap/try replaces the one with the same name. Files of bootstrap/try come first.
/^[[:blank:]]*--/ { next }
/^(partial )?def / {
    name = $0
    sub(/^(partial )?def /, "", name)
    sub(/\(.*/, "", name)
    mine = FILENAME ~ /\/try\//
    keep = !(name in text)
    if (!keep && mine) { print "duplicate definition " name > "/dev/stderr"; exit 1 }
    if (keep) order[++count] = name
}
name != "" && keep { text[name] = text[name] $0 "\n" }
END {
    todo[last = 1] = "main"
    seen["main"] = 1
    for (i = 1; i <= last; ++i) {
        rest = text[todo[i]]
        gsub(/"[^"]*"/, "", rest)
        while (match(rest, /[A-Za-z_][A-Za-z0-9_]*\(/)) {
            word = substr(rest, RSTART, RLENGTH - 1)
            rest = substr(rest, RSTART + RLENGTH)
            if (word in text && !(word in seen)) { seen[word] = 1; todo[++last] = word }
        }
    }
    for (i = 1; i <= count; ++i) if (order[i] in seen) printf "%s", text[order[i]]
}
