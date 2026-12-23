"""Launch a generated server (or the validation probe) inside resource limits.

Run as a script with `python -I`, so it imports nothing from the working directory or
PYTHONPATH. Standard library only. Limits:
  * POSIX: address space, CPU seconds, open files, file size, no core dumps (setrlimit).
  * Windows: a Job Object with a per-process memory cap, a CPU-time cap and a limit of
    one active process (the server cannot spawn children).
Network access is NOT restricted: the server has to reach the API it wraps.

usage: python -I _sandbox_launch.py [--probe] --mem-mb N --cpu-s N server.py
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import os
import runpy
import sys
from typing import Any


def _limit_posix(mem_mb: int, cpu_s: int) -> None:
    resource: Any = importlib.import_module("resource")  # POSIX-only, so unknown to mypy on Windows

    mem = mem_mb * 1024 * 1024
    for name, value in (
        ("RLIMIT_AS", mem),
        ("RLIMIT_CPU", cpu_s),
        ("RLIMIT_NOFILE", 256),
        ("RLIMIT_NPROC", 64),
        ("RLIMIT_FSIZE", 50 * 1024 * 1024),
        ("RLIMIT_CORE", 0),
    ):
        res = getattr(resource, name, None)
        if res is None:
            continue
        soft, hard = resource.getrlimit(res)
        if hard != resource.RLIM_INFINITY:
            value = min(value, hard)
        try:
            resource.setrlimit(res, (value, hard))
        except (ValueError, OSError):  # e.g. macOS refuses RLIMIT_AS
            pass


def _limit_windows(mem_mb: int, cpu_s: int) -> bool:
    if sys.platform != "win32":  # never called there; WinDLL is Windows-only
        return False
    import ctypes
    from ctypes import wintypes

    class BASIC(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class IO(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]

    class EXTENDED(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BASIC),
            ("IoInfo", IO),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    job = k32.CreateJobObjectW(None, None)
    if not job:
        return False
    info = EXTENDED()
    # PROCESS_TIME | ACTIVE_PROCESS | PROCESS_MEMORY | KILL_ON_JOB_CLOSE
    info.BasicLimitInformation.LimitFlags = 0x2 | 0x8 | 0x100 | 0x2000
    info.BasicLimitInformation.PerProcessUserTimeLimit = cpu_s * 10_000_000  # 100 ns units
    info.BasicLimitInformation.ActiveProcessLimit = 1
    info.ProcessMemoryLimit = mem_mb * 1024 * 1024
    ok = k32.SetInformationJobObject(
        wintypes.HANDLE(job), 9, ctypes.byref(info), ctypes.sizeof(info)
    )  # 9 = JobObjectExtendedLimitInformation
    if not ok:
        return False
    return bool(k32.AssignProcessToJobObject(wintypes.HANDLE(job), wintypes.HANDLE(k32.GetCurrentProcess())))


def apply_limits(mem_mb: int, cpu_s: int) -> None:
    if os.name == "nt":
        _limit_windows(mem_mb, cpu_s)
    else:
        _limit_posix(mem_mb, cpu_s)


def probe(server_py: str) -> None:
    """Print the server's tools (name, required args, read-only hint) as JSON."""
    spec = importlib.util.spec_from_file_location("generated_server", server_py)
    mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    tools = mod.mcp.list_tools()
    if asyncio.iscoroutine(tools):
        tools = asyncio.run(tools)
    wire = [t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in tools]
    print(
        json.dumps(
            [
                {
                    "name": w["name"],
                    "required": w.get("inputSchema", {}).get("required", []),
                    "read_only": bool(w.get("annotations", {}).get("readOnlyHint")),
                }
                for w in wire
            ]
        )
    )


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--mem-mb", type=int, default=512)
    ap.add_argument("--cpu-s", type=int, default=120)
    ap.add_argument("server")
    args = ap.parse_args(argv)
    apply_limits(args.mem_mb, args.cpu_s)
    if args.probe:
        probe(args.server)
    else:
        sys.argv = [args.server]
        runpy.run_path(args.server, run_name="__main__")


if __name__ == "__main__":
    main()
