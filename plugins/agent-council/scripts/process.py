"""Run native CLI processes with bounded binary I/O and owned-tree cleanup."""

import errno
import os
import queue
import signal
import subprocess
import threading
import time


MAX_STREAM_BYTES = 16 * 1024 * 1024
POLL_INTERVAL = 0.02


if os.name == "nt":
    import ctypes
    from ctypes import wintypes as win

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)

    class BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", win.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", win.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", win.DWORD),
            ("SchedulingClass", win.DWORD),
        ]

    class IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BasicLimits), ("IoInfo", IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    class ThreadEntry(ctypes.Structure):
        _fields_ = [(name, win.DWORD) for name in (
            "dwSize", "cntUsage", "th32ThreadID", "th32OwnerProcessID", "tpBasePri",
            "tpDeltaPri", "dwFlags")]

    def bind(name, result, *arguments):
        function = getattr(kernel, name)
        function.restype = result
        function.argtypes = arguments
        return function

    create_job = bind("CreateJobObjectW", win.HANDLE, ctypes.c_void_p, win.LPCWSTR)
    set_job = bind("SetInformationJobObject", win.BOOL, win.HANDLE, ctypes.c_int,
                   ctypes.c_void_p, win.DWORD)
    assign_job = bind("AssignProcessToJobObject", win.BOOL, win.HANDLE, win.HANDLE)
    close_handle = bind("CloseHandle", win.BOOL, win.HANDLE)
    snapshot = bind("CreateToolhelp32Snapshot", win.HANDLE, win.DWORD, win.DWORD)
    first_thread = bind("Thread32First", win.BOOL, win.HANDLE, ctypes.POINTER(ThreadEntry))
    next_thread = bind("Thread32Next", win.BOOL, win.HANDLE, ctypes.POINTER(ThreadEntry))
    open_thread = bind("OpenThread", win.HANDLE, win.DWORD, win.BOOL, win.DWORD)
    resume_thread = bind("ResumeThread", win.DWORD, win.HANDLE)

    class WindowsJob:
        def __init__(self):
            self.handle = create_job(None, None)
            if not self.handle:
                raise ctypes.WinError(ctypes.get_last_error())
            limits = ExtendedLimits()
            limits.BasicLimitInformation.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE
            if not set_job(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
                error = ctypes.WinError(ctypes.get_last_error())
                self.close()
                raise error

        def attach_and_resume(self, process):
            if not assign_job(self.handle, int(process._handle)):
                raise ctypes.WinError(ctypes.get_last_error())
            # Popen closes the initial thread handle. Find the still-suspended
            # thread by its owner PID while the new process cannot run code.
            threads = snapshot(0x4, 0)  # TH32CS_SNAPTHREAD
            if threads == ctypes.c_void_p(-1).value:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                entry = ThreadEntry()
                entry.dwSize = ctypes.sizeof(entry)
                found = first_thread(threads, ctypes.byref(entry))
                while found and entry.th32OwnerProcessID != process.pid:
                    entry.dwSize = ctypes.sizeof(entry)
                    found = next_thread(threads, ctypes.byref(entry))
                if not found:
                    raise OSError("Suspended process thread unavailable")
                thread = open_thread(0x2, False, entry.th32ThreadID)  # THREAD_SUSPEND_RESUME
                if not thread:
                    raise ctypes.WinError(ctypes.get_last_error())
                try:
                    if resume_thread(thread) == 0xFFFFFFFF:
                        raise ctypes.WinError(ctypes.get_last_error())
                finally:
                    close_handle(thread)
            finally:
                close_handle(threads)

        def close(self):
            if self.handle:
                close_handle(self.handle)
                self.handle = None


def _start(argv, cwd):
    env = dict(os.environ, AGENT_COUNCIL_DEPTH="1", PYTHONIOENCODING="utf-8")
    options = dict(stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                   cwd=cwd, shell=False, env=env)
    if os.name != "nt":
        return subprocess.Popen(argv, start_new_session=True, **options), None

    job = WindowsJob()
    process = None
    try:
        # Assign the process before it can spawn any children.
        process = subprocess.Popen(argv, creationflags=0x4 | subprocess.CREATE_NO_WINDOW,
                                   **options)  # CREATE_SUSPENDED
        job.attach_and_resume(process)
        return process, job
    except BaseException:
        job.close()
        if process is not None:
            process.kill()
            process.wait()
            for pipe in (process.stdin, process.stdout, process.stderr):
                pipe.close()
        raise


def _read(pipe, output, on_line=None):
    with pipe:
        line = bytearray()
        while chunk := os.read(pipe.fileno(), 65536):
            if len(output) + len(chunk) > MAX_STREAM_BYTES:
                raise OSError(errno.EFBIG, "CLI output exceeded the stream limit")
            output.extend(chunk)
            if on_line is not None:
                parts = chunk.split(b"\n")
                for part in parts[:-1]:
                    line.extend(part)
                    on_line(bytes(line) + b"\n")
                    line.clear()
                line.extend(parts[-1])
        if on_line is not None and line:
            on_line(bytes(line))


def _write(pipe, data):
    with pipe:
        try:
            pipe.write(data)
            pipe.flush()
        except BrokenPipeError:
            pass


def _exited(process):
    if os.name == "nt":
        return process.poll() is not None
    # Keep the PID reserved until killpg has finished, even if the leader exited.
    return os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None


def _stop(process, job):
    if job is not None:
        job.close()
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    process.wait(timeout=5)


def run(argv, cwd, data=b"", timeout=120, on_line=None, cancelled=None):
    """Collect raw UTF-8 CLI output and invoke on_line with each stdout line."""
    if timeout <= 0:
        raise TimeoutError("CLI execution timed out")
    if cancelled is not None and cancelled():
        raise InterruptedError("CLI execution cancelled")

    deadline = time.monotonic() + timeout
    process, job = _start(argv, cwd)
    stdout, stderr = bytearray(), bytearray()
    errors = queue.SimpleQueue()

    def guarded(target, *args):
        try:
            target(*args)
        except BaseException as exc:
            errors.put(exc)

    threads = [threading.Thread(target=guarded, args=arguments, daemon=True) for arguments in (
        (_read, process.stdout, stdout, on_line), (_read, process.stderr, stderr),
        (_write, process.stdin, data))]
    started = []
    try:
        for thread in threads:
            thread.start()
            started.append(thread)
        while True:
            if not errors.empty():
                raise errors.get()
            if cancelled is not None and cancelled():
                raise InterruptedError("CLI execution cancelled")
            if time.monotonic() >= deadline:
                raise TimeoutError("CLI execution timed out")
            if not any(thread.is_alive() for thread in threads) and _exited(process):
                if not errors.empty():
                    raise errors.get()
                break
            time.sleep(POLL_INTERVAL)
    finally:
        _stop(process, job)
        for thread in started:
            thread.join(timeout=1)
        for thread, pipe in zip(threads, (process.stdout, process.stderr, process.stdin)):
            if thread not in started:
                pipe.close()
    return subprocess.CompletedProcess(argv, process.returncode, bytes(stdout), bytes(stderr))
