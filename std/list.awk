# fire std [WORD]: the functions of the library and the operations of the language, with their remarks. The word may stand in the heading, too.
# awk -f list.awk std.fire builtins.txt, with the word in the environment.
BEGIN { word = tolower(ENVIRON["word"]) }
function show(head, note) {
    if (word != "" && !index(tolower(section head note), word)) return
    if (title != "") { print (shown ? "\n" : "") title; title = "" }
    if (note != "" && note != last) print note
    last = note; print head; shown = 1
}
FNR == 1 { file++; note = ""; used = 0 }
file == 1 && /^-- # / { sub(/^-- # /, ""); section = title = note == "#" ? title " " $0 : "# " $0; note = "#"; next }
file == 1 && /^--/ { if (note == "#" || used) note = ""; used = 0; note = note (note == "" ? "" : "\n") $0; next }
file == 1 && /^(partial )?def std\./ {
    sub(/^(partial )?def std\./, "")
    if ($0 ~ /^[A-Za-z0-9]*_\(/) next
    sub(/ :=.*/, ""); sub(/ requires .*/, "")
    used = 1; show("  " $0, note); next
}
file == 1 && /^$/ { note = "" }
file == 2 && /^# / { section = title = $0; next }
file == 2 && NF { show("  " $0, "") }
END { if (!shown) print "Nothing contains that word. `fire std` lists everything." }
