"""Feed a POSIX child without reserving a thread stack for each pipe."""

from __future__ import annotations

import os
import selectors
import subprocess
import time


POLLABLE = os.name == "posix"


class PipeWriter:
    """A single owner checks cancellation and drains any output while writing.

    Only use fresh subprocess pipes. Readiness and direct descriptor access
    cannot be mixed with buffered reads or writes by another consumer.
    """

    def __init__(self, stream, check, readers=()):
        self.stream = stream
        self.check = check
        self.next_check = 0.0
        self.selector = selectors.DefaultSelector()
        try:
            os.set_blocking(stream.fileno(), False)
            self.selector.register(stream, selectors.EVENT_WRITE)
            for reader, consume in readers:
                self.selector.register(reader, selectors.EVENT_READ, consume)
        except BaseException:
            self.selector.close()
            raise

    @property
    def closed(self):
        return self.stream.closed

    def _poll(self):
        now = time.monotonic()
        if now >= self.next_check:
            self.check()
            self.next_check = now + 0.1
        writable = False
        for key, event in self.selector.select(0.1):
            if event & selectors.EVENT_WRITE:
                writable = True
            else:
                block = os.read(key.fd, 65536)
                if block:
                    key.data(block)
                else:
                    self.selector.unregister(key.fileobj)
        return writable

    def write(self, data):
        view = memoryview(data).cast("B")
        pos = 0
        while pos < len(view):
            if self._poll():
                try:
                    pos += os.write(self.stream.fileno(), view[pos:])
                except BlockingIOError:
                    continue
        return pos

    def finish(self):
        """Signal EOF, then receive any last output before waiting for exit."""
        self.selector.unregister(self.stream)
        self.stream.close()
        while self.selector.get_map():
            self._poll()

    def close(self):
        self.selector.close()
        self.stream.close()


def wait_for_exit(process, check, timeout=None):
    """Stay cancellable even when the encoder stalls after closing its pipes."""
    deadline = None if timeout is None else time.monotonic() + timeout
    while True:
        check()
        if deadline is not None and time.monotonic() >= deadline:
            raise subprocess.TimeoutExpired(process.args, timeout)
        try:
            return process.wait(timeout=0.1)
        except subprocess.TimeoutExpired:
            pass
