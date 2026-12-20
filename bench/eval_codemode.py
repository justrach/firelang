#!/usr/bin/env python3
"""Offline Normal-profile Code Mode eval. Run: python3 bench/eval_codemode.py ./firec"""
import argparse
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import pty
import select
import signal
import subprocess
import tempfile
import time
import tty
import unittest


CALLS = [('call_read', 'let s := peek("fixture.txt")', 's: first=314159\n[... more]\n'),
         ('call_reuse', 'emit(grep(s,"second="))', 'second=271828\n')]
SENTINEL = 'LOCAL_ONLY_abcdef0123456789'
APPROVAL = (b'  read_file {"path":"fixture.txt"}\n'
            b'  Allow this file operation and share its result? [y/N] ')


def reply(provider, step):
    calling = step < len(CALLS)
    if calling:
        ident, code, _ = CALLS[step]
        args = {'code': code}
        fn = {'name': 'codemode', 'arguments': json.dumps(args)}
    text = {'type': 'text', 'text': 'done'}
    if provider == 'openai':
        item = (dict(fn, type='function_call', call_id=ident) if calling else
                {'type': 'message', 'role': 'assistant', 'content': [dict(text, type='output_text')]})
        return {'status': 'completed', 'output': [item]}
    if provider == 'openai-chat':
        msg = {'role': 'assistant', 'content': None if calling else 'done'}
        if calling:
            msg['tool_calls'] = [{'type': 'function', 'id': ident, 'function': fn}]
        return {'choices': [{'message': msg, 'finish_reason': 'tool_calls' if calling else 'stop'}]}
    if provider == 'anthropic':
        block = {'type': 'tool_use', 'id': ident, 'name': 'codemode', 'input': args} if calling else text
        return {'type': 'message', 'role': 'assistant', 'content': [block],
                'stop_reason': 'tool_use' if calling else 'end_turn'}
    item = ({'type': 'function_call', 'id': ident, 'name': 'codemode', 'arguments': args} if calling else
            {'type': 'model_output', 'content': [text]})
    return {'id': f'ix_{step}', 'status': 'requires_action' if calling else 'completed', 'steps': [item]}


class Endpoint(BaseHTTPRequestHandler):
    timeout = 5

    def log_message(self, *args):
        pass

    def do_POST(self):
        step = len(self.server.requests)
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.requests.append((self.path, body))
        if step > len(CALLS):
            self.send_error(400, 'unexpected request')
            return
        if step == 1:
            # Round two must use the in-memory snapshot, not reopen the file.
            self.server.fixture.unlink()
        data = json.dumps(reply(self.server.provider, step)).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def receive(fd, server):
    end = time.monotonic() + 30
    buf = bytearray()
    while not buf.endswith((b'fire> ', b'[y/N] ')):
        ready, _, _ = select.select([fd, server], [], [], max(0, end - time.monotonic()))
        if len(buf) > 65536 or not ready:
            raise AssertionError(f'No Fire prompt: {buf[-400:]!r}')
        if server in ready:
            server.handle_request()
        if fd in ready:
            part = os.read(fd, 8192)
            if not part:
                raise AssertionError(f'Child closed stdout before prompt: {buf[-400:]!r}')
            buf.extend(part)
    return bytes(buf)


class CodeMode(unittest.TestCase):
    def drive(self, root, server, provider, model, path):
        url = f'http://127.0.0.1:{server.server_port}{path}'
        env = {'HOME': str(root), 'PATH': '/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin',
               'FIRE_API_KEY': 'loopback-only', 'FIRE_API_URL': url, 'TERM': 'dumb', 'NO_COLOR': '1',
               'FIRE_CODE_PEEK_LINES': '1'}
        cmd = [FIREC, 'code', 'normal', '--provider', provider, '--model', model,
               '--max-model-calls', '3', '--max-run-tool-calls', '2']
        master, slave = pty.openpty()
        try:
            tty.setraw(slave)
            with subprocess.Popen(cmd, cwd=root, env=env, stdin=slave, stderr=slave,
                                  stdout=subprocess.PIPE, start_new_session=True) as proc:
                try:
                    self.assertTrue(receive(master, server).endswith(b'fire> '))
                    os.write(master, b'Inspect the two fields.\n')
                    # Approve just this complete request, never a suffix or a second read.
                    self.assertEqual(receive(master, server), APPROVAL)
                    os.write(master, b'y\n')
                    log = receive(master, server)
                    self.assertTrue(log.endswith(b'fire> '), log)
                    os.write(master, b'/quit\n')
                    out, _ = proc.communicate(timeout=10)
                    self.assertEqual(proc.returncode, 0, log)
                    self.assertEqual(out.strip(), b'done', log)
                finally:
                    if proc.poll() is None:
                        os.killpg(proc.pid, signal.SIGKILL)
                        tty.tcflush(slave, tty.TCIOFLUSH)  # On macOS, unread output keeps a killed child from exiting.
        finally:
            os.close(slave)
            os.close(master)

    def check_pair(self, provider, call, result, expected):
        ident, code, projection = expected
        if provider == 'openai-chat':
            call, = call['tool_calls']
            self.assertEqual((result['role'], result['tool_call_id']), ('tool', ident))
            args, output = json.loads(call['function']['arguments']), result['content']
            name = call['function']['name']
        elif provider == 'anthropic':
            call, = call['content']
            result, = result['content']
            self.assertEqual((result['type'], result['tool_use_id']), ('tool_result', ident))
            name, args, output = call['name'], call['input'], result['content']
        elif provider == 'google':
            self.assertEqual((result['type'], result['call_id'], result['name']),
                             ('function_result', ident, 'codemode'))
            part, = result['result']
            name, args, output = call['name'], call['arguments'], part['text']
        else:
            self.assertEqual((result['type'], result['call_id']), ('function_call_output', ident))
            name, args, output = call['name'], json.loads(call['arguments']), result['output']
        self.assertEqual(call['call_id' if provider == 'openai' else 'id'], ident)
        self.assertEqual((name, args), ('codemode', {'code': code}))
        self.assertEqual(output.partition('\n[runtime: ')[0], projection)

    def check_route(self, provider, model, path):
        with tempfile.TemporaryDirectory() as work, HTTPServer(('127.0.0.1', 0), Endpoint) as server:
            root = Path(work)
            server.fixture = root / 'fixture.txt'
            server.fixture.write_text('first=314159\n' + (SENTINEL + '\n') * 400 + CALLS[1][2])
            server.provider, server.requests = provider, []
            self.drive(root, server, provider, model, path)
        self.assertEqual(len(server.requests), 3)
        for step, (target, body) in enumerate(server.requests):
            self.assertEqual((target, body['model']), (path, model))
            tools = [t['function'] if provider == 'openai-chat' else t for t in body['tools']]
            key = 'input_schema' if provider == 'anthropic' else 'parameters'
            schemas = {t['name']: t[key] for t in tools}
            self.assertEqual(schemas['codemode']['required'], ['code'])
            self.assertEqual(schemas['codemode']['properties']['code']['type'], 'string')
            self.assertEqual(schemas['read_file']['required'], ['path'])
            # No intermediate file content, duplicate output or early second field.
            wire = json.dumps(body)
            self.assertIn('peek(', next(t['description'] for t in tools if t['name'] == 'codemode'))
            self.assertNotIn(SENTINEL, wire)
            history = body.get('input', body.get('messages'))
            for i, expected in enumerate(CALLS):
                self.assertEqual(wire.count(json.dumps(expected[2])[1:-1]), int(i < step))
                if i < step:
                    pos = len(history) - 2 * (step - i)
                    self.check_pair(provider, history[pos], history[pos + 1], expected)

    def test_peek_limits_and_utf8(self):
        with tempfile.TemporaryDirectory() as work:
            fixture = Path(work) / 'wide.txt'
            data = 'a' * 767 + 'é' + 'b' * 1000
            fixture.write_text(data)
            def run(code):
                return subprocess.run([FIREC, 'code', '--local', code], cwd=work, text=True,
                                      env={'HOME': work, 'PATH': '/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin'},
                                      capture_output=True, timeout=15)
            result = run('let a := peek("wide.txt"); print(len(a))')
            self.assertEqual(result.stdout, 'a: ' + 'a' * 767 + '[... more]\n1769\n')
            for invalid in ('peek("wide.txt")', 'print(peek("wide.txt"))', 'let a := peek("../wide.txt")',
                            'let a := peek("wide.txt", "bad")',
                            ';'.join(['let a := peek("wide.txt")'] * 9)):
                self.assertNotEqual(run(invalid).returncode, 0)

    def test_text_projections_and_budgets(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            src = (
                '# header\n'
                'x = 1\n'
                'y = 2\n'
                'def alpha():\n'
                '    return "one"\n'
                'class Beta:\n'
                '    pass\n'
                'z = 3\n'
                'def gamma():\n'
                '    hit = 42\n'
                '    return hit\n'
                'end_line\n'
            )
            (root / 'mod.py').write_text(src)
            (root / 'a.env').write_text('K1="aa11"\n')
            (root / 'b.env').write_text("K2='bb22'\n")
            (root / 'c.env').write_text('K3=cc33\n')
            (root / 'd.env').write_text('K4=dd44\n')

            def run(code, eval_mode=False, stdin_text=None):
                env = {'HOME': work, 'PATH': '/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin'}
                if eval_mode:
                    cmd = [FIREC, 'code', '--eval', code] + (['--stdin'] if stdin_text is not None else [])
                else:
                    cmd = [FIREC, 'code', '--local', code]
                return subprocess.run(cmd, cwd=work, env=env, input=stdin_text, text=True,
                                      capture_output=True, timeout=15)

            # outline: 0-based line numbers for structural declarations/headings
            r = run('print(outline(input))', eval_mode=True, stdin_text=src)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, '0:# header\n3:def alpha():\n5:class Beta:\n8:def gamma():\n\n')

            # grepn: 0-based line numbers for literal matches
            r = run('print(grepn(input, "def "))', eval_mode=True, stdin_text=src)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, '3:def alpha():\n8:def gamma():\n\n')

            # around: merged overlapping hunks & -- separator for disjoint hunks
            r = run('print(around(input, "def ", 1))', eval_mode=True, stdin_text=src)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(
                r.stdout,
                '2:y = 2\n3:def alpha():\n4:    return "one"\n--\n7:z = 3\n8:def gamma():\n9:    hit = 42\n\n',
            )
            r = run('print(around(input, "alpha", 3))', eval_mode=True, stdin_text=src)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotIn('--', r.stdout)

            # tail: normal, > line_count, 0, no trailing LF
            r = run('print(tail(input, 2))', eval_mode=True, stdin_text='l0\nl1\nl2\n')
            self.assertEqual(r.stdout, 'l1\nl2\n\n')
            r = run('emit(tail(input, 99))', eval_mode=True, stdin_text='a\nb')
            self.assertEqual(r.stdout, 'a\nb')
            r = run('emit(tail(input, 0))', eval_mode=True, stdin_text='a\nb\n')
            self.assertEqual(r.stdout, '')

            # peek(path, n): explicit line limit overrides default 8; 0 saves silently
            r = run('let p := peek("mod.py", 2); print(line_count(p))')
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, 'p: # header\nx = 1\n[... more]\n12\n')
            r = run('let p := peek("mod.py", 0); print(line_count(p))')
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, '12\n')
            # Newline-separated statements work without trailing semicolons; same-line without ; still rejected
            r = run('print("one")\nprint("two")', eval_mode=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, 'one\ntwo\n')
            r = run('print("one") print("two")', eval_mode=True)
            self.assertNotEqual(r.returncode, 0)

            # Separated IO (<=8) vs pure call budget (<=32 total): 4 reads + 10 pure helpers PASS
            code_many_pure = (
                'let a := read_file("a.env"); let b := read_file("b.env"); '
                'let c := read_file("c.env"); let d := read_file("d.env"); '
                'let v1 := trim(lookup(a,"K1")); let v2 := trim(lookup(b,"K2")); '
                'let v3 := trim(lookup(c,"K3")); let v4 := trim(lookup(d,"K4")); '
                'print(cat(cat(v1,v2),cat(v3,v4)))'
            )
            r = run(code_many_pure)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, '"aa11"\'bb22\'cc33dd44\n')

            # Truncation caps on outline/grepn
            many_defs = ''.join(f'def f{i}(): pass\n' for i in range(80))
            r = run('print(outline(input))', eval_mode=True, stdin_text=many_defs)
            self.assertIn('[... more]\n', r.stdout)
            self.assertEqual(r.stdout.splitlines()[0], '0:def f0(): pass')
            r = run('print(grepn(input, "def "))', eval_mode=True, stdin_text=many_defs)
            self.assertIn('[... more]\n', r.stdout)

            # asymmetric around(s, q, before, after): -0/+2 has no pre-context lines
            r = run('print(around(input, "def alpha", 0, 2))', eval_mode=True, stdin_text=src)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, '3:def alpha():\n4:    return "one"\n5:class Beta:\n\n')
            r = run('print(around(input, "def alpha", 0, 65))', eval_mode=True, stdin_text=src)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('3:def alpha():\n', r.stdout)
            for bad in ('print(around(input, "alpha", 41, 0))', 'print(around(input, "alpha", 0, 81))',
                        'print(around(input, "alpha"))'):
                self.assertNotEqual(run(bad, eval_mode=True, stdin_text=src).returncode, 0, bad)

            # kv(s, key): inline log tokens, composition, word boundary, == rejection, quotes, errors
            log_line = '2026-12-20T10:05:01Z ERROR module=mod_abc code=E123 phase=link\n'
            r = run('print(kv(input, "module"))\nprint(kv(input, "code"))', eval_mode=True, stdin_text=log_line)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, 'mod_abc\nE123\n')
            r = run('emit(kv(around(input, "def gamma", 0, 3), "hit"))', eval_mode=True, stdin_text=src)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, '42')
            r = run('emit(kv(input, "code"))', eval_mode=True, stdin_text='foo_code=1 code=2\n')
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, '2')
            r = run('emit(kv(input, "x"))', eval_mode=True, stdin_text='if x == 1:\n    x = 7\n')
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, '7')
            r = run('print(kv(input, "STAGE_ID"))\nprint(kv(input, "k"))', eval_mode=True,
                    stdin_text='STAGE_ID = "ab12"\nmeta k=\'xy34\'; end\n')
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, 'ab12\nxy34\n')
            for bad_src, bad_key in (('code=1 code=2\n', 'code'), ('foo=bar\n', 'code'),
                                     ('code= \n', 'code'), ('a=1\n', 'a='), ('a=1\n', 'a b')):
                r = run(f'emit(kv(input, "{bad_key}"))', eval_mode=True, stdin_text=bad_src)
                self.assertNotEqual(r.returncode, 0, (bad_src, bad_key))

            # Malformed nested calls must fail cleanly (returncode > 0), never SIGSEGV (-11).
            for bad_nested in ('print(tail(input, "bad"))', 'print(grep(unbound, "x"))',
                               'print(around(input, "x"))'):
                r = run(bad_nested, eval_mode=True, stdin_text=src)
                self.assertGreater(r.returncode, 0, (bad_nested, r.returncode, r.stderr))

            # Single-quoted string literals, escapes, empty string, unclosed string.
            r = run("print('hello')", eval_mode=True)
            self.assertEqual((r.returncode, r.stdout), (0, 'hello\n'))
            r = run("let p := peek('mod.py', 0); print(kv(around(p, 'def gamma', 0, 3), 'hit'))")
            self.assertEqual((r.returncode, r.stdout), (0, '42\n'), r.stderr)
            r = run(r"emit('a\'b\\c\nd')", eval_mode=True)
            self.assertEqual((r.returncode, r.stdout), (0, "a'b\\c\nd"), r.stderr)
            r = run("emit('')", eval_mode=True)
            self.assertEqual((r.returncode, r.stdout), (0, ''), r.stderr)
            r = run("print('abc", eval_mode=True)
            self.assertGreater(r.returncode, 0, (r.returncode, r.stderr))

            # + string concatenation (including chained and malformed RHS)
            r = run("print('a' + ' ' + 'b')", eval_mode=True)
            self.assertEqual((r.returncode, r.stdout), (0, 'a b\n'), r.stderr)
            r = run("let p := peek('mod.py', 0); print('hit=' + kv(around(p, 'def gamma', 0, 3), 'hit'))")
            self.assertEqual((r.returncode, r.stdout), (0, 'hit=42\n'), r.stderr)
            r = run("print('1' + '2' + '3' + '4')", eval_mode=True)
            self.assertEqual((r.returncode, r.stdout), (0, '1234\n'), r.stderr)
            r = run("print('a' + grep(unbound, 'x'))", eval_mode=True)
            self.assertGreater(r.returncode, 0, (r.returncode, r.stderr))

            # Comma-separated let bindings (and strict rejection of trailing/non-let commas)
            r = run("let a=peek('a.env',0), b=peek('b.env',0); print(lookup(a,'K1') + ' ' + lookup(b,'K2'))")
            self.assertEqual((r.returncode, r.stdout), (0, '"aa11" \'bb22\'\n'), r.stderr)
            for bad_comma in ("let a=peek('a.env',0),", "print('a'), print('b')"):
                r = run(bad_comma)
                self.assertGreater(r.returncode, 0, (bad_comma, r.returncode, r.stderr))

            # Directory fgrep security (no dotfiles/symlinks/traversal) and no-match continuation
            (root / 'sub').mkdir()
            (root / 'sub' / 'nested.py').write_text('def drain_inflight(): pass\n')
            (root / '.secret.py').write_text('drain_inflight secret\n')
            (root / 'evil.py').symlink_to('/etc/hosts')
            r = run("print(fgrep('.', 'drain_inflight'))")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('sub/nested.py:1:def drain_inflight(): pass\n', r.stdout)
            self.assertNotIn('.secret.py', r.stdout)
            self.assertNotIn('evil.py', r.stdout)
            r = run("print(fgrep('sub', 'drain_inflight'))")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, 'sub/nested.py:1:def drain_inflight(): pass\n\n')
            r = run("print(fgrep('.', 'NO_SUCH_NEEDLE'))")
            self.assertEqual((r.returncode, r.stdout), (0, '\n'), r.stderr)
            for bad_dir in ("print(fgrep('../', 'a'))", "print(fgrep('/etc', 'root'))"):
                r = run(bad_dir)
                self.assertGreater(r.returncode, 0, (bad_dir, r.returncode, r.stderr))
            r = run("print(fgrep('mod.py', 'NO_SUCH_NEEDLE')); print('after')")
            self.assertEqual((r.returncode, r.stdout), (0, '\nafter\n'), r.stderr)

            # Multi-arg print, const alias, and actionable JS/Python syntax error hint
            r = run("print('a', 'b', len('xyz'))", eval_mode=True)
            self.assertEqual((r.returncode, r.stdout), (0, 'a b 3\n'), r.stderr)
            r = run("const a = peek('a.env', 0), b = peek('b.env', 0); print(lookup(a, 'K1'), lookup(b, 'K2'))")
            self.assertEqual((r.returncode, r.stdout), (0, '"aa11" \'bb22\'\n'), r.stderr)
            r = run("around(input, 'a', 0, 1).forEach(x)", eval_mode=True, stdin_text=src)
            self.assertGreater(r.returncode, 0, (r.returncode, r.stderr))
            self.assertIn('NOT JS/Python', r.stderr)

            # 24 KiB text file succeeds (<=64 KiB); 70 KiB file is rejected.
            (root / 'big24.txt').write_text('head\n' + 'x' * 24570 + '\n')
            (root / 'big70.txt').write_text('y' * 71680)
            r = run("let b := peek('big24.txt', 1); print(len(b))")
            self.assertEqual((r.returncode, r.stdout), (0, 'b: head\n[... more]\n24576\n'), r.stderr)
            r = run("let b := peek('big70.txt', 1); print(len(b))")
            self.assertGreater(r.returncode, 0, (r.returncode, r.stderr))

    def test_answer_8_quoted_direct(self):
        # 4 quoted/unquoted IDs via answer() return directly with zero follow-up model call.
        class AnswerEndpoint(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                self.server.requests.append(body)
                if len(self.server.requests) > 1:
                    self.send_error(400, 'unexpected follow-up request')
                    return
                code = (
                    'let a := peek("a.env", 0); let b := read_file("b.env"); '
                    'let c := read_file("c.env"); let d := read_file("d.env"); '
                    'answer(lookup(a,"K1"), lookup(b,"K2"), lookup(c,"K3"), lookup(d,"K4"))'
                )
                resp = {'status': 'completed', 'output': [{
                    'type': 'function_call', 'call_id': 'c_ans', 'name': 'codemode',
                    'arguments': json.dumps({'code': code}),
                }]}
                data = json.dumps(resp).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        with tempfile.TemporaryDirectory() as work, HTTPServer(('127.0.0.1', 0), AnswerEndpoint) as server:
            root = Path(work)
            (root / 'a.env').write_text('K1="aa11"\n')
            (root / 'b.env').write_text("K2='bb22'\n")
            (root / 'c.env').write_text('K3=cc33\n')
            (root / 'd.env').write_text('K4=dd44\n')
            server.requests = []
            url = f'http://127.0.0.1:{server.server_port}/v1/responses'
            env = {'HOME': work, 'PATH': '/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin',
                   'FIRE_API_KEY': 'loopback-only', 'FIRE_API_URL': url, 'TERM': 'dumb', 'NO_COLOR': '1'}
            cmd = [FIREC, 'code', 'normal', '--provider', 'openai', '--model', 'gpt-6.3-astra',
                   '--max-model-calls', '3', '--max-run-tool-calls', '4']
            master, slave = pty.openpty()
            try:
                tty.setraw(slave)
                with subprocess.Popen(cmd, cwd=root, env=env, stdin=slave, stderr=slave,
                                      stdout=subprocess.PIPE, start_new_session=True) as proc:
                    try:
                        self.assertTrue(receive(master, server).endswith(b'fire> '))
                        os.write(master, b'Get K1..K4\n')
                        for _ in range(4):
                            b = receive(master, server)
                            self.assertTrue(b.endswith(b'[y/N] '), b)
                            os.write(master, b'y\n')
                        log = receive(master, server)
                        self.assertTrue(log.endswith(b'fire> '), log)
                        os.write(master, b'/quit\n')
                        out, _ = proc.communicate(timeout=10)
                        self.assertEqual(proc.returncode, 0, log)
                        self.assertEqual(out.strip(), b'aa11 bb22 cc33 dd44', log)
                    finally:
                        if proc.poll() is None:
                            os.killpg(proc.pid, signal.SIGKILL)
                            tty.tcflush(slave, tty.TCIOFLUSH)
            finally:
                os.close(slave)
                os.close(master)
            self.assertEqual(len(server.requests), 1)

    def test_answer_path_and_timestamp(self):
        # answer() allows '/' and ':' for paths/timestamps while still rejecting spaces.
        class DirectEndpoint(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                self.server.requests.append(body)
                if len(self.server.requests) == 1:
                    code = self.server.code
                else:
                    resp = {'status': 'completed', 'output': [{
                        'type': 'message', 'role': 'assistant',
                        'content': [{'type': 'output_text', 'text': 'fallback'}],
                    }]}
                    data = json.dumps(resp).encode()
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.send_header('Content-Length', str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                resp = {'status': 'completed', 'output': [{
                    'type': 'function_call', 'call_id': 'c_pt', 'name': 'codemode',
                    'arguments': json.dumps({'code': code}),
                }]}
                data = json.dumps(resp).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        for code, expected_out, expected_reqs in (
            ('answer("src/app.py", "2026-12-20T10:05:01Z")', b'src/app.py 2026-12-20T10:05:01Z', 1),
            ('answer("has space")', b'fallback', 2),
        ):
            with tempfile.TemporaryDirectory() as work, HTTPServer(('127.0.0.1', 0), DirectEndpoint) as server:
                server.requests, server.code = [], code
                url = f'http://127.0.0.1:{server.server_port}/v1/responses'
                env = {'HOME': work, 'PATH': '/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin',
                       'FIRE_API_KEY': 'loopback-only', 'FIRE_API_URL': url, 'TERM': 'dumb', 'NO_COLOR': '1'}
                cmd = [FIREC, 'code', 'normal', '--provider', 'openai', '--model', 'gpt-6.3-astra',
                       '--max-model-calls', '3', '--max-run-tool-calls', '4']
                master, slave = pty.openpty()
                try:
                    tty.setraw(slave)
                    with subprocess.Popen(cmd, cwd=work, env=env, stdin=slave, stderr=slave,
                                          stdout=subprocess.PIPE, start_new_session=True) as proc:
                        try:
                            self.assertTrue(receive(master, server).endswith(b'fire> '))
                            os.write(master, b'go\n')
                            log = receive(master, server)
                            self.assertTrue(log.endswith(b'fire> '), log)
                            os.write(master, b'/quit\n')
                            out, _ = proc.communicate(timeout=10)
                            self.assertEqual(proc.returncode, 0, log)
                            self.assertEqual(out.strip(), expected_out, (code, log))
                        finally:
                            if proc.poll() is None:
                                os.killpg(proc.pid, signal.SIGKILL)
                                tty.tcflush(slave, tty.TCIOFLUSH)
                finally:
                    os.close(slave)
                    os.close(master)
                self.assertEqual(len(server.requests), expected_reqs, code)

    def test_chained_edits_and_disk_guard(self):
        # write_file -> edit_file -> edit_file works without intermediate read_file,
        # and an external disk edit between calls is still refused atomically.
        class ChainEndpoint(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                self.server.requests.append(body)
                step = len(self.server.requests)
                if step == 1:
                    code = (
                        'write_file("app.txt", "alpha\\nbeta\\ngamma\\n"); '
                        'edit_file("app.txt", "beta", "BETA"); '
                        'edit_file("app.txt", "gamma", "GAMMA"); '
                        'print("chained-ok")'
                    )
                    resp = {'status': 'completed', 'output': [{
                        'type': 'function_call', 'call_id': 'c1', 'name': 'codemode',
                        'arguments': json.dumps({'code': code}),
                    }]}
                elif step == 2:
                    # External modification happens right before the next edit_file.
                    (self.server.root / 'app.txt').write_text('alpha\nEXTERNAL\nGAMMA\n')
                    resp = {'status': 'completed', 'output': [{
                        'type': 'function_call', 'call_id': 'c2', 'name': 'edit_file',
                        'arguments': json.dumps({'path': 'app.txt', 'old_string': 'alpha', 'new_string': 'ALPHA'}),
                    }]}
                else:
                    out = body['input'][-1]['output']
                    self.server.saw_refused = 'Write refused' in out
                    resp = {'status': 'completed', 'output': [{
                        'type': 'message', 'role': 'assistant',
                        'content': [{'type': 'output_text', 'text': 'done'}],
                    }]}
                data = json.dumps(resp).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        with tempfile.TemporaryDirectory() as work, HTTPServer(('127.0.0.1', 0), ChainEndpoint) as server:
            root = Path(work)
            server.root, server.requests, server.saw_refused = root, [], False
            url = f'http://127.0.0.1:{server.server_port}/v1/responses'
            env = {'HOME': work, 'PATH': '/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin',
                   'FIRE_API_KEY': 'loopback-only', 'FIRE_API_URL': url, 'TERM': 'dumb', 'NO_COLOR': '1'}
            cmd = [FIREC, 'code', 'normal', '--provider', 'openai', '--model', 'gpt-6.3-astra',
                   '--max-model-calls', '5', '--max-run-tool-calls', '8']
            master, slave = pty.openpty()
            try:
                tty.setraw(slave)
                with subprocess.Popen(cmd, cwd=root, env=env, stdin=slave, stderr=slave,
                                      stdout=subprocess.PIPE, start_new_session=True) as proc:
                    try:
                        self.assertTrue(receive(master, server).endswith(b'fire> '))
                        os.write(master, b'chain edits\n')
                        for _ in range(4):
                            b = receive(master, server)
                            self.assertTrue(b.endswith(b'[y/N] '), b)
                            os.write(master, b'y\n')
                        log = receive(master, server)
                        self.assertTrue(log.endswith(b'fire> '), log)
                        os.write(master, b'/quit\n')
                        proc.communicate(timeout=10)
                        self.assertEqual(proc.returncode, 0, log)
                    finally:
                        if proc.poll() is None:
                            os.killpg(proc.pid, signal.SIGKILL)
                            tty.tcflush(slave, tty.TCIOFLUSH)
            finally:
                os.close(slave)
                os.close(master)
            self.assertTrue(server.saw_refused, 'external edit must refuse stale edit_file')
            self.assertEqual((root / 'app.txt').read_text(), 'alpha\nEXTERNAL\nGAMMA\n')

    def test_astra_responses(self):
        self.check_route('openai', 'gpt-6.3-astra', '/v1/responses')

    def test_chat_completions(self):
        self.check_route('openai-chat', 'synthetic-chat', '/v1/chat/completions')

    def test_anthropic_messages(self):
        self.check_route('anthropic', 'synthetic-messages', '/v1/messages')

    def test_google_interactions(self):
        self.check_route('google', 'synthetic-interactions', '/v1beta/interactions')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('firec', type=Path)
    FIREC = str(parser.parse_args().firec.resolve(strict=True))
    unittest.main(argv=[__file__], verbosity=2)
