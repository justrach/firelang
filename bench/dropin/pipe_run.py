"""Run a differential case with byte input and concurrent output capture."""
from concurrent.futures import ThreadPoolExecutor
import os
import select
import subprocess
import sys


def run_with_input(argv, *, input, **options):
    # On macOS a blocking write after poll() reports writable can still
    # stall communicate() when the pipe is small. A program may write more
    # than a pipe of output before it reads stdin, or never read it at all.
    if sys.platform != 'darwin' or not input or len(input) <= select.PIPE_BUF:
        return subprocess.run(argv, input=input, **options)
    read_fd, write_fd = os.pipe()

    def feed():
        try:
            with os.fdopen(write_fd, 'wb') as writer:
                writer.write(input)
        except BrokenPipeError:
            pass  # An early exit is legal, just as in subprocess.run.

    # Keep the normal capture and timeout logic. Close our reader before
    # joining the writer, including when the child times out.
    with ThreadPoolExecutor(1) as pool, os.fdopen(read_fd, 'rb') as reader:
        sent = pool.submit(feed)
        done = subprocess.run(argv, stdin=reader, **options)
    sent.result()
    return done
