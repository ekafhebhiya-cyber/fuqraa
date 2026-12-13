"""Receive Windows Explorer file drops on the FlowClip setup window."""

import ctypes
from ctypes import wintypes


WM_DROPFILES = 0x0233
WM_NCDESTROY = 0x0082
UINT_PTR = ctypes.c_size_t
LRESULT = ctypes.c_ssize_t
SUBCLASS = ctypes.WINFUNCTYPE(
    LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM, UINT_PTR, UINT_PTR,
)


class FileDropTarget:
    def __init__(self, root, on_files):
        self.root = root
        self.on_files = on_files
        self.guards = ctypes.windll.comctl32
        self.shell = ctypes.windll.shell32
        user = ctypes.windll.user32
        user.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
        user.GetAncestor.restype = wintypes.HWND
        self.hwnd = user.GetAncestor(root.winfo_id(), 2)
        self.callback = SUBCLASS(self._handle)
        self.guards.SetWindowSubclass.argtypes = (wintypes.HWND, SUBCLASS, UINT_PTR, UINT_PTR)
        self.guards.SetWindowSubclass.restype = wintypes.BOOL
        self.guards.RemoveWindowSubclass.argtypes = (wintypes.HWND, SUBCLASS, UINT_PTR)
        self.guards.DefSubclassProc.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        self.guards.DefSubclassProc.restype = LRESULT
        self.shell.DragAcceptFiles.argtypes = (wintypes.HWND, wintypes.BOOL)
        self.shell.DragQueryFileW.argtypes = (
            wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT,
        )
        self.shell.DragQueryFileW.restype = wintypes.UINT
        self.shell.DragFinish.argtypes = (wintypes.HANDLE,)
        if not self.hwnd or not self.guards.SetWindowSubclass(self.hwnd, self.callback, 1, 0):
            raise OSError("Windows file drops are unavailable.")
        self.shell.DragAcceptFiles(self.hwnd, True)

    def _handle(self, hwnd, message, wparam, lparam, subclass_id, _):
        if message == WM_DROPFILES:
            paths = []
            try:
                count = self.shell.DragQueryFileW(wparam, 0xFFFFFFFF, None, 0)
                for index in range(count):
                    size = self.shell.DragQueryFileW(wparam, index, None, 0)
                    buffer = ctypes.create_unicode_buffer(size + 1)
                    if self.shell.DragQueryFileW(wparam, index, buffer, len(buffer)):
                        paths.append(buffer.value)
            finally:
                self.shell.DragFinish(wparam)
            self.root.after_idle(self.on_files, paths)
            return 0
        if message == WM_NCDESTROY:
            self.shell.DragAcceptFiles(hwnd, False)
            self.guards.RemoveWindowSubclass(hwnd, self.callback, subclass_id)
        return self.guards.DefSubclassProc(hwnd, message, wparam, lparam)
