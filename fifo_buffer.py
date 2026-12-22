from collections import deque
from threading import Lock


class FIFOBuffer:
    def __init__(self, max_size=2000):
        self.buffer = deque()
        self.max_size = max_size
        self.lock = Lock()

    def push(self, item):
        with self.lock:
            self.buffer.append(item)

    def should_flush(self):
        with self.lock:
            return len(self.buffer) >= self.max_size

    def flush(self):
        with self.lock:
            batch = list(self.buffer)
            self.buffer.clear()
            return batch

    def restore(self, items):
        with self.lock:
            self.buffer.extendleft(reversed(items))

    def size(self):
        with self.lock:
            return len(self.buffer)