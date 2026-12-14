"""Non-destructive checks before a managed slicer is sent to the trash."""

import os
from pathlib import Path
import sys
import subprocess


def launch_hidden_windows(executable, arguments):
    """Keep the first native show hidden; the HWND host reveals it after docking."""
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = subprocess.SW_HIDE
    return subprocess.Popen(
        [str(executable), *(str(value) for value in arguments)],
        cwd=str(Path(executable).parent), startupinfo=startup,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
        close_fds=True,
    )


def pid_is_running(pid):
    """Treat access denied as running. Never signal a Windows process."""
    if type(pid) is not int or pid <= 0:
        return False
    if sys.platform == 'win32':
        import ctypes
        from ctypes import wintypes

        api = ctypes.WinDLL('kernel32', use_last_error=True)
        api.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        api.OpenProcess.restype = wintypes.HANDLE
        api.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        api.WaitForSingleObject.restype = wintypes.DWORD
        api.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = api.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return ctypes.get_last_error() != 87  # ERROR_INVALID_PARAMETER (no PID)
        try:
            return api.WaitForSingleObject(handle, 0) != 0  # WAIT_OBJECT_0 means exited
        finally:
            api.CloseHandle(handle)

    try:
        # A detached Qt child can briefly survive as a zombie on Linux.
        if sys.platform.startswith('linux') and Path(f'/proc/{pid}/stat').read_bytes().rsplit(b')', 1)[1][:3] == b' Z ':
            return False
    except (OSError, IndexError):
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def executable_is_running(executable):
    """Also detect a directly launched copy outside this FluentCAD session."""
    executable = Path(executable).resolve()
    if sys.platform == 'win32':
        found, uncertain = windows_slicer_matches(executable)
        return bool(found or uncertain)
    if not sys.platform.startswith('linux'):
        return False

    for process in Path('/proc').iterdir():
        if not process.name.isdecimal():
            continue
        try:
            # AppImage startup may expose the mounted ELF as /proc/PID/exe.
            # Check argv[0] only, not the arguments or environment.
            if process.stat().st_uid != os.getuid():
                continue
            if (process / 'exe').resolve() == executable:
                return True
            with (process / 'cmdline').open('rb') as command:
                first_argument = command.read(4096).split(b'\0', 1)[0]
            arg = Path(os.fsdecode(first_argument))
            if arg.is_absolute() and arg.resolve() == executable:
                return True
        except (OSError, RuntimeError, ValueError):
            continue  # processes can disappear during the scan
    return False


def windows_slicer_matches(executable):
    """Return exact-image Windows PIDs and whether a same-name candidate is unverifiable."""
    executable = Path(executable).resolve()
    if sys.platform != 'win32':
        return (), False
    import ctypes
    from ctypes import wintypes

    class ProcessEntry(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('usage', wintypes.DWORD),
                    ('pid', wintypes.DWORD), ('heap', ctypes.c_size_t),
                    ('module', wintypes.DWORD), ('threads', wintypes.DWORD),
                    ('parent', wintypes.DWORD), ('priority', wintypes.LONG),
                    ('flags', wintypes.DWORD), ('name', wintypes.WCHAR * 260)]

    api = ctypes.WinDLL('kernel32', use_last_error=True)
    api.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    api.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    api.Process32FirstW.argtypes = api.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessEntry))
    api.Process32FirstW.restype = api.Process32NextW.restype = wintypes.BOOL
    api.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    api.OpenProcess.restype = wintypes.HANDLE
    api.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                               ctypes.POINTER(wintypes.DWORD))
    api.QueryFullProcessImageNameW.restype = wintypes.BOOL
    api.CloseHandle.argtypes = (wintypes.HANDLE,)
    snapshot = api.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
    if snapshot in (None, ctypes.c_void_p(-1).value):
        raise OSError('Could not check whether the slicer is running.')
    found, uncertain = [], False
    try:
        entry = ProcessEntry()
        entry.size = ctypes.sizeof(entry)
        ctypes.set_last_error(0)
        more = api.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            if entry.name.casefold() == executable.name.casefold():
                process = api.OpenProcess(0x1000, False, entry.pid)  # PROCESS_QUERY_LIMITED_INFORMATION
                if not process:
                    uncertain |= pid_is_running(entry.pid)
                else:
                    try:
                        path = ctypes.create_unicode_buffer(32768)
                        size = wintypes.DWORD(len(path))
                        if not api.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(size)):
                            uncertain |= pid_is_running(entry.pid)
                        elif Path(path.value).resolve() == executable and pid_is_running(entry.pid):
                            found.append(entry.pid)
                    finally:
                        api.CloseHandle(process)
            ctypes.set_last_error(0)
            more = api.Process32NextW(snapshot, ctypes.byref(entry))
        if ctypes.get_last_error() not in (0, 18):  # ERROR_NO_MORE_FILES
            raise OSError('Could not check whether the slicer is running.')
    finally:
        api.CloseHandle(snapshot)
    return tuple(found), uncertain
