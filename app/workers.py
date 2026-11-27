"""Bounded background cycles with observable progress and retry after exceptions."""
import threading
import time


class Worker:
    def __init__(self, name, action, interval):
        self.name, self.action, self.interval = name, action, interval
        self.started = self.progress = time.monotonic()
        self.success_progress = self.started
        self.last_success = 0
        self.failures = 0
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, name=name, daemon=True)

    def cycle(self):
        try:
            self.action()
        except Exception as error:
            self.failures += 1
            # Exception messages can include private URLs or connection strings.
            print(f'Background {self.name} retry needed [{type(error).__name__}]', flush=True)
        else:
            self.failures = 0
            self.last_success = time.time()
            self.success_progress = time.monotonic()
        finally:
            self.progress = time.monotonic()

    def run(self):
        while not self.stop.is_set():
            self.cycle()
            self.stop.wait(self.interval)

    def state(self):
        age = time.monotonic() - self.progress
        return dict(healthy=self.thread.is_alive() and age < 300 and time.monotonic()-self.success_progress < 300,
                    retrying=bool(self.failures), last_success=self.last_success)
