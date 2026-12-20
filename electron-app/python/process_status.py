"""Read process liveness without sending a signal on Windows."""

import os


def is_process_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        open_process = kernel32.OpenProcess
        open_process.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        open_process.restype = wintypes.HANDLE
        wait = kernel32.WaitForSingleObject
        wait.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        wait.restype = wintypes.DWORD
        close = kernel32.CloseHandle
        close.argtypes = (wintypes.HANDLE,)
        close.restype = wintypes.BOOL
        synchronize = 0x00100000
        handle = open_process(synchronize, False, pid)
        if not handle:
            # ERROR_INVALID_PARAMETER indicates that the PID no longer exists.
            return ctypes.get_last_error() != 87
        try:
            return wait(handle, 0) != 0  # WAIT_OBJECT_0 means the process exited.
        finally:
            close(handle)

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True
