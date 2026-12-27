# Use the same exact, case-sensitive allowlist for Fire flags and Zig triples.
$FireTriples = [Collections.Generic.Dictionary[string,string]]::new([StringComparer]::Ordinal)
$FireTriples['windows-x64'] = 'x86_64-windows-gnu'
$FireTriples['windows-arm64'] = 'aarch64-windows-gnu'
$FireTriples['linux-x64'] = 'x86_64-linux-musl'
$FireTriples['linux-arm64'] = 'aarch64-linux-musl'
$FireTriples['macos-x64'] = 'x86_64-macos'
$FireTriples['macos-arm64'] = 'aarch64-macos'

function Get-FireHostTarget {
    switch ($env:PROCESSOR_ARCHITECTURE) {
        'AMD64' { return 'windows-x64' }
        'ARM64' { return 'windows-arm64' }
        default { throw 'Use x64 or ARM64 PowerShell' }
    }
}

function Get-FireCompilerSource([string]$Bootstrap) {
    $files = [IO.Directory]::GetFiles($Bootstrap, '*.fire')
    [Array]::Sort($files, [StringComparer]::Ordinal)
    # Keep the combined bootstrap input under its 512 KiB budget without stripping inline text.
    $lines = foreach ($file in $files) {
        [IO.File]::ReadAllLines($file, [Text.Encoding]::UTF8) | Where-Object { $_ -notmatch '^[ \t]*--' }
    }
    return ($lines -join "`n") + "`n"
}

# PowerShell 5.1 redirects native stdout as text. Keep object bytes intact.
function Invoke-FireCompiler {
    param([string]$Compiler, [string]$Source, [string]$Object,
          [ValidateSet('--system','--check','--explain','')][string]$Mode = '', [string]$Target = '')
    $flags = $Mode
    if ($Target) {
        if (!$FireTriples.ContainsKey($Target)) { throw 'Unsupported Fire target' }
        $flags = "--$Target $Mode".TrimEnd()
    }
    $proc = New-Object System.Diagnostics.Process
    $proc.StartInfo.FileName = $Compiler
    $proc.StartInfo.Arguments = $flags
    $proc.StartInfo.UseShellExecute = $false
    $proc.StartInfo.RedirectStandardInput = $true
    $proc.StartInfo.RedirectStandardOutput = $true
    $proc.StartInfo.RedirectStandardError = $true
    $src = [IO.File]::OpenRead($Source)
    $dest = $null
    try {
        $dest = if ($Object) { [IO.File]::Create($Object) } else { [IO.Stream]::Null }
        # Windows PowerShell's Process.Start creates an auto-flushing writer
        # before we get BaseStream. On UTF-8 consoles its preamble would
        # precede our raw source bytes, even if we never use the writer.
        $encoding = [Console]::InputEncoding
        if ($encoding.GetPreamble().Length) { [Console]::InputEncoding = [Text.UTF8Encoding]::new($false) }
        try {
            if (!$proc.Start()) { throw 'Could not start firec' }
        } finally {
            if ($encoding.GetPreamble().Length) { [Console]::InputEncoding = $encoding }
        }
        $copy = $proc.StandardOutput.BaseStream.CopyToAsync($dest)
        $errors = $proc.StandardError.ReadToEndAsync()
        $stdin = $proc.StandardInput.BaseStream
        $writeError = $null
        try { $src.CopyTo($stdin) } catch { $writeError = $_ } finally { $stdin.Close() }
        $copy.GetAwaiter().GetResult() | Out-Null
        $proc.WaitForExit()
        $diagnostic = $errors.GetAwaiter().GetResult().Trim()
        if ($proc.ExitCode -ne 0) {
            if ($diagnostic) { throw $diagnostic }
            throw "firec failed ($($proc.ExitCode))"
        }
        if ($writeError) { throw $writeError }
        if ($Mode -eq '--explain' -and $diagnostic) { [Console]::Error.WriteLine($diagnostic) }
    } finally {
        $src.Dispose()
        if ($dest) { $dest.Dispose() }
        $proc.Dispose()
    }
}

function Invoke-FireLink {
    param([string]$Object, [string]$Executable, [string]$Z3, [string]$Target,
          [ValidateSet('strip','dev','release','speed','size')][string]$Optimize = 'strip')
    if (!$Target) { $Target = Get-FireHostTarget }
    $triple = $FireTriples[$Target]
    if (!$triple) { throw 'Unsupported Fire target' }
    $libraries = @()
    if ($Z3) { $libraries += $Z3 }
    else {
        $symbols = [Text.Encoding]::ASCII.GetString([IO.File]::ReadAllBytes($Object))
        $runtime = "$PSScriptRoot/../runtime"
        if ($symbols.Contains('__gmp')) { $libraries += '-lgmp' }
        $needHeap = $symbols.Contains('fire_heap_')
        if ($symbols.Contains('fire_os_')) {
            if ($Target.StartsWith('windows-')) { $libraries += @('-std=c11', "$runtime/os_win.c", '-lshell32') }
            else { $libraries += @('-std=c11', "$runtime/os.c") }
            $needHeap = $true
        }
        if ($needHeap) {
            $libraries += "$runtime/heap.c"
            if ($Target.StartsWith('linux-')) { $libraries += '-pthread' }
        }
        if ($symbols.Contains('fire_f64_')) { $libraries += @('-std=c11', "$runtime/float.c") }
        if ($symbols.Contains('fire_distances')) { $libraries += @('-DFIRE_GRID_CPU_ONLY', "$runtime/distances.c") }
    }
    # Bootstrap stays stripped. Profiles affect the link, never proof checking.
    $options = @()
    if ($Optimize -ne 'dev') { $options += '-s' }
    if ($Optimize -eq 'release') { $options += '-O2' }
    if ($Optimize -eq 'speed') { $options += '-O3' }
    if ($Optimize -eq 'size') { $options += '-Oz' }
    & zig cc -target $triple @options $Object @libraries -o $Executable | Out-Null
    if ($LASTEXITCODE) { throw 'Could not link executable' }
}
