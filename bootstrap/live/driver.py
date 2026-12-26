"""One private compiler per session. Only complete, current builds replace -o."""
from contextlib import ExitStack, nullcontext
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


def compile_request(worker, snapshot, emit, stage=None, preview=None):
    try:
        flags = (1 << 63 if stage else 0) | (1 << 62 if preview else 0)
        worker.stdin.write(struct.pack("<Q", len(snapshot) | flags))
        worker.stdin.write(snapshot)
        worker.stdin.flush()
        status, length = struct.unpack("<QQ", worker.stdout.read(16))
        if status == 3 and preview and stage and emit and 0 < length <= 128 * 1024 * 1024:
            # At most one speculative object. It can only prepare a private
            # link. Read the authoritative compiler response unconditionally.
            guess = worker.stdout.read(length)
            if len(guess) != length:
                raise Restart("incomplete link prediction")
            preview(guess)
            status, length = struct.unpack("<QQ", worker.stdout.read(16))
        staged = status == 2 and stage is not None and emit
        if ((status > 1 and not staged) or length > 128 * 1024 * 1024 or
                bool(length) != (emit and status != 1)):
            raise Restart("invalid compiler response")
        data = worker.stdout.read(length)
        if len(data) != length:
            raise Restart("incomplete compiler response")
    except (OSError, struct.error) as e:
        raise Restart("lost connection to the resident compiler") from e
    if staged:
        # Work stays inside the private directory. Drain the receipt even
        # if the linker fails. A bad receipt invalidates this entire session.
        try:
            stage(data)
        finally:
            try:
                if worker.stdout.read(1) != b"\x00":
                    raise Restart("unconfirmed resident object")
            except OSError as e:
                raise Restart("lost resident confirmation") from e
        return data
    return None if status else data


def link_inputs():
    # Check all runtime inputs before compilation and before publication.
    # Track inode and ctime as well as mtime, including editor replacements.
    paths = [BOOT / "console.tbd", ROOT / "bench/levenshtein.m", BOOT / "sys-codec-runtime.sh",
             Path("/usr/local/include"), Path("/usr/local/lib")]
    paths.extend(p for p in (ROOT / "runtime").iterdir() if p.suffix in {".c", ".h", ".m", ".fire"})
    return {p: stamp(p) for p in paths}


def link_dependencies(obj, result, parts, extra=()):
    # Apple's ld -dependency_info records inputs (16), unsuccessfully
    # searched paths (17) and the output (64). Unknown formats disable
    # reuse. Temporary inputs are represented by their actual bytes.
    data = Path(str(obj) + ".deps").read_bytes()
    if not data.startswith(b"\0") or not data.endswith(b"\0"):
        return None
    local = {obj.absolute(), *extra, *(Path(str(obj.absolute()) + ".runtime") / (p + ".o") for p in parts)}
    seen, deps = set(), {}
    published = False
    for entry in data[1:-1].split(b"\0")[1:]:
        if not entry or entry[0] not in (16, 17, 64):
            return None
        path = Path(os.fsdecode(entry[1:]))
        if entry[0] == 64:
            if path != result:
                return None
            published = True
        elif path in local:
            if entry[0] != 16:
                return None
            seen.add(path)
        else:
            info = stamp(path)
            if (info is None) != (entry[0] == 17):
                return None
            deps[path] = info
    return deps if published and seen == local else None


def object_imports(data, require_main=False):
    """Recognize Fire's 64-bit Mach-O symbol layout. Any other format uses nm."""
    # zY and zZ emit __text, build version, symbol and dynamic symbol tables.
    if len(data) < 312:
        return None
    magic, cpu, sub, kind, ncmd, size = struct.unpack_from("<6I", data)
    if ((magic, kind, ncmd, size) != (0xfeedfacf, 1, 4, 280) or
            (cpu, sub) not in ((0x100000c, 0), (0x1000007, 3)) or
            struct.unpack_from("<2I", data, 32) != (25, 152) or
            struct.unpack_from("<2I", data, 184) != (50, 24)):
        return None
    lc, length, symbols, n, strings, count = struct.unpack_from("<6I", data, 208)
    if ((lc, length) != (2, 24) or symbols < 312 or strings != symbols + n * 16 or
            strings + count != len(data) or n > 65536):
        return None
    cmd, size, local, locals_, ext, exports, first, total = struct.unpack_from("<8I", data, 232)
    if ((cmd, size, local, exports) != (11, 80, 0, 1) or locals_ not in (0, 1) or
            ext != locals_ or first != ext + 1 or first + total != n):
        return None
    names = []
    for i in range(n):
        index, flags, value = struct.unpack_from("<IIQ", data, symbols + i * 16)
        if i < first:
            if flags != (270 if i < ext else 271):
                return None
            if require_main and i == ext and (not 0 < index < count or
                                              data[strings + index:strings + index + 6] != b"_main\0"):
                return None
            continue
        if flags != 1 or value or not 0 < index < count:
            return None
        start = strings + index
        end = data.find(b"\0", start, start + 1024)
        if end < 0 or data[start] != 95:
            return None
        names.append(data[start:end])
    return tuple(sorted(names))


def runtime_selection(imports):
    """The part of link.sh's decision affected by a Fire program's imports.

    A changed symbol can still need the same objects and flags. In particular
    ld must see the *new* undefined references. A change between no imports
    and any imports switches from the console stub to the system SDK.
    """
    if imports is None:
        return None
    parts = set()
    for name in imports:
        if name in (b"_printf", b"_putchar", b"_exit", b"_malloc", b"_free", b"_memcpy", b"_memset"):
            continue
        # Secondary prefixes could trigger an additional case in link.sh.
        if b"__gmp" in name or b"_fire_" in name[1:]:
            return None
        for prefix, part in ((b"_fire_heap_", "heap"), (b"_fire_os_", "os"),
                             (b"_fire_disk_", "disk"), (b"_fire_f64_", "float")):
            if name.startswith(prefix) and name[len(prefix):].replace(b"_", b"").isalnum():
                parts.add(part)
                break
        else:
            return None
    return bool(imports), frozenset(parts)


def cache_identity():
    try:
        s = (BUILD / "cache").lstat()
        if stat.S_ISDIR(s.st_mode) and s.st_uid == os.getuid() and stat.S_IMODE(s.st_mode) == 0o700:
            return s.st_dev, s.st_ino
    except OSError:
        pass
    return None


def link_tools(stream):
    """Read only the trusted helper's discovery results before releasing ld."""
    def field():
        buf = bytearray()
        while True:
            ch = stream.read(1)
            if ch == b"\0":
                return os.fsdecode(bytes(buf))
            if not ch:
                raise OSError("incomplete link settings")
            buf.extend(ch)

    developer = field()
    if not developer:
        return None
    sdk_dir, sdk, tools, solver = (field() for _ in range(4))
    paths = [developer, sdk_dir, sdk, tools, "/usr/bin/xcode-select", "/usr/bin/xcrun",
             "/System/Library/CoreServices/SystemVersion.plist", Path(sdk_dir) / "SDKSettings.plist",
             *(Path(tools) / name for name in ("clang", "nm", "ld"))]
    if solver:
        paths.append(solver)
    if os.environ.get("SDKROOT"):
        paths.append(os.environ["SDKROOT"])
    # Only use a plan when the selection resolves to the directory just
    # reported by xcode-select. An unobservable selection uses discovery.
    selected = os.environ.get("DEVELOPER_DIR") or "/var/db/xcode_select_link"
    if selected.rstrip("/").endswith(".app"):
        selected = Path(selected) / "Contents/Developer"
    paths.append(selected)
    values = {Path(p): stamp(p) for p in paths}
    if (None in values.values() or values[Path(selected)] != values[Path(developer)] or
            values[Path(sdk)] != values[Path(sdk_dir)]):
        return None
    return Path(tools) / "ld", values


def system_stub(image, providers=None):
    """Describe only ordinary, strong two-level bindings in a canonical link.

    Parse the public Mach-O load commands, nlist, indirect symbol indices and
    chained imports. Unknown layouts are ineligible. No symbol in this file
    comes from an unlinked object or an unverified cache.
    """
    if len(image) < 32:
        return None
    magic, cpu, sub, kind, count, size, flags, reserved = struct.unpack_from("<8I", image)
    arch = {(0x100000c, 0): b"arm64", (0x1000007, 3): b"x86_64"}.get((cpu, sub))
    if (magic != 0xfeedfacf or not arch or kind != 2 or reserved or count > 128 or
            flags not in (0x200085, 0xa00085) or 32 + size > len(image)):
        return None
    pos = 32
    commands = {}
    section_id, code = 0, {}
    for _ in range(count):
        if pos + 8 > 32 + size:
            return None
        command, length = struct.unpack_from("<II", image, pos)
        if length % 8 or length < 8 or pos + length > 32 + size:
            return None
        if command == 25:  # LC_SEGMENT_64
            if length < 72 or length != 72 + 80 * struct.unpack_from("<I", image, pos + 64)[0]:
                return None
            for section in range(pos + 72, pos + length, 80):
                section_id += 1
                if (providers is not None and
                        image[section:section + 32] == b"__text".ljust(16, b"\0") + b"__TEXT".ljust(16, b"\0") and
                        struct.unpack_from("<I", image, section + 64)[0] == 0x80000400):
                    code[section_id] = struct.unpack_from("<QQ", image, section + 32)
                if (image[section:section + 16].rstrip(b"\0") == b"__interpose" or
                        image[section + 64] == 0xd):  # S_INTERPOSING
                    return None
        else:
            # One LC_LOAD_DYLIB. No weak, lazy, upward or reexport commands.
            if (command in commands or command not in
                    (2, 11, 12, 14, 27, 29, 38, 41, 42, 50, 0x80000028, 0x80000033, 0x80000034)):
                return None
            commands[command] = image[pos:pos + length]
        pos += length
    library = commands.get(12, b"")
    if (pos != 32 + size or len(library) != 56 or library[24:].rstrip(b"\0") != b"/usr/lib/libSystem.B.dylib"
            or len(commands.get(2, b"")) != 24 or len(commands.get(11, b"")) != 80
            or len(commands.get(0x80000034, b"")) != 16):
        return None
    path, timestamp, current, compat = struct.unpack_from("<4I", library, 8)
    if path != 24 or timestamp != 2 or not 0 < compat <= current:
        return None
    symbols, n, strings, length = struct.unpack_from("<4I", commands[2], 8)
    table = struct.unpack("<20I", commands[11])
    first, number = table[6:8]
    indices, total = table[14:16]
    if (not 0 < number <= 4096 or first + number != n or n > 65536 or
            symbols + n * 16 > strings or strings + length > len(image) or
            total > 65536 or indices + 4 * total > len(image)):
        return None
    names = []
    if providers is not None and table[4] + table[5] != first:
        return None
    for i in range(n):
        idx, tag, section, desc, value = struct.unpack_from("<IBBHQ", image, symbols + i * 16)
        if i < first:
            if tag not in (14, 15) or desc not in (0, 16):
                return None  # reject aliases, indirect and weak symbols
            # Fire's native object exports only _main. A strong definition
            # in the image's __TEXT,__text must come from an unchanged
            # runtime object. No archives, dead stripping or weak imports.
            if (providers is not None and i >= table[4] and tag == 15 and not desc and
                    section in code and 0 < idx < length):
                addr, span = code[section]
                start = strings + idx
                end = image.find(b"\0", start, min(strings + length, start + 1024))
                if end <= start or not addr <= value < addr + span:
                    return None
                symbol = image[start:end]
                if symbol.startswith(b"_fire_"):
                    if symbol in providers:
                        return None
                    providers.add(symbol)
            continue
        if (tag, section, desc, value) != (1, 0, 256, 0) or not 0 < idx < length:
            return None
        start = strings + idx
        end = image.find(b"\0", start, min(strings + length, start + 1024))
        if end <= start or image[start] != 95:
            return None
        name = image[start:end]
        if not name.replace(b"_", b"").replace(b"$", b"").isalnum():
            return None
        names.append(name)
    for i in range(total):
        if not first <= struct.unpack_from("<I", image, indices + i * 4)[0] < n:
            return None
    off, size = struct.unpack_from("<II", commands[0x80000034], 8)
    if size < 28 or off + size > len(image):
        return None
    version, _, imports, pool, num, form, encoding = struct.unpack_from("<7I", image, off)
    if ((version, num, form, encoding) != (0, number, 1, 0) or
            imports < 28 or imports + num * 4 > pool or pool > size):
        return None
    bound = []
    for i in range(num):
        record = struct.unpack_from("<I", image, off + imports + 4 * i)[0]
        start = pool + (record >> 9)
        end = image.find(b"\0", off + start, off + min(size, start + 1024))
        if record & 511 != 1 or end <= off + start:
            return None  # ordinary import of the sole library, never weak
        bound.append(image[off + start:end])
    if providers is not None and not providers.isdisjoint(names):
        return None
    if sorted(names) != sorted(bound) or len(set(names)) != number:
        return None

    def dotted(v):
        return f"{v >> 16}.{(v >> 8) & 255}.{v & 255}".encode()

    target = b"[ " + arch + b"-macos ]"
    return (b"--- !tapi-tbd\ntbd-version: 4\ntargets: " + target +
            b"\ninstall-name: '/usr/lib/libSystem.B.dylib'\ncurrent-version: " + dotted(current) +
            b"\ncompatibility-version: " + dotted(compat) + b"\nexports:\n  - targets: " + target +
            b"\n    symbols: [ " + b", ".join(names) + b" ]\n...\n")


def same_bindings(before, after, providers):
    # Lists are sorted and contain only supported undefined symbols.
    # Only locally satisfied references may appear or disappear.
    if before == after:
        return True
    if not providers or len(set(before)) != len(before) or len(set(after)) != len(after):
        return False
    return set(before).symmetric_difference(after) <= providers


def compact_link(argv, obj, parts, stub, providers=None, *, timeout=None):
    # The native linker still processes every relocation and emits the whole
    # executable. This private candidate cannot replace a canonical output.
    try:
        work = obj.parent / "probe"
        work.mkdir(mode=0o700)
        tbd, candidate = work / "libSystem.tbd", work / "program"
        tbd.write_bytes(stub)
        args = list(argv)
        args[args.index("-lSystem")] = tbd
        args[args.index("-o") + 1] = candidate
        trial = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
        if trial.returncode or trial.stderr or trial.stdout:
            return None
        if link_dependencies(obj, candidate, parts, (tbd,)) != {}:
            return None
        image = candidate.read_bytes()
        found = set() if providers is not None else None
        if system_stub(image, found) == stub and found == providers and tbd.read_bytes() == stub:
            return candidate, image
    except (OSError, ValueError):
        pass
    return None


class LinkPlan:
    """One validated native command, kept only in this driver's memory."""

    def __init__(self):
        self.command = self.published = self.stub = None
        self.fast = os.getenv("FIRE_LIVE_FASTLINK") == "1"
        self.bind = self.fast and os.getenv("FIRE_LIVE_BIND") == "1"

    def detail(self, decision):
        if self.fast and os.getenv("FIRE_LIVE_FASTLINK_STATS") == "1":
            print(f"resident fastlink: {decision}", file=sys.stderr, flush=True)

    def arguments(self, obj):
        return [obj.parent / a if isinstance(a, Path) else a for a in self.command]

    def calibrate(self, obj, result, imports):
        # The initial canonical SDK link is authoritative. Accept a new
        # interface only after a second ld run matches every byte.
        previous, self.stub = self.stub, None
        if (not self.fast or self.command.count("-lSystem") != 1 or
                "-dead_strip" in self.command or not imports):
            return
        image = result.read_bytes()
        providers = set() if self.bind else None
        stub = system_stub(image, providers)
        if stub:
            # An import change already forced a fresh SDK link. If it
            # confirms the same strong host bindings under the same plan,
            # the previously calibrated interface itself hasn't changed.
            if previous and previous[1:] == (stub, providers):
                self.stub = (imports, stub, providers)
                self.detail("refreshed")
                return
            probe = compact_link(self.arguments(obj), obj, self.parts, stub, providers)
            if probe and probe[1] == image:
                self.stub = (imports, stub, providers)
        self.detail("calibrated" if self.stub else "ineligible")

    def valid(self, inputs):
        return (self.command is not None and self.inputs == inputs and self.store == cache_identity() and
                all(stamp(p) == value for group in (self.watch, self.deps) for p, value in group.items()))

    def current(self, data, output):
        if (not self.published or data != self.obj or
                stamp(output) != self.published or not os.access(output, os.X_OK)):
            return False
        try:
            with open(output, "rb", opener=lambda path, flags: os.open(
                    path, flags | os.O_NONBLOCK | os.O_NOFOLLOW)) as stream:
                return (stat.S_ISREG(os.fstat(stream.fileno()).st_mode) and
                        hashlib.sha256(stream.read(self.published[2] + 1)).digest() == self.digest and
                        stamp(output) == self.published)
        except OSError:
            return False

    def capture(self, tools, info, obj, result, data, inputs):
        # The sourced link helper is trusted. No flags come from the object,
        # the cache directory, the profile or another process's output files.
        if not tools or not info.endswith(b"\0"):
            return
        ld, watch = tools
        fields = info[:-1].split(b"\0")
        if len(fields) < 3:
            return
        selected, symbols, *args = fields
        selected = selected.split()
        if not set(selected) <= {b"heap", b"os", b"float", b"disk"}:
            return
        imports = tuple(sorted(symbols.splitlines()))
        selection = runtime_selection(imports)
        if (selection is None or selection[1] != {p.decode() for p in selected} or
                object_imports(data, self.bind) != imports):
            return
        directory = Path(str(obj) + ".runtime")
        parts = {p.decode(): directory / (p.decode() + ".o") for p in selected}
        # Only these operands are request-local. Do not use substring or
        # shell replacements. Rebind exact operands to the new private dir.
        local = {os.fsencode(p): p.relative_to(obj.parent)
                 for p in (obj, result, Path(str(obj) + ".deps"), *parts.values())}
        if any(args.count(p) != 1 for p in local):
            return
        command = [str(ld), *(local.get(arg, os.fsdecode(arg)) for arg in args)]
        deps = link_dependencies(obj, result, parts)
        store = cache_identity()
        if deps is None or not store:
            return
        self.parts = {k: p.read_bytes() for k, p in parts.items()}
        self.digest = hashlib.sha256(result.read_bytes()).digest()
        self.selection, self.store, self.inputs = selection, store, inputs
        self.deps, self.watch = deps, watch
        self.obj, self.command = data, command
        self.calibrate(obj, result, imports)

    def preview(self, tmp, data, inputs):
        # Never mutate a link plan on a prediction. Use only the calibrated
        # compact command, without shell fallback or releasing diagnostics.
        try:
            if not self.stub or data == self.obj or not self.valid(inputs):
                return None
            imports = object_imports(data, self.bind)
            if (runtime_selection(imports) != self.selection or
                    not same_bindings(self.stub[0], imports, self.stub[2])):
                return None
            work = Path(tmp) / "prediction"
            work.mkdir(mode=0o700)
            obj = work / "main.o"
            obj.write_bytes(data)
            if self.parts:
                directory = Path(str(obj) + ".runtime")
                directory.mkdir(mode=0o700)
                for part, body in self.parts.items():
                    (directory / (part + ".o")).write_bytes(body)
            result = compact_link(self.arguments(obj), obj, self.parts, self.stub[1], self.stub[2],
                                  timeout=0.25)
            if result and obj.read_bytes() == data:
                path, image = result
                return data, path, image, stamp(path)
        except (ValueError, OSError, subprocess.TimeoutExpired):
            pass
        return None

    def accept_preview(self, guess, data, inputs, result):
        if not guess or guess[0] != data or not self.valid(inputs):
            return False
        _, path, image, saved = guess
        try:
            if not saved or stamp(path) != saved or path.read_bytes() != image:
                return False
            os.replace(path, result)
        except OSError:
            return False
        self.published = None
        self.obj = data
        self.digest = hashlib.sha256(image).digest()
        return True

    def link(self, pending, link, obj, result, data, output, inputs):
        if not pending and self.valid(inputs):
            if self.current(data, output):
                return "reuse"
            imports = object_imports(data, self.bind)
            if runtime_selection(imports) == self.selection:
                self.published = None
                obj.write_bytes(data)
                directory = Path(str(obj) + ".runtime")
                if self.parts:
                    directory.mkdir(mode=0o700)
                    for part, body in self.parts.items():
                        (directory / (part + ".o")).write_bytes(body)
                argv = self.arguments(obj)
                attempted = self.stub and same_bindings(self.stub[0], imports, self.stub[2])
                if attempted:
                    compact = compact_link(argv, obj, self.parts, self.stub[1], self.stub[2])
                    if compact:
                        candidate, image = compact
                        os.replace(candidate, result)
                        self.digest = hashlib.sha256(image).digest()
                        self.obj = data
                        self.detail("bound" if self.stub[0] != imports else "linked")
                        return "relink"
                    self.stub = None
                    self.detail("fallback")
                if subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=sys.stderr).returncode:
                    self.command = None
                    return "failed"
                if link_dependencies(obj, result, self.parts) != self.deps:
                    self.command = None
                    raise OSError("link dependencies changed during compilation")
                self.digest = hashlib.sha256(result.read_bytes()).digest()
                if not attempted:
                    self.calibrate(obj, result, imports)
                self.obj = data
                return "relink"
        self.command = self.published = self.stub = None
        obj.write_bytes(data)
        Path(str(obj) + ".runtime").mkdir(mode=0o700)
        with nullcontext(pending) if pending else subprocess.Popen(
                [*link, "--await-plan"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as helper:
            tools = link_tools(helper.stdout)
            info, _ = helper.communicate(b"ready\n")
            if helper.returncode:
                return "failed"
        try:
            self.capture(tools, info, obj, result, data, inputs)
        except OSError:
            self.command = None
        return "full"


def run(mode, action, source, output, library, solver, target):
    inputs = (source, STD)
    plan = (LinkPlan() if output and not library and sys.platform == "darwin" and
            (os.getenv("FIRE_LIVE_LINK") == "1" or os.getenv("FIRE_LIVE_FASTLINK") == "1") and
            os.getenv("FIRE_CACHE", "1") == "1" else None)
    tools = [HOST, BUILD / "firelive.sha256", BUILD / "firec", ROOT / "firec", BOOT / "live/driver.py",
             BOOT / "proofcache.c", BOOT / "build-live.sh", BOOT / "try/shake.awk", BOOT / "link.sh",
             BOOT / "build-cache.sh", BUILD / "resident-profile", ROOT / "bench/resident_profile.py",
             ROOT / "bench/resident_variants/emit.fire", ROOT / "bench/resident_variants/scan.fire",
             ROOT / "bench/resident_variants/front.fire", ROOT / "bench/resident_variants/tokens.fire",
             BOOT / "live/emit.py"]
    if solver:
        tools.append(solver)

    def toolchain():
        live = (p for p in (BOOT / "live").iterdir() if p.suffix in {".c", ".h", ".fire"})
        return {path: stamp(path) for path in (*tools, *BOOT.glob("*.fire"), *live)}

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

    # Audit the whole path through parsing, proofs and native code. Use
    # the same source bytes (including #std), target, export and worker
    # settings, but a fresh compiler with no incremental protocol.
    def compile_snapshot(text, stage=None, preview=None):
        data = compile_request(worker, text, bool(output), stage, preview)
        if os.getenv("FIRE_CACHE_VERIFY") == "1":
            fresh = subprocess.run([BUILD / "firec", *flags], input=text, capture_output=True)
            if fresh.returncode != int(data is None):
                sys.stderr.buffer.write(fresh.stderr)
                raise Restart("cache verification failed, compiler verdicts differ")
            if data is not None and output and data != fresh.stdout:
                at = next((i for i, (a, b) in enumerate(zip(data, fresh.stdout)) if a != b),
                          min(len(data), len(fresh.stdout)))
                raise Restart(f"cache verification failed, object differs at byte {at}")
        return data

    def process(snapshot):
        if output:
            validate_output()
        text = (read_source(source) + b"\n#std\n" + read_source(STD))[:LIMIT]
        if not output:
            if compile_snapshot(text) is None:
                return "failed"
            verify(snapshot)
            return "checked"
        # Keep linking on the destination volume so replacement is atomic.
        with ExitStack() as stack:
            tmp = stack.enter_context(tempfile.TemporaryDirectory(dir=os.path.dirname(output), prefix="firec."))
            obj = Path(tmp) / "main.o"
            result = obj if library else Path(tmp) / "program"
            link = ["/bin/sh", BOOT / "link.sh", "program", obj, result]
            pending = None
            before = link_inputs() if plan else None
            if not library and sys.platform == "darwin" and not (plan and plan.valid(before)):
                # Only discover the SDK and toolchain before the object is
                # ready. Closing stdin on error cancels the link and reaps it.
                pending = stack.enter_context(subprocess.Popen(
                    [*link, "--await-plan" if plan else "--await-object"], stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE if plan else sys.stderr))
            decision = guess = promoted = None

            def preview(data):
                nonlocal guess
                guess = plan.preview(tmp, data, before)
                if os.getenv("FIRE_LIVE_AHEAD_STATS") == "1":
                    print("resident prediction:", "linked" if guess else "declined", file=sys.stderr, flush=True)

            def stage(data):
                nonlocal decision, promoted
                if before != link_inputs():
                    raise OSError("link inputs changed during compilation")
                if guess and plan.accept_preview(guess, data, before, result):
                    decision = "relink"
                    promoted = stamp(result), guess[2]
                    if os.getenv("FIRE_LIVE_AHEAD_STATS") == "1":
                        print("resident prediction: matched", file=sys.stderr, flush=True)
                else:
                    decision = plan.link(pending, link, obj, result, data, output, before)

            overlap = (plan and not pending and os.getenv("FIRE_LIVE_OVERLAP") == "1"
                       and os.getenv("FIRE_CACHE_VERIFY") != "1")
            ahead = overlap and plan.stub and os.getenv("FIRE_LIVE_AHEAD") == "1"
            data = compile_snapshot(text, stage if overlap else None, preview if ahead else None)
            if data is None:
                return "failed"
            if plan:
                if decision is None:
                    stage(data)
                elif os.getenv("FIRE_LIVE_OVERLAP_STATS") == "1":
                    print("resident link: confirmed", file=sys.stderr, flush=True)
                if decision == "failed":
                    return "failed"
                if before != link_inputs() or (plan.command and not plan.valid(before)):
                    plan.command = None
                    raise OSError("link inputs changed during compilation")
                if os.getenv("FIRE_LIVE_LINK_STATS") == "1":
                    print(f"resident link: {decision}", file=sys.stderr, flush=True)
                if decision == "reuse":
                    verify(snapshot)
                    validate_output()
                    if stamp(output) != plan.published:
                        raise OSError("output changed during compilation")
                    return "built"
            else:
                obj.write_bytes(data)
                if pending:
                    pending.communicate(b"ready\n")
                    if pending.returncode:
                        return "failed"
                elif not library and subprocess.run(link, stdin=subprocess.DEVNULL, stdout=sys.stderr).returncode:
                    return "failed"
            verify(snapshot)
            validate_output()
            if promoted and (stamp(result) != promoted[0] or result.read_bytes() != promoted[1]):
                raise OSError("predicted executable changed before publication")
            os.replace(result, output)
            if plan and plan.command:
                plan.published = stamp(output)
        return "built"

    def request(snapshot=None):
        try:
            result = process(snapshot or current())
        except OSError as e:
            print(f"fire: {e}", file=sys.stderr, flush=True)
            result = "failed"
        print(result, flush=True)

    args = [HOST, BUILD]
    flags = ["--check"]
    if output:
        validate_output()
        flags = ["--" + target] if target else []
        if library:
            flags.extend(["--lib", library])
        args.extend(["--emit", *flags])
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
