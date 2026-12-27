"""Requests that run far too long, named in the log with where they are.

On 14-15 Dec 2026 the hub ran at three to five cores' worth for half an hour at a time, until a
restart, while every request it logged had been answered in under half a second: a request that
never ends never reaches the access log, which writes a line as the answer goes. So each request is
noted as it begins and forgotten as it ends, and one still running after STUCK_S gets a line saying
what was asked, how long ago, and the stack of the thread working on it; again every AGAIN_S while
it goes on. The query is left out, as the access log leaves out what was searched for.

Nothing is stopped: a thread can't be, and the line is what tells which code to fix.
"""
import sys
import threading
import time
import traceback

STUCK_S = 20
AGAIN_S = 600
CHECK_EVERY_S = 5
# The innermost frames say where it is; http.server's own outer ones say nothing.
FRAMES = 14


class Watch:
    def __init__(self, write=None, clock=time.monotonic, frames=sys._current_frames,
                 stuck_s=STUCK_S, again_s=AGAIN_S):
        self.write = write or (lambda text: sys.stderr.write(text))
        self.clock = clock
        self.frames = frames
        self.stuck_s = stuck_s
        self.again_s = again_s
        self.lock = threading.Lock()
        self.running = {}  # thread id: [when it began, who, method, path, when last said or None]

    def begin(self, who, method, path):
        """The calling thread has begun answering [method] [path] for [who]."""
        with self.lock:
            self.running[threading.get_ident()] = [self.clock(), who, method, path.partition("?")[0], None]

    def end(self):
        """The calling thread's request is over, answered or not."""
        with self.lock:
            self.running.pop(threading.get_ident(), None)

    def check(self):
        """Says which requests have been running at least stuck_s, each once and then every again_s."""
        now = self.clock()
        due = []
        with self.lock:
            for tid, entry in self.running.items():
                began, _, _, _, said = entry
                if now - began >= self.stuck_s and (said is None or now - said >= self.again_s):
                    entry[4] = now
                    due.append((tid, *entry[:4]))
        if not due:
            return 0
        frames = self.frames()
        for tid, began, who, method, path in due:
            lines = [f"{who} still answering after {int(now - began)} s: {method} {path}"]
            frame = frames.get(tid)
            if frame is not None:
                for row in traceback.format_stack(frame)[-FRAMES:]:
                    lines.extend("    " + part for part in row.rstrip("\n").split("\n"))
            self.write("\n".join(lines) + "\n")
        return len(due)

    def run(self, every=CHECK_EVERY_S):
        while True:
            time.sleep(every)
            try:
                self.check()
            except Exception as e:  # noqa: BLE001 - the watch must outlive anything it reads
                self.write(f"stuck watch: {type(e).__name__}: {e}\n")
