"""Install the host release in a temporary prefix and exercise fire as a user."""
import json
import os
from pathlib import Path
import platform
import subprocess as sp
import sys
import tempfile


def smoke(dist, work):
    version = (dist / 'VERSION').read_text().strip()
    prefix = work / 'Fire kit'
    windows = os.name == 'nt'
    if windows:
        install = ['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
                   dist / 'install.ps1', '-Prefix', prefix]
    else:
        install = ['/bin/sh', dist / 'install.sh', '--prefix', prefix]
    sp.run(install, cwd=work, check=True, timeout=90)
    fire = prefix / 'bin' / ('fire.cmd' if windows else 'fire')

    def run(*args, status=0):
        p = sp.run([fire, *args], cwd=work, capture_output=True, text=True, timeout=180)
        if p.returncode != status:
            raise AssertionError((args, p.returncode, p.stdout, p.stderr))
        return p.stdout.strip()

    assert run('--version') == 'fire ' + version
    assert 'usage: fire ' in run()
    assert 'lint' in run('help', 'lint')
    assert json.loads(run('doctor', '--json'))['ok']
    assert 'F001' in run('rules', 'F001')
    rules = json.loads(run('rules', '--json'))
    expected = ['F001', 'F002', 'F101', 'F102', 'F103', 'F201', 'F202', 'F203', 'F301', 'F302', 'F401']
    assert sorted(rule['code'] for rule in rules) == expected, rules
    assert all(rule['description'].strip() for rule in rules), rules
    (work / 'low.zig').write_text('pub fn low(x: u64) u64 { return @min(x, 50); }\n')
    (work / 'high.rs').write_text('pub fn high(x: u64) -> u64 { x.saturating_add(1) }\n')
    module = run('transpile', 'low.zig', 'high.rs')
    assert module == run('port', '--native-check', 'low.zig', 'high.rs')
    (work / 'ported.fire').write_text(module + '\n#eval high(low(41))\n')
    assert run('run', 'ported.fire') == 'high(low(41)) = 42'
    run('ainit', 'hello')
    project = work / 'hello'
    assert '# Fire in one page' in (project / 'AGENTS.md').read_text()
    assert run('guide') in (project / 'AGENTS.md').read_text()
    assert 'pushNumber(b: ByteBuf, x: u64) : ByteBuf' in run('std', 'decimal')
    run('-C', 'hello', 'fmt', '--check')
    for action in ['check', 'test']:
        assert json.loads(run('-C', 'hello', action, '--json'))['ok']
    assert run('-C', 'hello', 'run') == 'the answer is 42'
    (work / 'wrong.fire').write_text('partial def main() : u64 uses [Io] := prnt("hi")\n')
    wrong = json.loads(run('check', '--json', 'wrong.fire', status=1))['diagnostic']
    assert 'wrong.fire:1:39: unknown function `prnt`' in wrong and 'print(s: Bytes) : u64 uses [Io]' in wrong
    run('-C', 'hello', 'build', '--release')
    binary = project / 'target/release' / ('hello.exe' if windows else 'hello')
    assert sp.check_output([binary], text=True, timeout=10).strip() == 'the answer is 42'
    # Issue #192 affected packaged compilers. Execute each generated program
    # so that compiling successfully but returning a wrong count fails the job.
    fixture = Path(__file__).resolve().parents[1] / 'bench/miscompiled/bit_scan_moving.fire'
    (work / 'scan.fire').write_bytes(fixture.read_bytes())
    targets = {'native': []}
    if sys.platform == 'linux' and platform.machine().lower() in ('x86_64', 'amd64'):
        cpu_flags = set(Path('/proc/cpuinfo').read_text().split())
        if {'avx2', 'bmi1', 'bmi2', 'movbe', 'popcnt'} <= cpu_flags and {'abm', 'lzcnt'} & cpu_flags:
            targets['linux-x64-v3'] = ['--target', 'linux-x64-v3']
    for target, options in targets.items():
        for profile, flags in [('debug', []), ('release', ['--release'])]:
            name = f'scan-{target}-{profile}' + ('.exe' if windows else '')
            run('build', 'scan.fire', *options, *flags, '-o', name)
            output = sp.check_output([work / name], cwd=work, text=True, timeout=10)
            if output != 'main() = 2\n':
                raise AssertionError(('#192 moving bit count', name, output))
        print(f'Installed compiler passed #192 in default and release builds on {target}')
    # The linter reads scalar programs.
    (project / 'src/main.fire').write_text('def main() : u64 := 42\n\n#eval main()\n')
    (project / 'tests/main.fire').write_text('theorem answer() : main() = 42 := by decide\n')
    assert json.loads(run('-C', 'hello', 'lint', '--strict', '--json')) == []
    warning = project / 'tests/warning.fire'
    warning.write_text('def keep(x: u64) : u64 := main()\n')
    item, = json.loads(run('-C', 'hello', 'lint', '--json', '--strict', status=1))
    assert (item['code'], item['line'], Path(item['path'])) == ('F001', 1, Path('tests/warning.fire'))
    (work / 'atom.fire').write_text(
        'def step(i: u64, shared: Atomics) : u64 uses [Atomic]\n'
        '  requires len(shared) = 2\n'
        ':= let a := atomicAdd(shared, 0, 1);\n'
        '   atomicOr(shared, 1, 1)\n'
        '\n'
        'def runAtom() : u64 uses [Atomic] :=\n'
        '  let s := parFor(buffer(2), 16, step);\n'
        '  if 0 < len(s) && 1 < len(s) then (if get(s, 0) = 16 && get(s, 1) = 1 then 42 else 0) else 0\n'
        '\n'
        '#eval runAtom()\n'
    )
    assert run('run', 'atom.fire') == 'runAtom() = 42'
    if ((platform.system() == 'Darwin' and platform.machine() == 'arm64') or
            (platform.system() == 'Linux' and platform.machine() in ('x86_64', 'amd64', 'aarch64', 'arm64'))):
        (work / 'sample.json').write_text('{"items":[{"n":19},{"n":23}]}\n')
        (work / 'files.fire').write_text(
            'def readFiles() : u64 uses [Files.Read]\n'
            '  throws [Files.Missing, Files.Denied, Files.Invalid, Files.Failure]\n'
            ':= let path := bytes("sample.json");\n'
            '   let word := bytes("items");\n'
            '   let flt := bytes(".items[].n");\n'
            '   let c := try Files.countLines(borrow(path), borrow(word));\n'
            '   let s := try Files.jsonSum(borrow(path), borrow(flt));\n'
            '   if c = 1 && s = 42 then 42 else 0\n'
            '\n'
            'def runFiles() : u64 uses [Files.Read] :=\n'
            '  try readFiles()\n'
            '  catch Files.Missing then 0\n'
            '  catch Files.Denied then 0\n'
            '  catch Files.Invalid then 0\n'
            '  catch Files.Failure then 0\n'
            '\n'
            '#eval runFiles()\n'
        )
        assert run('run', 'files.fire') == 'runFiles() = 42'
    print('Installed fire', version, 'CLI, project, proof, lint and release binary passed')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        smoke(Path(sys.argv[1]).resolve(), Path(tmp))
