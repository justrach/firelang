"""Publication questions for --everyday-awk. Keep this file closed while tuning."""

CASES = [
    ('trim', [r'{ if (gsub(/^[ \t]+|[ \t]+$/, "")) print $0 }', 'pretty.json']),
    ('difference', ['NR == FNR { if (/^Package: /) pkg = $2; if (/^Homepage: /) homepage[pkg] = 1; next } '
                    '$1 != "-" && !($1 in homepage)', 'packages.txt', 'packages.tsv']),
    ('unique', ['-F', '\t', '!seen[$6]++', 'packages.tsv']),
    ('first', ['FNR == 1 { print }', 'table.csv', 'crates.ndjson', 'packages.tsv']),
    ('regex', ['-F', '\t', '$1 ~ /^(lib|python3-).+-(dev|doc)$/ { print $1, $3 }', 'packages.tsv']),
    ('state', ['-F', '\t', '-v', 'minimum=4',
               '$3 != section { if (n >= minimum) print section, n; section = $3; n = 0 } '
               '{ n++ } END { if (n >= minimum) print section, n }', 'packages.tsv']),
]
