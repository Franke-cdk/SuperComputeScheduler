import os
import shutil


class Metrics:
    def __init__(self):
        self.last = None

    def sample(self, root):
        data = {"cpu_percent": None, "ram_used_mb": None, "ram_total_mb": None,
                "gpu_percent": None, "vram_used_mb": None, "gpu_source": "unavailable; no GPU collector installed",
                "cpu_source": "unavailable", "scratch_free_mb": shutil.disk_usage(root).free // 1048576}
        if os.name == "nt":
            import ctypes as c
            from ctypes import wintypes as w

            class Memory(c.Structure):
                _fields_ = [("length", w.DWORD), ("load", w.DWORD)] + [(name, c.c_uint64) for name in
                    ("total", "avail", "totalpage", "availpage", "totalvirtual", "availvirtual", "extended")]

            mem = Memory()
            mem.length = c.sizeof(mem)
            if c.windll.kernel32.GlobalMemoryStatusEx(c.byref(mem)):
                data.update(ram_used_mb=(mem.total - mem.avail) // 1048576, ram_total_mb=mem.total // 1048576)
            idle, kernel, user = w.FILETIME(), w.FILETIME(), w.FILETIME()
            if c.windll.kernel32.GetSystemTimes(c.byref(idle), c.byref(kernel), c.byref(user)):
                values = tuple((x.dwHighDateTime << 32) + x.dwLowDateTime for x in (idle, kernel, user))
                if self.last:
                    di, dk, du = (a - b for a, b in zip(values, self.last))
                    if dk + du:
                        data["cpu_percent"] = round(100 * (1 - di / (dk + du)), 1)
                self.last = values
                data["cpu_source"] = "Windows GetSystemTimes; whole host, not per job"
        return data
