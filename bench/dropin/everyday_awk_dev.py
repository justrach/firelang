"""Development questions for --everyday-awk. Each tuple gives a label and the exact shared argv tail."""

CASES = [
    ('trim', [r'{ sub(/^[ \t]+/, ""); sub(/[ \t]+$/, ""); print }', 'pretty.json']),
    ('difference', ['NR == FNR { listed[$1] = 1; next } '
                    r'{ owner = $NF; sub(/^.*\//, "", owner) } !(owner in listed)', 'packages.tsv', 'contents.txt']),
    ('unique', ['-F', '\t', '!seen[$2]++ { print $2, $1 }', 'packages.tsv']),
    ('first', ['FNR == 1 { print FILENAME, $0 }', 'packages.tsv', 'table.csv', 'pretty.json']),
    ('regex', ['-F', '\t', '$6 ~ /(server|client|protocol)/ { print $1 }', 'packages.tsv']),
    ('state', ['-v', 'minimum=4096', '/^Package: / { pkg = $2 } '
               '/^Installed-Size: / && pkg != "" && $2 >= minimum { print pkg, $2 }', 'packages.txt']),
]
