"""One private compiler per session. Only complete, current builds replace -o."""
import fcntl
import hashlib
import os
from pathlib import Path
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / ".fire-build"
BOOT = ROOT / "bootstrap"
HOST = BUILD / "firelive"
STD = ROOT / "std/std.fire"
LIMIT = 1114113  # add_std in firec keeps the first byte beyond the input buffer.


class Restart(Exception):
    """A new compiler process is required before accepting more requests."""


def stamp(path):
    try:
        s = os.stat(path)
    except OSError:
        return None
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def read_source(path):
    # An editor may replace a file between polls. Never block on a FIFO.
    with open(path, "rb", opener=lambda name, flags: os.open(name, flags | os.O_NONBLOCK)) as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise OSError(f"expected a regular source file: {path}")
        return f.read(LIMIT)


def reserve(output):
    # One advisory byte-range lock per destination. Closing the descriptor
    # releases it even after a crash. Unrelated sessions can run in parallel.
    key = hashlib.sha256(os.fsencode(os.path.realpath(output))).digest()
    offset = int.from_bytes(key[:7], "little")
    fd = os.open(BUILD / "live.lock", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, 1, offset)
    except OSError as e:
        os.close(fd)
        raise OSError(f"cannot reserve output {output}: {e}") from e
    return fd


def compile_request(worker, snapshot, emit):
    try:
        worker.stdin.write(struct.pack("<Q", len(snapshot)))
        worker.stdin.write(snapshot)
        worker.stdin.flush()
        status, length = struct.unpack("<QQ", worker.stdout.read(16))
        if (status > 1 or length > 128 * 1024 * 1024 or
                bool(length) != (emit and not status)):
            raise Restart("invalid compiler response")
        data = worker.stdout.read(length)
        if len(data) != length:
            raise Restart("incomplete compiler response")
        return None if status else data
    except (OSError, struct.error) as e:
        raise Restart("lost connection to the resident compiler") from e


def run(mode, action, source, output, library, solver, target):
    inputs = (source, STD)
    tools = [HOST, BUILD / "firelive.sha256", BUILD / "firec", ROOT / "firec", BOOT / "live/driver.py",
             BOOT / "live/queries.fire", BOOT / "live/host.c", BOOT / "proofcache.c",
             BOOT / "build-live.sh", BOOT / "try/shake.awk", BOOT / "link.sh",
             BOOT / "build-cache.sh"]
    if solver:
        tools.append(solver)

    def toolchain():
        return {path: stamp(path) for path in (*tools, *BOOT.glob("*.fire"))}

    initial = toolchain()
    protected = {s[:2] for s in initial.values() if s}
    dynamic = (*inputs, "fire.lock", BUILD / "firepkg", BUILD / "live.lock")

    def validate_output():
        try:
            s = os.lstat(output)
        except FileNotFoundError:
            return
        key = s.st_dev, s.st_ino
        if (not stat.S_ISREG(s.st_mode) or key in protected or
                any(key == (stamp(path) or ())[:2] for path in dynamic)):
            raise OSError("invalid output path")

    def current():
        if initial != toolchain():
            raise Restart("compiler, helper or solver changed")
        if worker.poll() is not None:
            raise Restart("resident compiler stopped")
        return tuple(map(stamp, inputs))

    def verify(snapshot):
        if current() != snapshot:
            raise OSError("input changed during compilation")

    def process(snapshot):
        if output:
            validate_output()
        text = (read_source(source) + b"\n#std\n" + read_source(STD))[:LIMIT]
        data = compile_request(worker, text, bool(output))
        if data is None:
            return "failed"
        if not output:
            verify(snapshot)
            return "checked"
        # Keep linking on the destination volume so replacement is atomic.
        with tempfile.TemporaryDirectory(dir=os.path.dirname(output), prefix="firec.") as tmp:
            obj = Path(tmp) / "main.o"
            obj.write_bytes(data)
            result = obj
            if not library:
                result = Path(tmp) / "program"
                link = ["/bin/sh", BOOT / "link.sh", "program", obj, result]
                if subprocess.run(link, stdin=subprocess.DEVNULL, stdout=sys.stderr).returncode:
                    return "failed"
            verify(snapshot)
            validate_output()
            os.replace(result, output)
        return "built"

    def request(snapshot=None):
        try:
            result = process(snapshot or current())
        except OSError as e:
            print(f"fire: {e}", file=sys.stderr, flush=True)
            result = "failed"
        print(result, flush=True)

    args = [HOST, BUILD]
    if output:
        validate_output()
        args.append("--emit")
        if target:
            args.append("--" + target)
        if library:
            args.extend(["--lib", library])
    lock = reserve(output) if output else None
    try:
        worker = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  start_new_session=True)
        try:
            if mode == "--watch":
                previous = None
                while True:
                    state = current()
                    if previous != state:
                        previous = state
                        request(state)
                    time.sleep(0.05)
            else:
                for command in sys.stdin.buffer:
                    if command == b"build\n" or (action == "check" and command == b"check\n"):
                        request()
                    else:
                        print('fire: expected "build" on stdin', file=sys.stderr, flush=True)
                        print("failed", flush=True)
        except Restart as e:
            print(f"fire: {e}, restart {mode}", file=sys.stderr, flush=True)
            print("failed", flush=True)
            return 1
        finally:
            try:
                worker.stdin.close()
            except BrokenPipeError:
                pass
            worker.stdout.close()
            try:
                worker.wait(timeout=1)
            except subprocess.TimeoutExpired:
                os.killpg(worker.pid, signal.SIGKILL)
                worker.wait()
    finally:
        if lock is not None:
            os.close(lock)
    return 0


def stop(signum, frame):
    raise SystemExit(128 + signum)


if __name__ == "__main__":
    for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, stop)
    try:
        sys.exit(run(*sys.argv[1:]))
    except OSError as error:
        sys.exit(f"fire: {error}")
