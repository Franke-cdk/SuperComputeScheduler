"""Background connection component shared by the native client and other UIs."""
import threading

from .common import Problem
from .sdk import waiting_results


class Connector:
    def __init__(self, client, emit):
        self.client, self.emit = client, emit
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.threads = []

    def start(self):
        self.threads = [threading.Thread(target=fn, daemon=True) for fn in (self.snapshots, self.events)]
        for thread in self.threads:
            thread.start()
        return self

    def snapshots(self):
        while not self.stop.is_set():
            try:
                self.emit(("pending", self.client.pending_operations()))
            except OSError:
                self.emit(("notice", "无法读取本机恢复提醒，请检查本地目录权限。"))
            try:
                jobs = self.client.queue()
                received = set()
                try:
                    for job in waiting_results(jobs):
                        if self.client._results_index.path(job["id"]).is_file():
                            received.add(job["id"])
                except (OSError, ValueError, Problem):
                    self.emit(("notice", "本机结果记录不可用，请检查目录权限。"))
                self.emit(("snapshot", {"resources": self.client.resources(), "jobs": jobs,
                                        "received": received, "catalog": self.client.catalog()}))
            except Exception:
                self.emit(("connection", "Disconnected; reconnecting to the same endpoint"))
            self.wake.wait(2)
            self.wake.clear()

    def events(self):
        try:
            for event in self.client.events(stop=self.stop):
                self.emit(("event", event))
                self.wake.set()
        except Exception:
            self.emit(("connection", "Event connection unavailable; snapshots continue"))

    def close(self):
        self.stop.set()
        self.wake.set()
