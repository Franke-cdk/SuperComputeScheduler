"""Application-window transport. Never captures a desktop or accepts arbitrary HWNDs.

This is product implementation, not an assistant desktop automation helper.
"""
from __future__ import annotations

import ctypes as c
from ctypes import wintypes as w
import os
import struct
import zlib

from .common import Problem, positive


def desktop_available():
    if os.name != "nt":
        return False
    kernel = c.WinDLL("kernel32", use_last_error=True)
    session = w.DWORD()
    if not kernel.ProcessIdToSessionId(os.getpid(), c.byref(session)) or session.value == 0:
        return False
    user = c.WinDLL("user32", use_last_error=True)
    user.OpenInputDesktop.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    user.OpenInputDesktop.restype = w.HANDLE
    user.CloseDesktop.argtypes = [w.HANDLE]
    handle = user.OpenInputDesktop(0, False, 0x0001)
    if handle:
        user.CloseDesktop(handle)
    return bool(handle)


class WindowStream:
    def __init__(self, job_object):
        if os.name != "nt":
            raise Problem("windows_desktop_required", 409)
        self.job_object = job_object
        self.user = c.WinDLL("user32", use_last_error=True)
        self.gdi = c.WinDLL("gdi32", use_last_error=True)
        u, g = self.user, self.gdi
        u.EnumWindows.argtypes = [c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM), w.LPARAM]
        u.GetWindowThreadProcessId.argtypes = [w.HWND, c.POINTER(w.DWORD)]
        u.IsWindowVisible.argtypes = [w.HWND]
        u.GetClientRect.argtypes = [w.HWND, c.POINTER(w.RECT)]
        u.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, c.c_int]
        u.GetDC.argtypes = [w.HWND]
        u.GetDC.restype = w.HDC
        u.ReleaseDC.argtypes = [w.HWND, w.HDC]
        u.PrintWindow.argtypes = [w.HWND, w.HDC, w.UINT]
        u.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        u.MapVirtualKeyW.argtypes = [w.UINT, w.UINT]
        u.VkKeyScanW.argtypes = [w.WCHAR]
        u.VkKeyScanW.restype = c.c_short
        u.ChildWindowFromPointEx.argtypes = [w.HWND, w.POINT, w.UINT]
        u.ChildWindowFromPointEx.restype = w.HWND
        u.MapWindowPoints.argtypes = [w.HWND, w.HWND, c.POINTER(w.POINT), w.UINT]
        g.CreateCompatibleDC.argtypes = [w.HDC]
        g.CreateCompatibleDC.restype = w.HDC
        g.CreateCompatibleBitmap.argtypes = [w.HDC, c.c_int, c.c_int]
        g.CreateCompatibleBitmap.restype = w.HBITMAP
        g.SelectObject.argtypes = [w.HDC, w.HANDLE]
        g.SelectObject.restype = w.HANDLE
        g.DeleteObject.argtypes = [w.HANDLE]
        g.DeleteDC.argtypes = [w.HDC]
        g.GetDIBits.argtypes = [w.HDC, w.HBITMAP, w.UINT, w.UINT, c.c_void_p, c.c_void_p, w.UINT]
        self.focus = {}

    def owned(self, hwnd):
        pid = w.DWORD()
        self.user.GetWindowThreadProcessId(hwnd, c.byref(pid))
        return pid.value != 0 and self.job_object.contains(pid.value)

    def windows(self):
        found = []
        @c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        def visit(hwnd, _):
            if self.user.IsWindowVisible(hwnd) and self.owned(hwnd):
                rect = w.RECT()
                self.user.GetClientRect(hwnd, c.byref(rect))
                name = c.create_unicode_buffer(128)
                self.user.GetClassNameW(hwnd, name, 128)
                if rect.right >= 80 and rect.bottom >= 50 and name.value != "ConsoleWindowClass":
                    found.append({"window": int(hwnd), "width": rect.right, "height": rect.bottom})
            return True
        self.user.EnumWindows(visit, 0)
        return found

    def validate(self, window=None):
        available = self.windows()
        if not available:
            raise Problem("session_window_not_ready_or_capture_unavailable", 409)
        if window is None:
            return max(available, key=lambda item: item["width"] * item["height"])
        for item in available:
            if item["window"] == window:
                return item
        raise Problem("window_not_owned_by_session", 403)

    def frame(self, window=None):
        info = self.validate(window)
        hwnd, width, height = info["window"], info["width"], info["height"]
        if width * height > 4096 * 2160:
            raise Problem("window_exceeds_capture_limit", 413)
        class Header(c.Structure):
            _fields_ = [("size", w.DWORD), ("width", w.LONG), ("height", w.LONG), ("planes", w.WORD), ("bits", w.WORD),
                        ("compression", w.DWORD), ("image", w.DWORD), ("x", w.LONG), ("y", w.LONG), ("used", w.DWORD), ("important", w.DWORD)]
        u, g = self.user, self.gdi
        dc = u.GetDC(hwnd)
        mem = g.CreateCompatibleDC(dc)
        bitmap = g.CreateCompatibleBitmap(dc, width, height)
        old = g.SelectObject(mem, bitmap)
        try:
            # PW_CLIENTONLY. No fallback to screen/desktop pixels.
            if not u.PrintWindow(hwnd, mem, 1):
                raise Problem("application_does_not_support_window_capture", 409)
            g.SelectObject(mem, old)
            header = Header(c.sizeof(Header), width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
            buffer = c.create_string_buffer(width * height * 4)
            if not g.GetDIBits(mem, bitmap, 0, height, buffer, c.byref(header), 0):
                raise Problem("window_capture_failed", 409)
            data = buffer.raw
            if len(set(data[::max(4, len(data) // 2048 // 4 * 4)])) <= 1:
                raise Problem("blank_window_capture_unsupported", 409)
            rows = b"".join(b"\x00" + data[y*width*4:(y+1)*width*4] for y in range(height))
            # PNG RGBA; convert Windows BGRA, discard undefined alpha.
            rgba = bytearray(rows)
            stride = width * 4 + 1
            for y in range(height):
                start = y * stride + 1
                end = start + width * 4
                rgba[start:end:4], rgba[start+2:end:4] = rgba[start+2:end:4], rgba[start:end:4]
                rgba[start+3:end:4] = b"\xff" * width
            def chunk(kind, payload):
                return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload) & 0xffffffff)
            png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rgba, 3)) + chunk(b"IEND", b"")
            return png, info
        finally:
            g.SelectObject(mem, old)
            g.DeleteObject(bitmap)
            g.DeleteDC(mem)
            u.ReleaseDC(hwnd, dc)

    def input(self, body):
        info = self.validate(body.get("window"))
        hwnd = info["window"]
        kind = body.get("kind")
        if kind == "pointer":
            x = positive(body.get("x"), "x", 0, info["width"] - 1)
            y = positive(body.get("y"), "y", 0, info["height"] - 1)
            target, point = hwnd, w.POINT(x, y)
            for _ in range(16):
                nested = self.user.ChildWindowFromPointEx(target, point, 0x0001 | 0x0002)
                if not nested or nested == target or not self.owned(nested):
                    break
                self.user.MapWindowPoints(target, nested, c.byref(point), 1)
                target = nested
            self.focus[hwnd] = target
            packed = (point.y & 0xffff) << 16 | (point.x & 0xffff)
            action = body.get("action", "click")
            buttons = {"click": [(0x0201, 1), (0x0202, 0)], "down": [(0x0201, 1)], "up": [(0x0202, 0)],
                       "move": [(0x0200, 1 if body.get("drag") else 0)], "right": [(0x0204, 2), (0x0205, 0)],
                       "double": [(0x0201, 1), (0x0202, 0), (0x0203, 1), (0x0202, 0)]}
            if action not in buttons:
                raise Problem("invalid_pointer_action")
            for message, flags in buttons[action]:
                if not self.user.PostMessageW(target, message, flags, packed):
                    raise Problem("window_input_blocked", 409)
        elif kind in {"text", "key"}:
            target = self.focus.get(hwnd, hwnd)
            if not self.owned(target):
                raise Problem("input_focus_not_owned", 403)
            if kind == "text":
                text = body.get("text", "")
                if not isinstance(text, str) or not 1 <= len(text) <= 2048 or "\x00" in text:
                    raise Problem("invalid_text")
                for character in text:
                    mapping = self.user.VkKeyScanW(character)
                    if mapping >= 0 and mapping >> 8 == 0:
                        key = mapping & 0xff
                        flags = 1 | self.user.MapVirtualKeyW(key, 0) << 16
                        accepted = self.user.PostMessageW(target, 0x0100, key, flags)
                        self.user.PostMessageW(target, 0x0101, key, flags | 0xc0000000)
                    else:
                        accepted = True
                        encoded = character.encode("utf-16-le")
                        for i in range(0, len(encoded), 2):
                            accepted = accepted and self.user.PostMessageW(target, 0x0102, int.from_bytes(encoded[i:i+2], "little"), 1)
                    if not accepted:
                        raise Problem("window_input_blocked", 409)
            else:
                keys = {"BackSpace": 8, "Tab": 9, "Return": 13, "Escape": 27, "Delete": 46,
                        "Home": 36, "End": 35, "Left": 37, "Up": 38, "Right": 39, "Down": 40}
                key = keys.get(body.get("key"))
                if key is None:
                    raise Problem("unsupported_key")
                scan = self.user.MapVirtualKeyW(key, 0)
                flags = 1 | (scan << 16)
                self.user.PostMessageW(target, 0x0100, key, flags)
                self.user.PostMessageW(target, 0x0101, key, flags | 0xc0000000)
        else:
            raise Problem("invalid_input_kind")
        return {"accepted": True, "window": hwnd}
