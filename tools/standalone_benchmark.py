"""Single-use subprocess for one benchmark candidate. No Studio or Agent HTTP endpoint."""
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _own_children():
    """Kill only this worker's descendants if the launcher cancels during native model loading."""
    if os.name != "nt":
        return None
    import ctypes as ct
    from ctypes import wintypes as wt

    class Basic(ct.Structure):
        _fields_ = [("process_time", ct.c_int64), ("job_time", ct.c_int64), ("flags", wt.DWORD),
                    ("min_working_set", ct.c_size_t), ("max_working_set", ct.c_size_t),
                    ("processes", wt.DWORD), ("affinity", ct.c_size_t),
                    ("priority", wt.DWORD), ("scheduling", wt.DWORD)]

    class Extended(ct.Structure):
        _fields_ = [("basic", Basic), ("io", ct.c_uint64 * 6), ("memory", ct.c_size_t * 4)]

    kernel = ct.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = wt.HANDLE
    kernel.GetCurrentProcess.restype = wt.HANDLE
    kernel.SetInformationJobObject.argtypes = [wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
    job = kernel.CreateJobObjectW(None, None)
    limits = Extended()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not job or not kernel.SetInformationJobObject(job, 9, ct.byref(limits), ct.sizeof(limits)) or not (
            kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())):
        raise ValueError("isolation")
    # Deliberately owned until process exit, including forced termination.
    return job


def notify(**event):
    print(json.dumps(event, allow_nan=False), flush=True)


if __name__ == "__main__":
    try:
        request = json.loads(sys.stdin.readline())
        if request["options"]["engine"] == "strata":
            job = _own_children()
        from modules.standalone_benchmark import run
        result = run(request["options"], request["key"], notify)
        notify(result=result)
    except Exception as exc:
        from modules.strata_components import COMPONENT_ERRORS
        known = {"capacity", "changed", "incomplete", "isolation", "empty", "missing_mtp", "runtime_busy",
                 "unsupported_tuning", "model_context"} | COMPONENT_ERRORS
        code = str(exc) if str(exc) in known else "runtime" if isinstance(exc, ImportError) else "inference"
        notify(error=code)
        sys.exit(1)
