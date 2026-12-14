"""Windows process-tree lifetime and memory accounting; no shared host control."""
import os
import time


class JobObject:
    def __init__(self, process, memory_mb, cpu=1):
        self.handle = None
        if os.name != "nt":
            return
        import ctypes as c
        from ctypes import wintypes as w

        class Basic(c.Structure):
            _fields_ = [("ProcessTime", c.c_int64), ("JobTime", c.c_int64), ("Flags", w.DWORD),
                        ("Min", c.c_size_t), ("Max", c.c_size_t), ("Active", w.DWORD),
                        ("Affinity", c.c_size_t), ("Priority", w.DWORD), ("Scheduling", w.DWORD)]

        class IO(c.Structure):
            _fields_ = [(name, c.c_uint64) for name in ("ReadOps", "WriteOps", "OtherOps", "ReadBytes", "WriteBytes", "OtherBytes")]

        class Extended(c.Structure):
            _fields_ = [("Basic", Basic), ("IO", IO), ("ProcessMemory", c.c_size_t),
                        ("JobMemory", c.c_size_t), ("PeakProcess", c.c_size_t), ("PeakJob", c.c_size_t)]

        self.api = c.WinDLL("kernel32", use_last_error=True)
        self.api.CreateJobObjectW.argtypes = [c.c_void_p, w.LPCWSTR]
        self.api.CreateJobObjectW.restype = w.HANDLE
        self.api.SetInformationJobObject.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD]
        self.api.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
        self.api.TerminateJobObject.argtypes = [w.HANDLE, w.UINT]
        self.api.CloseHandle.argtypes = [w.HANDLE]
        handle = self.api.CreateJobObjectW(None, None)
        if not handle:
            raise OSError("job_object_create_failed")
        info = Extended()
        info.Basic.Flags = 0x2000 | 0x200  # KILL_ON_JOB_CLOSE | JOB_MEMORY
        info.JobMemory = memory_mb * 1024 * 1024
        class Cpu(c.Structure):
            _fields_ = [("flags", w.DWORD), ("rate", w.DWORD)]
        rate = max(1, min(10000, cpu * 10000 // max(1, os.cpu_count() or 1)))
        cpu_info = Cpu(0x1 | 0x4, rate)  # ENABLE | HARD_CAP; total host cycle share.
        if (not self.api.SetInformationJobObject(handle, 9, c.byref(info), c.sizeof(info))
            or not self.api.SetInformationJobObject(handle, 15, c.byref(cpu_info), c.sizeof(cpu_info))
            or not self.api.AssignProcessToJobObject(handle, int(process._handle))):
            self.api.CloseHandle(handle)
            raise OSError("job_object_cpu_memory_or_assignment_failed")
        self.handle = handle

    def terminate(self):
        if self.handle:
            self.api.TerminateJobObject(self.handle, 1)

    def contains(self, pid):
        if not self.handle:
            return False
        import ctypes as c
        from ctypes import wintypes as w
        self.api.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        self.api.OpenProcess.restype = w.HANDLE
        self.api.IsProcessInJob.argtypes = [w.HANDLE, w.HANDLE, c.POINTER(w.BOOL)]
        process = self.api.OpenProcess(0x1000, False, pid)
        if not process:
            return False
        try:
            member = w.BOOL()
            return bool(self.api.IsProcessInJob(process, self.handle, c.byref(member)) and member.value)
        finally:
            self.api.CloseHandle(process)

    def wait_empty(self, timeout=5):
        if not self.handle:
            return True
        import ctypes as c
        from ctypes import wintypes as w
        class Accounting(c.Structure):
            _fields_ = [("user", c.c_int64), ("kernel", c.c_int64), ("period_user", c.c_int64),
                        ("period_kernel", c.c_int64), ("page_faults", w.DWORD), ("total", w.DWORD),
                        ("active", w.DWORD), ("terminated", w.DWORD)]
        self.api.QueryInformationJobObject.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.c_void_p]
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            data = Accounting()
            if not self.api.QueryInformationJobObject(self.handle, 1, c.byref(data), c.sizeof(data), None):
                raise OSError("job_object_query_failed")
            if data.active == 0:
                return True
            time.sleep(0.02)
        return False

    def cpu_limit(self):
        if not self.handle:
            return None
        import ctypes as c
        from ctypes import wintypes as w
        class Cpu(c.Structure):
            _fields_ = [("flags", w.DWORD), ("rate", w.DWORD)]
        self.api.QueryInformationJobObject.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.c_void_p]
        data = Cpu()
        if not self.api.QueryInformationJobObject(self.handle, 15, c.byref(data), c.sizeof(data), None):
            raise OSError("cpu_limit_query_failed")
        return {"control_flags": data.flags, "rate_per_10000": data.rate}

    def close(self):
        if self.handle:
            self.terminate()
            if not self.wait_empty():
                raise OSError("job_object_process_tree_still_active")
            self.api.CloseHandle(self.handle)
            self.handle = None
