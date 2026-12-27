# Arguments after -File are data. Never pass user flags to the system dialect.
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/windows.ps1"
$root = Split-Path $PSScriptRoot
function Initialize-FireCompiler {
    $binary = "$root/.fire-build/firec.exe"
    if (![IO.File]::Exists($binary)) { & "$PSScriptRoot/build.ps1" -Seed | Out-Null; return }
    # Leave captured diagnostics alone. A release kit has nothing to build.
    if ([Console]::IsErrorRedirected -or $env:CI -or ![IO.File]::Exists("$PSScriptRoot/build.ps1")) { return }
    try {
        # The folder shows that a file is gone.
        $record = "$binary.sources"
        $parts = @([IO.Directory]::GetFiles($PSScriptRoot, '*.fire'))
        if ([IO.File]::Exists($record)) { $parts += $PSScriptRoot } else { $record = $binary }
        $built = [IO.File]::GetLastWriteTimeUtc($record)
        if (!($parts | Where-Object { [IO.File]::GetLastWriteTimeUtc($_) -ge $built })) { return }
        # A newer time can have the old text again, after a switch of branches and back.
        $sha = [Security.Cryptography.SHA256]::Create()
        try {
            $source = [Text.Encoding]::UTF8.GetBytes((Get-FireCompilerSource $PSScriptRoot))
            $hash = [BitConverter]::ToString($sha.ComputeHash($source)).Replace('-', '')
        } finally { $sha.Dispose() }
        $current = $hash + (Get-FileHash -LiteralPath $binary).Hash
        if (![IO.File]::Exists("$binary.sources") -or $current -cne [IO.File]::ReadAllText("$binary.sources")) {
            [Console]::Error.WriteLine('fire: the compiler may be out of date; run .\bootstrap\build.ps1 -Seed')
        }
    } catch {
        # A source or compiler can be replaced while we look. A warning is advisory.
    }
}

if ($args[0] -ceq '-C') {
    if ($args.Count -lt 3 -or !$args[1]) { throw 'usage: fire -C DIR <command> [options]' }
    Set-Location -LiteralPath $args[1]
    if ($PWD.Provider.Name -ne 'FileSystem') { throw 'Expected a filesystem directory' }
    $args = $args[2..($args.Count - 1)]
}
$action = $args[0]
if ($action -cin 'lint','rules','port','transpile') {
    if (!(Get-Command python -CommandType Application -ErrorAction SilentlyContinue)) { throw "Install Python 3.9+ for $action" }
    # Both .cmd launchers call this same script. Use native checking on request or for maps.
    if ($action -cin 'port','transpile') {
        foreach ($arg in $args) {
            if ($arg -ceq '--') { break }
            if ($arg -cmatch '^--(native-check$|map(=|$))') {
                Initialize-FireCompiler
                if ($arg -cne '--native-check') { $args = @($action, '--native-check') + $args[1..($args.Count - 1)] }
                break
            }
        }
    }
    if ([IO.File]::Exists("$root/THIRD_PARTY_NOTICES.txt")) {
        $env:PATH = "$root/.fire-build;" + $env:PATH
        & python -I "$root/.fire-build/fire.pyz" @args
    } else { & python -E -s "$root/fire" @args }
    exit $LASTEXITCODE
}
if ($action -cin 'wasm','emit-c','zig-lib') {
    if ([IO.File]::Exists("$root/THIRD_PARTY_NOTICES.txt")) {
        [Console]::Error.WriteLine("$action requires a Fire source checkout")
        exit 2
    }
    & python "$root/fire" @args
    exit $LASTEXITCODE
}
. "$PSScriptRoot/project.ps1"
. "$PSScriptRoot/help.ps1"
$commands = [ordered]@{
    init = '[DIR]  create a project (default: .)'
    ainit = '[DIR]  create a project with AGENTS.md'
    worktree = 'add NAME | list [--porcelain]'
    pkg = 'init NAME | verify [--json]'
    add = 'NAME@VERSION --sha256 HASH | PATH.firepkg [--replace] [--json]'
    search = '[TERM] [--json]'
    pack = '[--json]'
    publish = '--dry-run | --yes'
    check = '[FILE] [--json]  prove without running'
    port = '[--from zig|rust] FILE ... [-o OUT.fire]  translate scalar Zig or Rust to checked Fire'
    transpile = 'alias for port'
    explain = '[FILE]  show proof-guided rewrites and loop plans'
    build = '[FILE] [-o PATH] [--target TARGET] [PROFILE]'
    run = '[FILE] [PROFILE]  build and execute'
    fmt = '[FILE] [--check]  normalize whitespace'
    lint = '[FILE ...] [--strict] [--json]  check scalar code (Python 3.9+ and Z3)'
    rules = '[CODE] [--json]  list lint rules or explain one warning'
    test = '[FILE] [--json]  prove tests and run examples'
    doctor = '[--json]  check the native toolchain'
    guide = ' the language on one page'
    std = '[WORD]  list or search the functions that every program can use'
}
function Show-FireHelp([string]$Command) {
    if ($Command) {
        if ($Command -cnotin $commands.Keys) { throw "Unknown command: $Command" }
        if ($Command -cin 'port','transpile') {
            Write-Output "usage: fire $Command $($commands.port)"
            Write-Output '  List .zig and .rs files dependencies first; --native-check or --map NAME:COUNT uses the native checker.'
        } else { Write-Output "usage: fire $Command $($commands[$Command])" }
    } else {
        Write-Output 'usage: fire [-C DIR] <command> [options]'
        foreach ($key in $commands.Keys) { Write-Output "  $key $($commands[$key])" }
        Write-Output '  --version, -V' 'Without FILE, use fire.toml and src/main.fire in the current directory.'
        Write-Output 'Checkout-only Python tools: wasm, emit-c, zig-lib'
    }
    if (!$Command -or $Command -cin 'build','run') {
        Write-Output 'profiles: --release (-r), --fast, --small, or --profile dev|release|fast|small'
    }
    if (!$Command -or $Command -ceq 'build') { Write-Output "targets: $($FireTriples.Keys -join ', ')" }
}

function Get-FirePackageTool {
    $tool = "$root/.fire-build/firepkg.exe"
    $go = "$PSScriptRoot/packages.go"
    if (![IO.File]::Exists($tool) -or [IO.File]::GetLastWriteTimeUtc($go) -gt [IO.File]::GetLastWriteTimeUtc($tool)) {
        if (![IO.File]::Exists($go)) { throw 'Install a native kit with firepkg' }
        Push-Location -LiteralPath $root
        try {
            & go build -trimpath '-ldflags=-s -w' -o $tool bootstrap/packages.go
            if ($LASTEXITCODE) { throw 'Failed to bootstrap firepkg with Go' }
        } finally { Pop-Location }
    }
    return $tool
}

function Invoke-FireCommand {
    if ($action -cin '--version','-V') {
        $version = [IO.File]::ReadAllText("$root/VERSION").Trim()
        Write-Output "fire $version"
        return
    }
    if (!$action -or $action -cin '-h','--help') { Show-FireHelp; return }
    if ($action -ceq 'help') { Show-FireHelp $args[1]; return }
    if ($action -cnotin $commands.Keys) { throw 'usage: fire <command> [options] (see fire --help)' }
    if ($args -ccontains '-h' -or $args -ccontains '--help') { Show-FireHelp $action; return }
    if ($action -cin 'pkg','add','search','pack','publish') {
        Initialize-FireCompiler
        & (Get-FirePackageTool) @args
        exit $LASTEXITCODE
    }
    if ($action -ceq 'guide') { Write-Output ([IO.File]::ReadAllText("$root/std/guide.md", $FireUtf8).TrimEnd()); return }
    if ($action -ceq 'std') { Show-FireStd ([string]$args[1]); return }
    $usage = "usage: fire $action $($commands[$action])"
    if ($action -ceq 'worktree') {
        if ($env:GIT_DIR -or $env:GIT_WORK_TREE -or $env:GIT_COMMON_DIR -or $env:GIT_INDEX_FILE) {
            throw 'Unset Git path overrides before using worktree'
        }
        if ($args[1] -ceq 'list' -and ($args.Count -eq 2 -or ($args.Count -eq 3 -and $args[2] -ceq '--porcelain'))) {
            & git @args
            if ($LASTEXITCODE) { throw 'Cannot list Git worktrees' }
            return
        }
        if ($args[1] -cne 'add' -or $args.Count -ne 3 -or !(Test-FireName $args[2])) { throw $usage }
        $top = & git rev-parse --show-toplevel
        if ($LASTEXITCODE -or !$top -or (Get-FirePath $top) -ne (Get-FirePath '.')) {
            throw 'Run worktree add from the checkout root'
        }
        $tree = Get-FirePath "$top-$($args[2])"
        if (Test-Path -LiteralPath $tree) { throw "Already exists: $tree" }
        & git worktree add -q -b "agent/$($args[2])" -- $tree HEAD
        if ($LASTEXITCODE) { throw 'Cannot create Git worktree' }
        Write-Output $tree
        return
    }
    $file = $target = $name = $profile = ''
    $fmtCheck = $jsonSeen = $false
    for ($i = 1; $i -lt $args.Count; $i++) {
        $arg = [string]$args[$i]
        if ($arg -ceq '--json' -and $json -and !$jsonSeen) { $jsonSeen = $true; continue }
        if ($arg -ceq '--check' -and $action -ceq 'fmt') { $fmtCheck = $true; continue }
        if ($arg -ceq '-o' -and $action -ceq 'build' -and !$name) {
            $name = [string]$args[++$i]
            if ([string]::IsNullOrWhiteSpace($name) -or $name.StartsWith('-')) { throw $usage }
            continue
        }
        if ($arg -cmatch '^--target(=.*)?$' -and $action -ceq 'build' -and !$target) {
            $target = if ($arg -ceq '--target') { [string]$args[++$i] } else { $arg.Substring(9) }
            if (!$FireTriples.ContainsKey($target)) { throw "Unsupported Fire target: $target" }
            continue
        }
        if ($arg -cmatch '^(-r|--release|--fast|--small|--profile(=.*)?)$' -and !$profile -and $action -cin 'build','run') {
            $profile = if ($arg -ceq '--profile') { [string]$args[++$i] }
                       elseif ($arg.StartsWith('--profile=')) { $arg.Substring(10) }
                       elseif ($arg -ceq '-r') { 'release' } else { $arg.Substring(2) }
            if ($profile -cnotin 'dev','release','fast','small') { throw $usage }
            continue
        }
        if ($file -or $action -ceq 'doctor' -or [string]::IsNullOrWhiteSpace($arg) -or $arg.StartsWith('-')) { throw $usage }
        $file = $arg
    }
    if ($action -cin 'init','ainit') {
        if (!$file) { $file = '.' }
        New-FireProject $file ($action -ceq 'ainit')
        return
    }
    if (!$profile) { $profile = 'dev' }
    $project = $null
    $tests = @()
    if ($action -cne 'doctor') {
        if (!$file) {
            $project = Get-FireProject
            $file = 'src/main.fire'
            if ($action -cin 'test','fmt') { $tests = @(Get-FireTests) }
        }
        $source = Get-FirePath $file
        if (![IO.File]::Exists($source)) { throw "Source file not found: $file" }
        if ($action -ceq 'fmt') { Format-FireSource (@($source) + $tests) $fmtCheck; return }
    }
    $compiler = [IO.Path]::GetFullPath("$root/.fire-build/firec.exe")
    Initialize-FireCompiler
    $originalSource = $source
    $prefixLines = 0
    if ($project -and (Test-Path -LiteralPath (Get-FirePath 'fire.lock'))) {
        $script:merged = Join-Path ([IO.Path]::GetTempPath()) "fire-$([guid]::NewGuid()).fire"
        # Keep the helper's diagnostic inside the driver's single JSON response,
        # even on runners that merge the process's stdout and stderr.
        $composed = & (Get-FirePackageTool) compose $script:merged --json
        if ($LASTEXITCODE) {
            if ($composed) { throw ($composed | ConvertFrom-Json).diagnostic }
            throw 'Cannot verify fire.lock'
        }
        $prefixLines = [int]$composed
        $source = $script:merged
    }
    if ($action -cin 'check','explain','build','run') {
        $script:unit = Join-Path ([IO.Path]::GetTempPath()) "fire-$([guid]::NewGuid()).fire"
        Add-FireStd $source $script:unit
        $source = $script:unit
    }
    if ($action -cin 'check','explain') {
        Invoke-FireChecked $compiler $source -Mode "--$action" -Name $file -PrefixLines $prefixLines
        Write-Output "checked $file"
        return
    }
    $windows = !$target -or $target.StartsWith('windows-', [StringComparison]::Ordinal)
    $dir = [IO.Path]::GetTempPath()
    if ($action -ceq 'build') {
        if (!$name -and $project) {
            $prefix = if ($target) { "target/$target" } else { 'target' }
            $name = "$prefix/$profile/$($project.Name)"
        }
        if (!$name) { $name = if ($windows) { 'a.exe' } else { 'a.out' } }
        if ($windows -and !$name.EndsWith('.exe', [StringComparison]::OrdinalIgnoreCase)) { $name += '.exe' }
        $out = Get-FirePath $name
        # Reserve the compiler path even if the installation has a drive or directory alias.
        $reserved = $out.Replace('\','/') -like '*/.fire-build/firec.exe'
        if ($out -eq $originalSource -or $out -eq $compiler -or $reserved -or [IO.Directory]::Exists($out) -or
            $out -eq (Get-FirePath 'fire.lock') -or $out -eq [IO.Path]::GetFullPath("$root/.fire-build/firepkg.exe") -or
            ($project -and $out -eq (Get-FirePath 'fire.toml'))) { throw 'Invalid output path' }
        $dir = [IO.Path]::GetDirectoryName($out)
    }
    $optimize = switch ($profile) {
        'dev' { 'dev' }
        'fast' { 'speed' }
        'small' { 'size' }
        'release' { if ($project) { $project.Release } else { 'release' } }
    }
    $work = [IO.Directory]::CreateDirectory("$dir/firec.$([guid]::NewGuid())").FullName
    try {
        $program = if ($windows) { "$work/program.exe" } else { "$work/program" }
        if ($action -ceq 'doctor') {
            $source = "$work/main.fire"
            [IO.File]::WriteAllText($source, $FireStarter + $FireTheorem, $FireUtf8)
            Invoke-FireCompiler $compiler $source -Mode '--check'
            Write-Output 'proof check: ok'
        }
        if ($action -ceq 'test') {
            Invoke-FireTests $compiler $source $tests $work $file $prefixLines
            return
        }
        Invoke-FireChecked $compiler $source "$work/main.o" -Target $target -Name $file -PrefixLines $prefixLines
        Invoke-FireLink "$work/main.o" $program -Target $target -Optimize $optimize
        if ($action -ceq 'run') { & $program; exit $LASTEXITCODE }
        if ($action -ceq 'doctor') {
            $result = @(& $program) -join "`n"
            if ($LASTEXITCODE -or $result -cne 'main() = 42') { throw 'Unexpected result from native executable' }
            Write-Output 'native build and run: ok'
            return
        }
        Move-Item -LiteralPath $program -Destination $out -Force
        Write-Output "built $out"
    } finally { Remove-Item -LiteralPath $work -Recurse -Force }
}

$json = $action -cin 'check','test','doctor' -and $args -ccontains '--json'
$diagnostic = $output = ''
$status = 0
try {
    if ($json) { $output = @(Invoke-FireCommand @args) -join "`n" }
    else { Invoke-FireCommand @args }
} catch {
    $status = 1
    $diagnostic = $_.Exception.Message
    if (!$json) { [Console]::Error.WriteLine($diagnostic) }
} finally {
    if ($script:merged) { [IO.File]::Delete($script:merged) }
    if ($script:unit) { [IO.File]::Delete($script:unit) }
}
if ($json) {
    $report = [ordered]@{ command = $action; ok = ($status -eq 0) }
    if ($status) { $report.diagnostic = $diagnostic } else { $report.output = $output }
    $report | ConvertTo-Json -Compress
}
exit $status
