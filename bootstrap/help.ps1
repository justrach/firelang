# The standard library behind the program, the place of an error, and the help for it. The rules are those of
# firec, std/help.awk and std/list.awk, which the other systems use.
function Add-FireStd([string]$Source, [string]$Unit) {
    $std = "$root/std/std.fire"
    if (![IO.File]::Exists($std)) { throw "This copy of Fire is incomplete: $std is missing" }
    $out = [IO.File]::Create($Unit)
    try {
        foreach ($bytes in [IO.File]::ReadAllBytes($Source), $FireUtf8.GetBytes("`n#std`n"), [IO.File]::ReadAllBytes($std)) {
            $out.Write($bytes, 0, $bytes.Length)
        }
    } finally { $out.Dispose() }
}

function Get-FirePlainName([string]$Name) {
    return ($Name.ToLowerInvariant() -creplace '^(std|io)\.', '') -creplace '_', ''
}

function Get-FireDistance([string]$A, [string]$B) {
    $row = 0..$B.Length
    for ($i = 1; $i -le $A.Length; $i++) {
        $left = $i; $up = $row[0]; $row[0] = $i
        for ($j = 1; $j -le $B.Length; $j++) {
            $keep = $row[$j]
            $change = $up + [int]($A[$i - 1] -cne $B[$j - 1])
            $left = [Math]::Min([Math]::Min($left, $keep) + 1, $change)
            $up = $keep; $row[$j] = $left
        }
    }
    return $row[$B.Length]
}

# The names closest to the word, at most three.
function Get-FireNear([string]$Word, $Names) {
    $w = Get-FirePlainName $Word
    $most = if ($w.Length -lt 3) { 1 } else { [Math]::Floor(($w.Length + 1) / 3) }
    $best = $most + 1
    $found = @()
    foreach ($name in $Names) {
        $c = Get-FirePlainName $name
        $d = Get-FireDistance $w $c
        if ($d -gt 0 -and $w.Length -gt 3 -and $c.Length -gt 3 -and ($c.Contains($w) -or $w.Contains($c))) { $d = 1 }
        if ($d -lt $best) { $best = $d; $found = @() }
        if ($d -eq $best -and $d -le $most -and $found.Count -lt 3) { $found += $name }
    }
    return ,$found
}

# The functions with their types: of the language, of the program and of the library behind it.
function Get-FireSignatures([string[]]$Lines) {
    $signs = [Collections.Specialized.OrderedDictionary]::new([StringComparer]::Ordinal)
    foreach ($line in [IO.File]::ReadAllLines("$root/std/builtins.txt")) {
        if ($line -cmatch '^([A-Za-z][A-Za-z0-9.]*)\(') { $signs[$Matches[1]] = $line -creplace ' -- .*', '' }
    }
    $library = $false
    foreach ($line in $Lines) {
        if ($line -ceq '#std') { $library = $true }
        if ($line -cmatch '^[ \t]*(?:partial )?def ([A-Za-z_][A-Za-z0-9_.]*)\(') {
            $name = $Matches[1]
            $head = ($line -creplace '^[ \t]*(partial )?def ', '') -creplace ' :=.*', ''
            if ($library) { $name = $name -creplace '^std\.', ''; $head = $head -creplace '^std\.| requires .*', '' }
            if (!$name.EndsWith('_')) { $signs[$name] = $head }
        }
    }
    return $signs
}

# The function whose call contains the place, or that is called there.
function Get-FireCall([string]$Program, [int]$At, [string]$Said) {
    if ($Said -cnotmatch '^expected') {
        $here = [regex]::new('\G([A-Za-z_][A-Za-z0-9_.]*)[ \t]*\(').Match($Program, $At)
        if ($here.Success) { return $here.Groups[1].Value }
    }
    $depth = 0
    for ($p = $At - 1; $p -ge 0; $p--) {
        $c = $Program[$p]
        if ($c -ceq ')') { $depth++ }
        elseif ($c -ceq ';' -and !$depth) { return '' }
        elseif ($c -ceq '(' -and $depth-- -eq 0) {
            for ($e = $p; $e -gt 0 -and [string]$Program[$e - 1] -cmatch '[A-Za-z0-9_.]'; $e--) { }
            return $Program.Substring($e, $p - $e)
        }
    }
    return ''
}

function Get-FireHelp([string]$Program, [int]$At, [string]$Said) {
    $byMessage = @(); $byName = @{}
    $keys = @(); $text = @()
    foreach ($line in @([IO.File]::ReadAllLines("$root/std/help.txt")) + '? ') {
        if ($line.StartsWith('#')) { continue }
        if ($line -cmatch '^([?=]) (.*)$') {
            $kind = $Matches[1]; $key = $Matches[2]
            if ($text.Count) {
                foreach ($k in $keys) {
                    if ($k[0] -ceq '?') { $byMessage += ,@($k[1], $text) }
                    else { foreach ($n in $k[1] -split ' ') { $byName[(Get-FirePlainName $n)] = $text } }
                }
                $keys = @(); $text = @()
            }
            $keys += ,@($kind, $key)
        } elseif ($line) { $text += $line }
    }
    $lines = $Program -split "\r?\n"
    $signs = Get-FireSignatures $lines
    $out = @()
    if ($Said -cmatch 'unknown function `([^`]*)`') {
        $word = $Matches[1]
        $out = $byName[(Get-FirePlainName $word)]
        if (!$out) {
            $near = Get-FireNear $word $signs.Keys
            if ($near.Count) { $out = @('Did you mean one of these?') + @($near | ForEach-Object { $signs[$_] }) }
            else { $out = @('`fire std` lists the functions that every program can use.') }
        }
    } elseif ($Said -ceq 'unknown variable') {
        $word = [regex]::new('\G[A-Za-z_][A-Za-z0-9_.]*').Match($Program, $At).Value
        $out = $byName[(Get-FirePlainName $word)]
        if (!$out) {
            $own = $Program.Substring(0, $Program.IndexOf("`n#std"))
            $bound = @([regex]::Matches($own, '(?:\b(?:for|let)[ \t]+)?([A-Za-z_][A-Za-z0-9_]*)[ \t]*(?::|(?<=\b(?:for|let)[ \t]+[A-Za-z0-9_]+[ \t]*))') | ForEach-Object { $_.Groups[1].Value } | Select-Object -Unique)
            $near = Get-FireNear $word $bound
            if ($bound -ccontains $word) { $out = @("``$word`` ends with the block or the loop in which it begins. Begin it before: let $word := 0;") }
            elseif ($near.Count) { $out = @('Did you mean one of these?') + $near }
            elseif ($signs.Contains($word)) { $out = @("``$word`` is a function: $($signs[$word])") }
            else { $out = @('A name begins as a parameter or with let NAME := VALUE; and ends with its block.') }
        }
    } else {
        foreach ($entry in $byMessage) { if ($Said.Contains($entry[0])) { $out = $entry[1]; break } }
    }
    if ($Said -cmatch 'inconclusive|^cannot prove (addition|subtraction|multiplication|divisor|shift|call req|slice bounds|byte|ByteBuf|(array|word slice|buffer|atomic) index)') {
        $out = @($out) + 'Or use --checked: fire run --checked FILE. Then the program tests this place when it runs.'
    }
    if ($Said -cmatch '^expected (u64|bool|Bytes|ByteBuf|MutBytes|MutByteBuf|Buffer|View|owned|nat)|argument|call requirement|this call|unhandled|error|service') {
        $word = Get-FireCall $Program $At $Said
        if ($word -and $signs.Contains($word)) { $out = @($out) + $signs[$word] }
    }
    return @($out | Where-Object { $_ } | ForEach-Object { "  $_" })
}

# The message of the compiler for the unit, with the place in the file and the help. Lines behind the first ones
# belong to another file, a test.
function Get-FireReport([string]$Message, [string]$Unit, [string]$Name, [int]$First, [string]$Second) {
    if ($Message -cnotmatch 'firec: byte ([0-9]+): ([^\r\n]*)') { return $Message }
    $at = [int]$Matches[1]
    $said = $Matches[2] -creplace ' \(line [0-9]+, column [0-9]+\): .*', ''
    # One character for each byte, so that places are the compiler's.
    $bytes = [Text.Encoding]::GetEncoding(28591)
    $program = $bytes.GetString([IO.File]::ReadAllBytes($Unit))
    if ($at -gt $program.Length) { return $Message }
    $start = if ($at) { $program.LastIndexOf("`n", $at - 1) + 1 } else { 0 }
    $end = $program.IndexOf("`n", $at)
    if ($end -lt 0) { $end = $program.Length }
    $line = ($program.Substring(0, $start) -creplace '[^\n]', '').Length + 1
    $before = [Text.Encoding]::UTF8.GetString($bytes.GetBytes($program.Substring($start, $at - $start)))
    $shown = [Text.Encoding]::UTF8.GetString($bytes.GetBytes($program.Substring($start, $end - $start))).TrimEnd("`r")
    if ($First -and $line -gt $First) { $Name = $Second; $line -= $First }
    if ($shown -ceq '#std') { $lines = @("${Name}: $said, at the end of the file") }
    else {
        $lines = @("${Name}:${line}:$($before.Length + 1): $said", "  $($shown.Replace("`t", '    '))",
                   ('  ' + ' ' * $before.Replace("`t", '    ').Length + '^'))
    }
    $help = @(Get-FireHelp $program $at $said)
    if ($help.Count) { $lines += @('help:') + $help }
    return (@($Message) + $lines) -join "`n"
}

function Invoke-FireChecked {
    param([string]$Compiler, [string]$Unit, [string]$Object, [string]$Mode = '', [string]$Target = '',
          [string]$Name = '', [int]$First = 0, [string]$Second = '')
    try {
        try { Invoke-FireCompiler $Compiler $Unit $Object -Mode $Mode -Target $Target }
        catch {
            # A fact about a loop may hang on a place without a proof. Then the program tests more places.
            if ($Mode -cne '--checked' -or ($_.Exception.Message -split 'firec: byte ')[-1] -cnotmatch 'cannot prove|inconclusive') { throw }
            Invoke-FireCompiler $Compiler $Unit $Object -Mode '--tested' -Target $Target
        }
    } catch {
        if (!$Name) { throw }
        throw (Get-FireReport $_.Exception.Message $Unit $Name $First $Second)
    }
}

# fire std [WORD]: the library and the operations of the language, with their remarks.
function Show-FireStd([string]$Word) {
    $entries = @()
    $title = ''; $note = @(); $inTitle = $used = $false
    foreach ($line in [IO.File]::ReadAllLines("$root/std/std.fire")) {
        if ($line -cmatch '^-- # (.*)') {
            $title = if ($inTitle) { "$title $($Matches[1])" } else { "# $($Matches[1])" }
            $inTitle = $true; $note = @()
            continue
        }
        $inTitle = $false
        if ($line.StartsWith('--')) {
            if ($used) { $note = @(); $used = $false }
            $note += $line
        } elseif (!$line) { $note = @() }
        elseif ($line -cmatch '^(?:partial )?def std\.([A-Za-z0-9]+\(.*)') {
            $entries += ,@($title, ($note -join "`n"), "  $($Matches[1] -creplace ' (:=|requires ).*', '')")
            $used = $true
        }
    }
    foreach ($line in [IO.File]::ReadAllLines("$root/std/builtins.txt")) {
        if ($line.StartsWith('# ')) { $title = $line }
        elseif ($line) { $entries += ,@($title, '', "  $line") }
    }
    $title = $note = ''; $shown = $false
    foreach ($entry in $entries) {
        if ($Word -and ($entry[0] + $entry[2] + $entry[1]).IndexOf($Word, [StringComparison]::OrdinalIgnoreCase) -lt 0) { continue }
        if ($entry[0] -cne $title) { if ($shown) { '' }; $entry[0]; $title = $entry[0] }
        if ($entry[1] -and $entry[1] -cne $note) { $entry[1] }
        $note = $entry[1]; $entry[2]; $shown = $true
    }
    if (!$shown) { 'Nothing contains that word. `fire std` lists everything.' }
}
