from collections import OrderedDict
import threading
import time


class RateLimiter:
    def __init__(self, capacity=4096):
        self.capacity = capacity
        self.windows = OrderedDict()
        self.lock = threading.Lock()

    def allow(self, key, limit, seconds):
        now = time.monotonic()
        with self.lock:
            started, count = self.windows.get(key, (now, 0))
            if now - started >= seconds:
                started, count = now, 0
            allowed = count < limit
            self.windows[key] = (started, count + 1)
            self.windows.move_to_end(key)
            while len(self.windows) > self.capacity:
                self.windows.popitem(last=False)
            return allowed
