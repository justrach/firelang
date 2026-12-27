# Windows x64 and ARM64: only a fresh bootstrap uses the C11 seed.
param([switch]$Seed, [switch]$Rebuild)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/windows.ps1"
if ($args.Count -or ($Seed -and $Rebuild)) { throw 'usage: .\bootstrap\build.ps1 [-Seed | -Rebuild]' }
$target = Get-FireHostTarget
$triple = $FireTriples[$target]
$root = Split-Path $PSScriptRoot
$build = [IO.Directory]::CreateDirectory("$root/.fire-build").FullName
$installed = "$build/firec.exe"
if ($Rebuild -and ![IO.File]::Exists($installed)) { throw 'No installed Fire compiler; run .\bootstrap\build.ps1 -Seed first' }
$libDir = $env:PATH.Split([IO.Path]::PathSeparator) | ForEach-Object { $_.Trim('"') } | Where-Object {
    $_ -and (Test-Path -LiteralPath "$_/libz3.dll" -PathType Leaf)
} | Select-Object -First 1
if (!$libDir) { throw "Put the directory containing $target libz3.dll on PATH" }
$z3 = (Get-Item -LiteralPath "$libDir/libz3.dll").FullName
$work = [IO.Directory]::CreateDirectory("$build/bootstrap.$([guid]::NewGuid())").FullName
try {
    $source = "$work/compiler.fire"
    $begun = [DateTime]::UtcNow
    [IO.File]::WriteAllText($source, (Get-FireCompilerSource $PSScriptRoot), [Text.UTF8Encoding]::new($false))
    $previous = "$work/1.exe"
    if ($Seed -or ![IO.File]::Exists($installed)) {
        & zig cc -target $triple -std=c11 "$PSScriptRoot/seed.c" -o "$work/seed.exe"
        if ($LASTEXITCODE) { throw 'Could not build seed translator' }
        & "$work/seed.exe" $source "$work/seed.c"
        if ($LASTEXITCODE) { throw 'Could not generate seed' }
        & zig cc -target $triple -std=c11 -fno-strict-aliasing -c "$work/seed.c" -o "$work/seed.o"
        if ($LASTEXITCODE) { throw 'Could not build seed object' }
    } else {
        Invoke-FireCompiler $installed $source "$work/seed.o" '--system'
    }
    Invoke-FireLink "$work/seed.o" $previous $z3
    foreach ($stage in 2,3) {
        Invoke-FireCompiler $previous $source "$work/$stage.o" '--system'
        $previous = "$work/$stage.exe"
        Invoke-FireLink "$work/$stage.o" $previous $z3
    }
    if ((Get-FileHash -LiteralPath "$work/2.o").Hash -ne (Get-FileHash -LiteralPath "$work/3.o").Hash) {
        throw 'Compiler objects differ between stages 2 and 3'
    }
    $fingerprint = (Get-FileHash -LiteralPath $source).Hash + (Get-FileHash -LiteralPath $previous).Hash
    [IO.File]::WriteAllText("$work/firec.sources", $fingerprint)
    [IO.File]::SetLastWriteTimeUtc("$work/firec.sources", $begun)
    Move-Item -LiteralPath "$work/firec.sources" -Destination "$installed.sources" -Force
    Move-Item -LiteralPath $previous -Destination $installed -Force
    Write-Output 'fixed point: stage 2 and stage 3 compiler objects match'
} finally { Remove-Item -LiteralPath $work -Recurse -Force }
