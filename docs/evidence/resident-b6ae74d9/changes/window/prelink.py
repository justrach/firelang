"""Move only private ld execution earlier. All publication and confirmation checks stay on their original path."""
import hashlib,sys
from pathlib import Path
expected='6dae19b60078364e0ffedfc6e3d5db4c7e79e9b580d371edff33f2a599cc0e0d'
def apply(root):
    path=Path(root)/'bootstrap/live/driver.py'
    if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest()!=expected:
        raise ValueError('expected unmodified driver')
    s=path.read_text()
    def put(a,b):
        nonlocal s
        if s.count(a)!=1:raise ValueError(a)
        s=s.replace(a,b)
    put('    def finish(self, data):\n        try:\n            if self.held is not None', '''    def finish(self, data):
        try:
            if self.start(data):
                return self.collect(data)
        finally:
            self.close()

    def start(self, data):
        try:
            if self.held is not None''')
    put('            self.write = None\n            if self.events is not None and self.events.queue is not None:', '''            self.write = None
            return True
        except (OSError, ValueError, subprocess.SubprocessError, struct.error):
            return False

    def collect(self, data):
        try:
            if self.write is not None or self.proc is None:
                return None
            if self.events is not None and self.events.queue is not None:''')
    put('        self.deferred = None\n        self.hold_inputs', '        self.deferred = self.running = None\n        self.hold_inputs')
    put('''    def finish_deferred(self, tmp, inputs, output):
        # Only the promoted plan reaches this point. Work stays on the
        # clock, after the next source was sent and before reading its guess.''','''    def cancel_deferred(self):
        if self.running is not None:
            resources, _ = self.running
            self.running = None
            resources.close()

    def launch_deferred(self, directory):
        # No authorization here. Own an isolated linker and directory until
        # abandonment, session exit, or validation by the promoted plan.
        if (self.deferred is None or self.running is not None or self.held is not None or
                LINK_STORE or self.hold_inputs or self.pipe_token is not None or
                self.direct_token is not None):
            return
        data, image, state = self.deferred
        try:
            if (not data or not image or self.calibration_state() != state or
                    self.inputs != link_inputs() or not self.valid(self.inputs)):
                return
            with ExitStack() as resources:
                work = resources.enter_context(tempfile.TemporaryDirectory(dir=directory, prefix="firecal."))
                trial = LinkPlan()
                trial.command = list(self.command)
                trial.parts = dict(self.parts)
                trial.stub = self.stub
                child = WaitingLink(trial, Path(work) / "main.o")
                resources.callback(child.close)
                if child.start(data):
                    # Reap during idle time even if no next command arrives.
                    # The background task only waits for this child. Collection
                    # still checks both streams and the actual exit code.
                    import threading
                    proc = child.proc
                    def reap():
                        try:
                            proc.wait(timeout=0.25)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            proc.wait()
                    waiter = threading.Thread(target=reap, daemon=True)
                    try:
                        waiter.start()
                    except RuntimeError:
                        return
                    resources.callback(waiter.join)
                    self.running = resources.pop_all(), child
                    self.defer_detail("in flight")
        except (OSError, ValueError, subprocess.SubprocessError, struct.error):
            self.cancel_deferred()

    def deferred_probe(self, tmp, image, data):
        if self.running is None:
            return self.probe_pipe(Path(tmp) / "main.o", image, self.stub, data=data)
        _, child = self.running
        # The linker should be quiet. A blocked writer times out and
        # causes the same ordinary discovery as any failed probe.
        child.proc.wait(timeout=0.25)
        product = child.collect(data)
        self.defer_detail("collected")
        return bool(product and product[1] == image)

    def finish_deferred(self, tmp, inputs, output):
        # Check both sides of collection on the promoted plan. A speculative
        # trial is never sufficient to create a route, even on exact bytes.''')
    put('                    self.probe_pipe(Path(tmp) / "main.o", image, self.stub, data=data) and',
        '                    self.deferred_probe(tmp, image, data) and')
    put('            pass\n        # Force ordinary discovery.', '            pass\n        finally:\n            self.cancel_deferred()\n        # Force ordinary discovery.')
    put('    def release_inputs(self):\n        if self.held', '    def release_inputs(self):\n        self.cancel_deferred()\n        if self.held')
    put('                    sdk = plan.sdk_preview(tmp, data, before)', '''                    sdk = plan.sdk_preview(tmp, data, before)
                    if sdk and sdk[0].deferred is not None:
                        candidate = sdk[0]
                        # The candidate owns its resources only upon actual
                        # promotion. Otherwise they belong to this request.
                        def abandoned():
                            if plan is not candidate:
                                candidate.cancel_deferred()
                        stack.callback(abandoned)
                        candidate.launch_deferred(Path(tmp).parent)''')
    compile(s,str(path),'exec')
    path.write_text(s)
if __name__=='__main__':apply(Path(sys.argv[1]).resolve())
