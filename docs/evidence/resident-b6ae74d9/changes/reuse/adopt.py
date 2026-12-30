"""Apply the private direct-adoption trial to an exact driver baseline."""
import hashlib
from pathlib import Path

BASE = "6dae19b60078364e0ffedfc6e3d5db4c7e79e9b580d371edff33f2a599cc0e0d"


def apply(dest):
    path = Path(dest) / "bootstrap/live/driver.py"
    original = path.read_bytes()
    if path.is_symlink() or hashlib.sha256(original).hexdigest() != BASE:
        raise ValueError(f"unexpected adoption baseline {path}")
    source = original.decode("utf-8")

    def replace(old, new):
        nonlocal source
        if source.count(old) != 1:
            raise ValueError(f"missing or ambiguous adoption anchor {old!r}")
        source = source.replace(old, new)

    replace('    def accept_preview(self, guess, data, inputs, result):', '''    def accept_preview(self, guess, data, inputs, result, *, direct=False):''')
    replace('''            if not saved or stamp(path) != saved or path.read_bytes() != image:
                return False
            os.replace(path, result)''', '''            if direct:
                # Nothing about the executable or plan becomes public here.
                # No private rename means the original stamp stays valid.
                return (saved is not None and candidate_stamp(path) == saved and
                        path.read_bytes() == image)
            if not saved or stamp(path) != saved or path.read_bytes() != image:
                return False
            os.replace(path, result)''')
    replace('def read_source(path):', '''def candidate_stamp(path):
    s = os.lstat(path)
    if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or s.st_uid != os.getuid():
        return None
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def read_source(path):''')
    replace('''            tmp = stack.enter_context(tempfile.TemporaryDirectory(dir=os.path.dirname(output), prefix="firec."))
            obj = Path(tmp) / "main.o"
            result = obj if library else Path(tmp) / "program"
            link = ["/bin/sh", BOOT / "link.sh", "program", obj, result]
            pending = None
            before = link_inputs() if plan else None''', '''            tmp = obj = result = link = prepare_error = None
            direct = False

            def prepare():
                nonlocal tmp, obj, result, link
                tmp = stack.enter_context(tempfile.TemporaryDirectory(dir=os.path.dirname(output), prefix="firec."))
                obj = Path(tmp) / "main.o"
                result = obj if library else Path(tmp) / "program"
                link = ["/bin/sh", BOOT / "link.sh", "program", obj, result]

            # A warmed command may hide only private setup behind compilation.
            # Keep the initial link snapshot on the submitting side of the pipe.
            pending = None
            possible = bool(LD_PIPE and plan and plan.command and plan.stub and
                            plan.held is None and os.getenv("FIRE_LIVE_OVERLAP") == "1" and
                            os.getenv("FIRE_CACHE_VERIFY") != "1" and os.getenv("FIRE_LIVE_AHEAD") == "1")
            if not possible:
                prepare()
            before = link_inputs() if plan else None''')
    replace('''            warm = FLOW and plan and plan.command and plan.inputs == before''', '''            warm = FLOW and plan and plan.command and plan.inputs == before
            defer = bool(possible and warm)
            if possible and not defer:
                prepare()''')
    replace('''                nonlocal guess, sdk
                guess = plan.preview(tmp, data, before)''', '''                nonlocal guess, sdk
                if prepare_error is not None:
                    return
                guess = plan.preview(tmp, data, before)''')
    replace('''                nonlocal decision, promoted, accepted
                if before != link_inputs():
                    raise OSError("link inputs changed during compilation")
                if guess and plan.accept_preview(guess, data, before, result):
                    decision = "relink"
                    promoted = stamp(result), guess[2]''', '''                nonlocal direct, result
                nonlocal decision, promoted, accepted
                if prepare_error is not None:
                    raise prepare_error
                if before != link_inputs():
                    raise OSError("link inputs changed during compilation")
                adopting = (defer and awaiting_receipt and guess and len(guess) == 5 and
                            plan.held is None and sdk is None)
                if (guess and (not adopting or guess[1] == Path(tmp) / "linked") and
                        plan.accept_preview(guess, data, before, result, direct=bool(adopting))):
                    decision = "relink"
                    if adopting:
                        direct = True
                        result = guess[1]
                        promoted = guess[3], guess[2]
                    else:
                        promoted = stamp(result), guess[2]''')
    replace('''            if LD_PIPE and ahead:
                preview.prime = lambda: plan.prime(tmp, before, stack, output)
            data = compile_snapshot(text, stage if overlap else None, preview if ahead else None)''', '''            def prime():
                nonlocal prepare_error
                if defer:
                    try:
                        prepare()
                    except OSError as error:
                        # The request has been submitted. Consume the full reply
                        # and staged confirmation before accepting another edit.
                        prepare_error = error
                        return
                plan.prime(tmp, before, stack, output)

            if LD_PIPE and ahead:
                preview.prime = prime
            elif defer:
                prepare()
                defer = False
            awaiting_receipt = True
            data = compile_snapshot(text, stage if overlap else None, preview if ahead else None)
            awaiting_receipt = False
            if prepare_error is not None:
                raise prepare_error''')
    replace('''                if before != link_inputs() or (plan.command and not plan.valid(before)):''', '''                if before != link_inputs() or ((direct or plan.command) and not plan.valid(before)):''')
    replace('''            if promoted and (stamp(result) != promoted[0] or result.read_bytes() != promoted[1]):''', '''            if direct and (plan.held is not None or candidate_stamp(result) != promoted[0]):
                raise OSError("predicted executable identity changed before publication")
            if promoted and (stamp(result) != promoted[0] or result.read_bytes() != promoted[1]):''')
    replace('''            os.replace(result, output)
            if accepted:''', '''            os.replace(result, output)
            if direct:
                plan.obj, plan.digest = data, guess[4]
            if accepted:''')
    replace('''                plan.published = stamp(output)
        return "built"''', '''                plan.published = stamp(output)
            if defer and os.getenv("FIRE_LIVE_ADOPT_STATS") == "1":
                print(f"resident adopt: prepared=1 direct={int(direct)}", file=sys.stderr, flush=True)
        return "built"''')
    compile(source, str(path), "exec")
    path.write_bytes(source.encode("utf-8"))
