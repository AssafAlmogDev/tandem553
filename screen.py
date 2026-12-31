"""Claude's Screen: a separate workspace with its own blue mouse.

Apps placed here sit just outside the real monitors. They keep running and drawing, this
window shows them live, and input is sent straight to them, so the user's own mouse and
keyboard stay free. The user can click and type in this window too.
"""
import functools
import json
import math
import os
import queue
import secrets
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.colorchooser
import tkinter.font
from ctypes import wintypes as w
from multiprocessing.connection import Listener
from pathlib import Path
import ctypes

import customtkinter as ctk
import server as s
from PIL import Image, ImageColor, ImageDraw, ImageFilter, ImageTk

HERE = Path(__file__).resolve().parent
LINK, PARKED = HERE / ".screen.json", HERE / ".parked.json"
W, H = 1280, 720          # size of Claude's screen
OX, OY = 10000, 0         # where it sits, far outside the real monitors
u, sig = s.user32, s._sig
gdi = ctypes.WinDLL("gdi32")
dwm = ctypes.WinDLL("dwmapi")
shell = ctypes.WinDLL("shell32")

sig(u, "PostMessageW", w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
sig(u, "SendMessageTimeoutW", w.LPARAM, w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.UINT, w.UINT,
    ctypes.POINTER(ctypes.c_size_t))
sig(u, "SetWindowPos", w.BOOL, w.HWND, w.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, w.UINT)
sig(u, "ScreenToClient", w.BOOL, w.HWND, ctypes.POINTER(w.POINT))
sig(u, "ChildWindowFromPointEx", w.HWND, w.HWND, w.POINT, w.UINT)
sig(u, "GetAncestor", w.HWND, w.HWND, w.UINT)
sig(u, "GetClassNameW", ctypes.c_int, w.HWND, w.LPWSTR, ctypes.c_int)
sig(u, "GetClassLongW", w.DWORD, w.HWND, ctypes.c_int)
sig(u, "GetWindowLongW", w.LONG, w.HWND, ctypes.c_int)
sig(u, "SetWindowLongW", w.LONG, w.HWND, ctypes.c_int, w.LONG)
sig(u, "GetWindowThreadProcessId", w.DWORD, w.HWND, ctypes.POINTER(w.DWORD))
sig(u, "IsHungAppWindow", w.BOOL, w.HWND)
sig(u, "IsZoomed", w.BOOL, w.HWND)
sig(u, "PrintWindow", w.BOOL, w.HWND, w.HDC, w.UINT)
sig(u, "AttachThreadInput", w.BOOL, w.DWORD, w.DWORD, w.BOOL)
sig(u, "GetMenu", w.HMENU, w.HWND)
sig(u, "GetSubMenu", w.HMENU, w.HMENU, ctypes.c_int)
sig(u, "GetMenuItemCount", ctypes.c_int, w.HMENU)
sig(u, "GetMenuItemID", w.UINT, w.HMENU, ctypes.c_int)
sig(u, "GetMenuStringW", ctypes.c_int, w.HMENU, w.UINT, w.LPWSTR, ctypes.c_int, w.UINT)
sig(u, "MenuItemFromPoint", ctypes.c_int, w.HWND, w.HMENU, w.POINT)
sig(s.kernel32, "GetCurrentThreadId", w.DWORD)
sig(s.kernel32, "OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
sig(s.kernel32, "CloseHandle", w.BOOL, w.HANDLE)
sig(s.kernel32, "QueryFullProcessImageNameW", w.BOOL, w.HANDLE, w.DWORD, w.LPWSTR,
    ctypes.POINTER(w.DWORD))
sig(s.kernel32, "CreateMutexW", w.HANDLE, w.LPVOID, w.BOOL, w.LPCWSTR)
sig(gdi, "CreateCompatibleDC", w.HDC, w.HDC)
sig(gdi, "CreateDIBSection", w.HBITMAP, w.HDC, w.LPVOID, w.UINT,
    ctypes.POINTER(ctypes.c_void_p), w.HANDLE, w.DWORD)
sig(gdi, "StretchBlt", w.BOOL, w.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    w.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.DWORD)
sig(gdi, "SetStretchBltMode", ctypes.c_int, w.HDC, ctypes.c_int)
sig(gdi, "SetBrushOrgEx", w.BOOL, w.HDC, ctypes.c_int, ctypes.c_int, w.LPVOID)
sig(gdi, "SelectObject", w.HGDIOBJ, w.HDC, w.HGDIOBJ)
sig(gdi, "DeleteObject", w.BOOL, w.HGDIOBJ)
sig(gdi, "DeleteDC", w.BOOL, w.HDC)
sig(dwm, "DwmGetWindowAttribute", ctypes.c_long, w.HWND, w.DWORD, w.LPVOID, w.DWORD)
sig(shell, "ShellExecuteW", w.HINSTANCE, w.HWND, w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, w.LPCWSTR,
    ctypes.c_int)


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("flags", w.DWORD), ("hwndActive", w.HWND),
                ("hwndFocus", w.HWND), ("hwndCapture", w.HWND), ("hwndMenuOwner", w.HWND),
                ("hwndMoveSize", w.HWND), ("hwndCaret", w.HWND), ("rcCaret", w.RECT)]


sig(u, "GetGUIThreadInfo", w.BOOL, w.DWORD, ctypes.POINTER(GUITHREADINFO))


# ------------------------------------------------------------ window helpers
def rect(h):
    """The visible edge of a window (Windows adds invisible borders around it)."""
    r = w.RECT()
    if dwm.DwmGetWindowAttribute(h, 9, ctypes.byref(r), ctypes.sizeof(r)):
        u.GetWindowRect(h, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def full_rect(h):
    r = w.RECT()
    u.GetWindowRect(h, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def cls(h):
    b = ctypes.create_unicode_buffer(256)
    u.GetClassNameW(h, b, 256)
    return b.value


def title(h):
    b = ctypes.create_unicode_buffer(512)
    u.GetWindowTextW(h, b, 512)
    return b.value


def thread_of(h):
    pid = w.DWORD()
    return u.GetWindowThreadProcessId(h, ctypes.byref(pid)), pid.value


def exe_of(h):
    return exe_of_pid(thread_of(h)[1])


def exe_of_pid(pid):
    p = s.kernel32.OpenProcess(0x1000, False, pid)
    if not p:
        return ""
    b, n = ctypes.create_unicode_buffer(1024), w.DWORD(1024)
    ok = s.kernel32.QueryFullProcessImageNameW(p, 0, b, ctypes.byref(n))
    s.kernel32.CloseHandle(p)
    return Path(b.value).name.lower() if ok else ""


def cloaked(h):
    v = w.DWORD()
    dwm.DwmGetWindowAttribute(h, 14, ctypes.byref(v), 4)
    return bool(v.value)


def top_windows():
    """Visible top-level windows, front to back."""
    out = []

    def visit(h, _):
        if u.IsWindowVisible(h) and not u.IsIconic(h):
            out.append(h)
        return True
    u.EnumWindows(s.WNDENUMPROC(visit), 0)
    return out


def inside(h):
    l, t, r, b = rect(h)
    return r > OX and l < OX + W and b > OY and t < OY + H and r > l and b > t


def place(h, x, y, width=0, height=0, front=True):
    """Put a window at workspace position x, y without activating it."""
    flags = 0x10 | (0 if width else 1) | (0 if front else 4)
    if not u.SetWindowPos(h, None, OX + x, OY + y, width, height, flags):
        raise RuntimeError("Windows refused (is that app running as administrator?)")


def post(h, msg, wp=0, lp=0):
    if not u.PostMessageW(h, msg, wp, lp):
        raise RuntimeError("Windows blocked input to that app (is it running as administrator?)")


def ask_window(h, msg, wp=0, lp=0):
    res = ctypes.c_size_t()
    ok = u.SendMessageTimeoutW(h, msg, wp, lp, 2, 300, ctypes.byref(res))
    return ctypes.c_ssize_t(res.value).value if ok else 0


def pack(x, y):
    return ctypes.c_int32(((y & 0xFFFF) << 16) | (x & 0xFFFF)).value


# ------------------------------------------------------------ the workspace
parked = {}                       # window -> how to give it back
lock = threading.RLock()          # one input at a time
paused, stopped = threading.Event(), threading.Event()
driving = threading.Event()         # the user is working on Claude's screen right now
afk = threading.Event()             # never saved, so it is off after a restart
ripple = {"at": 0.0, "pos": (0, 0)}
cursor = [W // 2, H // 2]


def save_parked():
    PARKED.write_text(json.dumps([{"id": h, **v} for h, v in parked.items()]))


def give_back(h, info):
    if not u.IsWindow(h) or thread_of(h)[1] != info["pid"]:
        return
    l, t, r, b = info["rect"]
    u.SetWindowPos(h, None, l, t, r - l, b - t, 0x14)
    if info["state"] != "normal":
        u.ShowWindow(h, 7 if info["state"] == "minimized" else 3)


def adopt(h):
    if not u.IsWindow(h):
        raise ValueError("No such window. Use list_windows for ids")
    if exe_of(h) == "claude.exe" or thread_of(h)[1] == os.getpid():
        raise ValueError("Claude's own windows stay on the user's screen, "
                         "so only the user can answer Claude's permission prompts")
    if cls(h) in ("Progman", "WorkerW", "Shell_TrayWnd"):
        raise ValueError("The desktop and taskbar cannot be moved")
    if h not in parked:
        state = "minimized" if u.IsIconic(h) else "maximized" if u.IsZoomed(h) else "normal"
        if state != "normal":
            u.ShowWindow(h, 4)     # restore without activating
            time.sleep(0.25)
            if u.IsZoomed(h):
                u.ShowWindow(h, 4)
        parked[h] = {"rect": full_rect(h), "state": state, "pid": thread_of(h)[1]}
        save_parked()
    l, t, r, b = full_rect(h)
    n = 20 * (len(parked) - 1) % 200
    place(h, n, n, min(r - l, W - n), min(b - t, H - n))
    return f"'{title(h)}' (id {h}) is on Claude's screen"


def release(h=None):
    for x in [h] if h else list(parked):
        info = parked.pop(x, None)
        if info:
            give_back(x, info)
    save_parked()
    if h is None:                  # dialogs that belonged to them
        for x in top_windows():
            if inside(x):
                u.SetWindowPos(x, None, 100, 100, 0, 0, 0x15)


def pull_popups():
    """Bring menus and dialogs of parked apps over from the real screen."""
    threads = {thread_of(h)[0] for h in parked}
    for h in top_windows():
        if h in parked or inside(h):
            continue
        name = cls(h)
        menu = name in ("#32768", "ComboLBox") and thread_of(h)[0] in threads
        if not menu and u.GetAncestor(h, 3) not in parked:
            continue
        l, t, r, b = full_rect(h)
        if r <= l or b <= t or cloaked(h):
            continue
        if u.GetWindowLongW(h, -16) & 0xC00000 == 0xC00000:   # has a title bar
            x, y = (W - (r - l)) // 2, (H - (b - t)) // 2
        else:
            x, y = min(cursor[0], W - (r - l)), min(cursor[1] + 4, H - (b - t))
        u.SetWindowPos(h, None, OX + max(x, 0), OY + max(y, 0), 0, 0, 0x15)


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", w.DWORD), ("biWidth", w.LONG), ("biHeight", w.LONG),
                ("biPlanes", w.WORD), ("biBitCount", w.WORD), ("biCompression", w.DWORD),
                ("biSizeImage", w.DWORD), ("a", w.LONG), ("b", w.LONG), ("c", w.DWORD),
                ("d", w.DWORD)]


def draws_itself(h):
    """Off the monitors, only browsers and modern apps keep drawing without being asked."""
    return cls(h).startswith(("Chrome_", "Mozilla", "ApplicationFrame", "WinUI"))


def capture(h):
    fl, ft, fr, fb = full_rect(h)
    cw, ch = fr - fl, fb - ft
    if cw <= 0 or ch <= 0 or cw * ch > 40_000_000 or u.IsHungAppWindow(h):
        return None
    dc, bits = gdi.CreateCompatibleDC(None), ctypes.c_void_p()
    head = BITMAPINFOHEADER(40, cw, -ch, 1, 32)
    bmp = gdi.CreateDIBSection(dc, ctypes.byref(head), 0, ctypes.byref(bits), None, 0)
    if not bmp:
        gdi.DeleteDC(dc)
        return None
    old = gdi.SelectObject(dc, bmp)
    # Classic apps are asked to redraw first (0). Then copy the finished picture (2).
    if not draws_itself(h):
        u.PrintWindow(h, dc, 0)
    ok = u.PrintWindow(h, dc, 2)
    raw = ctypes.string_at(bits, cw * ch * 4) if ok else None
    gdi.SelectObject(dc, old)
    gdi.DeleteObject(bmp)
    gdi.DeleteDC(dc)
    if raw is None:
        return None
    l, t, r, b = rect(h)
    img = Image.frombuffer("RGB", (cw, ch), raw, "raw", "BGRX", 0, 1)
    return img.crop((l - fl, t - ft, r - fl, b - ft)), l - OX, t - OY


look = s.load_settings()          # live settings, changed from Edit > Settings
ARROW = [(0, 0), (0, 19), (5.2, 14.8), (14.5, 14)]
PAD = 22


@functools.lru_cache(maxsize=8)
def arrow_image(size, glow, color):
    """The mouse as a soft rounded arrow with a glow. Its tip is at (PAD, PAD)."""
    k = 4
    n = int((PAD * 2 + 20 * size) * k)
    pts = [((PAD + x * size) * k, (PAD + y * size) * k) for x, y in ARROW]

    def shape(fill, width):
        im = Image.new("RGBA", (n, n), ImageColor.getrgb(fill) + (0,))
        d = ImageDraw.Draw(im)
        d.polygon(pts, fill=fill)
        d.line(pts + pts[:2], fill=fill, width=int(width * k), joint="curve")
        for x, y in pts:
            r = width * k / 2
            d.ellipse((x - r, y - r, x + r, y + r), fill=fill)
        return im
    halo = shape(color, 5 * size).filter(ImageFilter.GaussianBlur(5 * k * (0.6 + 0.4 * size)))
    halo.putalpha(halo.getchannel("A").point(lambda a: min(255, int(a * 1.7 * glow))))
    out = Image.alpha_composite(halo, shape("#ffffff", 4.2 * size))
    out = Image.alpha_composite(out, shape(color, 1.4 * size))
    return out.resize((n // k, n // k), Image.LANCZOS)


def my_arrow():
    return arrow_image(round(look["mouse_size"], 2), round(look["mouse_glow"], 2),
                       look["mouse_color"])


EMPTY = "#ECE8F1"


def compose(arrow=True):
    img = Image.new("RGB", (W, H), EMPTY)
    for h in reversed(top_windows()):
        if inside(h) and not cloaked(h):
            shot = capture(h)
            if shot:
                img.paste(shot[0], shot[1:])
    if not arrow:
        return img
    x, y = cursor
    pic = my_arrow()
    img.paste(pic, (x - PAD, y - PAD), pic)
    return img


class Live:
    """The live picture for the app window. Windows does the shrinking, which is much faster,
    and the drawing surfaces are kept between pictures."""

    def __init__(self):
        self.made = {}             # name -> (size, dc, bitmap, bits)

    def surface(self, name, cw, ch):
        old = self.made.get(name)
        if old and old[0] == (cw, ch):
            return old[1], old[3]
        self.drop(name)
        dc, bits = gdi.CreateCompatibleDC(None), ctypes.c_void_p()
        head = BITMAPINFOHEADER(40, cw, -ch, 1, 32)
        bmp = gdi.CreateDIBSection(dc, ctypes.byref(head), 0, ctypes.byref(bits), None, 0)
        if not bmp:
            gdi.DeleteDC(dc)
            raise MemoryError("No room for the picture")
        gdi.SelectObject(dc, bmp)
        self.made[name] = ((cw, ch), dc, bmp, bits)
        return dc, bits

    def drop(self, name):
        old = self.made.pop(name, None)
        if old:
            gdi.DeleteDC(old[1])
            gdi.DeleteObject(old[2])

    def picture(self, size):
        vw, vh = size
        dst, bits = self.surface("view", vw, vh)
        r, g, b = ImageColor.getrgb(EMPTY)
        ctypes.memmove(bits, bytes((b, g, r, 0)) * (vw * vh), vw * vh * 4)
        gdi.SetStretchBltMode(dst, 4)
        gdi.SetBrushOrgEx(dst, 0, 0, None)
        show, covered = [], False
        for h in top_windows():            # front to back, until one covers everything
            if covered or not inside(h) or cloaked(h):
                continue
            show.append(h)
            l, t, r, b = rect(h)
            covered = l <= OX and t <= OY and r >= OX + W and b >= OY + H
        for h in reversed(show):
            fl, ft, fr, fb = full_rect(h)
            cw, ch = fr - fl, fb - ft
            if cw <= 0 or ch <= 0 or cw * ch > 40_000_000 or u.IsHungAppWindow(h):
                continue
            src, _ = self.surface(h, cw, ch)
            if not draws_itself(h):
                u.PrintWindow(h, src, 0)
            if not u.PrintWindow(h, src, 2):
                continue
            l, t, r, b = rect(h)
            x, y = round((l - OX) * vw / W), round((t - OY) * vh / H)
            gdi.StretchBlt(dst, x, y, round((r - OX) * vw / W) - x, round((b - OY) * vh / H) - y,
                           src, l - fl, t - ft, r - l, b - t, 0xCC0020)
        gdi.GdiFlush()
        for name in [n for n in self.made if n != "view" and n not in show]:
            self.drop(name)
        return ctypes.string_at(bits, vw * vh * 4)


# ------------------------------------------------------------ input
BTN = {"left": (0x201, 0x202, 0x203, 1), "right": (0x204, 0x205, 0x206, 2),
       "middle": (0x207, 0x208, 0x209, 16)}


def window_at(x, y):
    for h in top_windows():
        l, t, r, b = rect(h)
        if inside(h) and l <= OX + x < r and t <= OY + y < b and not cloaked(h) \
                and not u.GetWindowLongW(h, -20) & 0x20:
            return h
    return None


def child_at(h, x, y):
    while True:
        p = w.POINT(OX + x, OY + y)
        u.ScreenToClient(h, ctypes.byref(p))
        c = u.ChildWindowFromPointEx(h, p, 7)
        if not c or c == h:
            return h
        h = c


def client(h, x, y):
    p = w.POINT(OX + x, OY + y)
    u.ScreenToClient(h, ctypes.byref(p))
    return pack(p.x, p.y)


def menu_text(menu, i):
    b = ctypes.create_unicode_buffer(256)
    u.GetMenuStringW(menu, i, b, 256, 0x400)
    return b.value


class Pointer:
    """A mouse button being pressed, held and released on Claude's screen."""

    def __init__(self):
        self.held = None
        self.last = (0, 0, 0, "")
        self.target = None         # where this one types

    def down(self, x, y, button="left", mods=0):
        self.held = None
        top = window_at(x, y)
        if not top:
            return "Nothing there"
        u.SetWindowPos(top, None, 0, 0, 0, 0, 0x13)      # to front, not activated
        if cls(top) == "#32768":
            return self._menu(top, x, y)
        h = child_at(top, x, y)
        code = ask_window(h, 0x84, 0, pack(OX + x, OY + y))
        if code == -1:
            h = top
            code = ask_window(h, 0x84, 0, pack(OX + x, OY + y))
        root = u.GetAncestor(h, 2)
        if code == 20:
            post(root, 0x112, 0xF060)
            return "Closed the window"
        if code == 9:
            place(root, 0, 0, W, H)
            return "Filled Claude's screen"
        if code == 8:
            return "Minimize is off here. Use ai_release to give the window back"
        if code == 2 and button == "left":
            l, t, _, _ = full_rect(root)
            self.held = ("move", root, x - (l - OX), y - (t - OY))
            return "Holding the title bar"
        if code == 5:
            return self._menu_bar(root, x, y)
        if code in (6, 7):
            return "Scroll bars do not work here. Use ai_scroll"
        dn, up, dbl, mk = BTN[button]
        now = time.time()
        lx, ly, lt, lb = self.last
        double = (now - lt < 0.4 and abs(lx - x) < 4 and abs(ly - y) < 4 and lb == button
                  and u.GetClassLongW(h, -26) & 8)
        self.last = (0, 0, 0, "") if double else (x, y, now, button)
        self.target = h
        acted(h)
        pos = client(h, x, y)
        post(h, 0x200, mods, pos)
        post(h, dbl if double else dn, mk | mods, pos)
        self.held = ("button", h, up, mk | mods, mods)
        return f"Clicked in '{title(root)}'"

    def _menu_bar(self, root, x, y):
        bar = u.GetMenu(root)
        i = u.MenuItemFromPoint(root, bar, w.POINT(OX + x, OY + y)) if bar else -1
        if i < 0:
            return "No menu there"
        name = menu_text(bar, i)
        key = name[name.find("&") + 1:][:1].lower() if "&" in name else ""
        if key:
            post(root, 0x112, 0xF100, ord(key))
            time.sleep(0.25)
            tid = thread_of(root)[0]
            if any(cls(p) == "#32768" and thread_of(p)[0] == tid for p in top_windows()):
                return "Opened a menu"
        return "That menu did not open. Use ai_menu instead"

    def _menu(self, h, x, y):
        menu = ask_window(h, 0x1E1)
        i = u.MenuItemFromPoint(None, menu, w.POINT(OX + x, OY + y)) if menu else -1
        if i < 0:
            return "No menu item there"
        acted(h)
        post(h, 0x1E5, i)
        post(h, 0x100, 0x0D, 1)
        return "Chose a menu item"

    def hover(self, x, y):
        top = window_at(x, y)
        if top and cls(top) != "#32768":
            h = child_at(top, x, y)
            post(h, 0x200, 0, client(h, x, y))

    def move(self, x, y):
        if not self.held:
            return
        if self.held[0] == "move":
            place(self.held[1], x - self.held[2], y - self.held[3])
        else:
            post(self.held[1], 0x200, self.held[3], client(self.held[1], x, y))

    def up(self, x, y):
        if self.held and self.held[0] == "button":
            _, h, msg, _, mods = self.held
            if u.IsWindow(h):
                post(h, msg, mods, client(h, x, y))
        self.held = None


def focus_target(who):
    last_target = who.target
    if not last_target or not u.IsWindow(last_target):
        raise RuntimeError("Click where to type first (ai_click)")
    info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
    tid = thread_of(last_target)[0]
    if u.GetGUIThreadInfo(tid, ctypes.byref(info)):
        for h in (info.hwndMenuOwner, info.hwndFocus):
            if h:
                return h
    return last_target


def send_char(ch, who):
    h = focus_target(who)
    if ch == "\n":
        return send_keys([0x0D], who)
    if ch == "\t":
        return send_keys([0x09], who)
    raw = ch.encode("utf-16-le")
    for i in range(0, len(raw), 2):
        post(h, 0x102, int.from_bytes(raw[i:i + 2], "little"), 1)


def send_keys(vks, who):
    """Press a shortcut in the target app only, without touching the real keyboard."""
    h = focus_target(who)
    acted(h)
    mods = [v for v in vks if v in (0x10, 0x11, 0x12)]
    if any(v in (0x5B, 0x5C) for v in vks):
        raise ValueError("Windows-key shortcuts cannot be sent to one app")
    keys = [v for v in vks if v not in mods]
    alt = 0x12 in mods
    tid, me = thread_of(h)[0], s.kernel32.GetCurrentThreadId()
    attached = bool(mods) and u.AttachThreadInput(me, tid, True)
    before = (ctypes.c_ubyte * 256)()
    try:
        if attached:
            u.GetKeyboardState(before)
            state = (ctypes.c_ubyte * 256)(*before)
            for m in mods:
                state[m] = 0x80
                state[{0x10: 0xA0, 0x11: 0xA2, 0x12: 0xA4}[m]] = 0x80
            u.SetKeyboardState(state)
        for vk in keys:
            scan = u.MapVirtualKeyW(vk, 0) << 16 | (1 << 24 if vk in s.EXTENDED else 0) | 1
            post(h, 0x104 if alt else 0x100, vk, scan | (1 << 29 if alt else 0))
            time.sleep(0.05 if mods else 0.005)
            up = ctypes.c_int32(scan | 0xC0000000 | (1 << 29 if alt else 0)).value
            if not u.IsWindow(h):          # the shortcut closed it
                break
            u.PostMessageW(h, 0x105 if alt else 0x101, vk, up)
        if mods:
            time.sleep(0.05)
    finally:
        if attached:
            u.SetKeyboardState(before)
            u.AttachThreadInput(me, tid, False)


def wheel(x, y, direction, amount, mods=0):
    top = window_at(x, y)
    if not top:
        raise ValueError("Nothing there to scroll")
    h = child_at(top, x, y)
    msg = 0x20A if direction in ("up", "down") else 0x20E
    delta = 120 if direction in ("up", "right") else -120
    for _ in range(max(1, min(amount, 100))):
        post(h, msg, ((delta & 0xFFFF) << 16) | mods, pack(OX + x, OY + y))
        time.sleep(0.02)


# ------------------------------------------------------------ Claude's commands
ai = Pointer()
MODS = {"ctrl": 8, "shift": 4}


def check():
    if stopped.is_set():
        raise RuntimeError("STOPPED: the user stopped you. End your work now")
    if paused.is_set():
        raise RuntimeError("PAUSED: the user paused you, maybe halfway through this action. "
                           "Use ai_listen, then ai_screenshot to see where things are")
    s._corner()


def glide(x, y):
    if not (0 <= x < W and 0 <= y < H):
        raise ValueError(f"Claude's screen is {W}x{H}")
    for px, py in s.human_path(cursor[0], cursor[1], x, y):
        check()
        cursor[:] = [px, py]
        ai.move(px, py)
    if not ai.held:
        top = window_at(x, y)
        if top and cls(top) != "#32768":
            h = child_at(top, x, y)
            post(h, 0x200, 0, client(h, x, y))
        time.sleep(0.04)


def do_click(x, y, button="left", count=1, modifiers=""):
    if button not in BTN:
        raise ValueError("button must be left, right or middle")
    mods = sum(MODS[m] for m in modifiers.split("+") if m)
    glide(x, y)
    ai.last = (0, 0, 0, "")
    note = ""
    ripple.update(at=time.time(), pos=(x, y))
    for _ in range(max(1, min(count, 3))):
        note = ai.down(x, y, button, mods)
        time.sleep(0.05)
        ai.up(x, y)
        time.sleep(0.05)
    return note


def do_drag(from_x, from_y, to_x, to_y):
    glide(from_x, from_y)
    ai.down(from_x, from_y)
    try:
        time.sleep(0.06)
        glide(to_x, to_y)
    finally:
        ai.up(*cursor)
    return "Dragged"


def do_type(text):
    for ch in text.replace("\r\n", "\n"):
        check()
        send_char(ch, ai)
        time.sleep(0.008)
    return f"Typed {len(text)} characters"


def do_keys(keys):
    for combo in keys.split():
        check()
        send_keys(s._parse(combo), ai)
        time.sleep(0.04)
    return f"Pressed {keys}"


def do_scroll(direction, amount, x, y):
    if direction not in ("up", "down", "left", "right"):
        raise ValueError("direction must be up, down, left or right")
    glide(x, y)
    wheel(x, y, direction, amount)
    return f"Scrolled {direction}"


did = {"at": 0.0, "pid": 0}          # the last app that was clicked or typed into there
first_seen = {}


def acted(h):
    did.update(at=time.time(), pid=thread_of(h)[1])


class PROCESSENTRY32(ctypes.Structure):
    _fields_ = [("dwSize", w.DWORD), ("a", w.DWORD), ("pid", w.DWORD), ("b", ctypes.c_size_t),
                ("c", w.DWORD), ("d", w.DWORD), ("parent", w.DWORD), ("e", w.LONG),
                ("f", w.DWORD), ("name", w.WCHAR * 260)]


sig(s.kernel32, "CreateToolhelp32Snapshot", w.HANDLE, w.DWORD, w.DWORD)
sig(s.kernel32, "Process32FirstW", w.BOOL, w.HANDLE, ctypes.POINTER(PROCESSENTRY32))
sig(s.kernel32, "Process32NextW", w.BOOL, w.HANDLE, ctypes.POINTER(PROCESSENTRY32))


def parent_of(pid):
    snap = s.kernel32.CreateToolhelp32Snapshot(2, 0)
    e = PROCESSENTRY32(dwSize=ctypes.sizeof(PROCESSENTRY32))
    more = s.kernel32.Process32FirstW(snap, ctypes.byref(e))
    found = 0
    while more:
        if e.pid == pid:
            found = e.parent
            break
        more = s.kernel32.Process32NextW(snap, ctypes.byref(e))
    s.kernel32.CloseHandle(snap)
    return found


def is_app_window(h):
    """A normal window of an app, not a pop-up of Windows itself."""
    if not title(h) or cloaked(h) or u.GetAncestor(h, 3) != h:
        return False
    l, t, r, b = rect(h)
    owner = exe_of(h)
    if r - l < 80 or b - t < 60 or owner == "claude.exe" or thread_of(h)[1] == os.getpid():
        return False
    if owner in ("explorer.exe", ""):
        return cls(h) == "CabinetWClass"
    return owner not in ("shellexperiencehost.exe", "searchapp.exe",
                         "startmenuexperiencehost.exe")


def user_browser(h):
    """True for a browser window that was not opened for Claude."""
    return exe_of(h) in browser_names() and thread_of(h)[1] not in browser_pids


def follow():
    """Opening a file or program from Claude's screen opens it there, not on the user's."""
    now, tops = time.time(), top_windows()
    if not first_seen:
        first_seen.update({h: 0 for h in tops})
    for h in [h for h in first_seen if not u.IsWindow(h)]:
        del first_seen[h]
    for h in tops:
        born = first_seen.setdefault(h, now)
        if not born or now - born > 5 or h in parked:
            continue
        pid = thread_of(h)[1]
        if pid not in browser_pids and (
                born - did["at"] > 8 or did["pid"] not in (pid, parent_of(pid))):
            continue
        if is_app_window(h) and not user_browser(h) and lock.acquire(blocking=False):
            try:
                adopt(h)
            finally:
                lock.release()
            first_seen[h] = 0


user_fronts = []          # windows the user had in front, newest last


def keep_focus():
    """If an app on Claude's screen grabs the keyboard, hand it back to the user's window."""
    now = u.GetForegroundWindow()
    if not now:
        return
    if driving.is_set():
        if inside(now) or thread_of(now)[1] == os.getpid():
            return
        driving.clear()            # the user went back to another window
    if not inside(now):
        if now in user_fronts:
            user_fronts.remove(now)
        user_fronts.append(now)
        del user_fronts[:-8]
        return
    # A new window can be in front for a moment before it moves here, so skip those.
    back = next((h for h in reversed(user_fronts) if u.IsWindow(h) and u.IsWindowVisible(h)
                 and not u.IsIconic(h) and not inside(h)), None)
    if back:
        me, other = s.kernel32.GetCurrentThreadId(), thread_of(now)[0]
        joined = u.AttachThreadInput(me, other, True)
        u.SetForegroundWindow(back)
        if joined:
            u.AttachThreadInput(me, other, False)


def wait_new(before, launch, seconds=12, mine=None):
    """Run launch(), move the window it opens here, and leave the user's focus alone."""
    launch()
    end = time.time() + seconds
    while time.time() < end:
        time.sleep(0.04)
        for h in top_windows():
            if h in before or not is_app_window(h) or (
                    mine is not None and thread_of(h)[1] not in mine):
                continue
            if mine is None and user_browser(h):
                raise RuntimeError("That opened in the user's own browser. Use ai_browser for "
                                   "websites")
            note = adopt(h)
            time.sleep(0.3)
            return note
    raise RuntimeError("No new window opened. If the app was already open, find it with "
                       "list_windows and use ai_take")


PLACES = {"desktop": "shell:Desktop", "documents": "shell:Personal", "downloads": "shell:Downloads",
          "pictures": "shell:My Pictures", "music": "shell:My Music", "videos": "shell:My Video",
          "files": "shell:MyComputerFolder", "file explorer": "shell:MyComputerFolder",
          "explorer": "shell:MyComputerFolder", "explorer.exe": "shell:MyComputerFolder",
          "this pc": "shell:MyComputerFolder", "my computer": "shell:MyComputerFolder",
          "recycle bin": "shell:RecycleBinFolder"}
sig(shell, "SHGetFolderPathW", ctypes.c_long, w.HWND, ctypes.c_int, w.HANDLE, w.DWORD, w.LPWSTR)


def opens_with(path):
    """The program Windows uses for this kind of file."""
    find = ctypes.WinDLL("shlwapi").AssocQueryStringW
    find.argtypes = [w.DWORD, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.LPWSTR, ctypes.POINTER(w.DWORD)]
    out, n = ctypes.create_unicode_buffer(1024), w.DWORD(1024)
    return "" if find(0, 2, path.suffix, None, out, ctypes.byref(n)) else out.value


@functools.lru_cache(maxsize=1)
def start_apps():
    """Every app in the Start menu, Store apps included: name -> id."""
    done = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", "[Console]::OutputEncoding="
         "[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
        capture_output=True, encoding="utf-8", errors="replace", timeout=20,
        stdin=subprocess.DEVNULL, creationflags=0x08000000)
    apps = json.loads(done.stdout or "[]")
    return {a["Name"]: a["AppID"] for a in (apps if isinstance(apps, list) else [apps])}


def do_apps(search):
    names = sorted(n for n in start_apps() if search.lower() in n.lower())
    return ", ".join(names) or "No app with that name"


def do_open(target):
    """Open a program, file, folder, place or website on Claude's screen."""
    target = os.path.expandvars(target.strip().strip('"'))
    low = target.lower()
    known = {name.lower() for name in browsers()[0]} | {n.removesuffix(".exe") for n in browser_names()}
    if low in known | browser_names() | {"browser", "web browser"}:
        return do_browser("about:blank", low)
    if low.startswith(("http://", "https://", "www.")):
        return do_browser(target)
    path = Path(target).expanduser()
    before = set(top_windows())

    def start(program, args=None):
        if (shell.ShellExecuteW(None, "open", program, args, None, 4) or 0) <= 32:
            raise RuntimeError(f"Windows could not open {target!r}")
    if low in PLACES:
        return wait_new(before, lambda: start("explorer.exe", f"/n,{PLACES[low]}"))
    if path.is_absolute() and path.is_dir():
        return wait_new(before, lambda: start("explorer.exe", f'/n,"{path}"'))
    if path.is_absolute() and path.is_file():
        if Path(opens_with(path)).name.lower() in browser_names():
            return do_browser(path.as_uri())
        return wait_new(before, lambda: start(str(path)), 20)
    if path.is_absolute():
        raise ValueError(f"{target} does not exist")
    # A name: a program Windows knows, or anything in the Start menu.
    if ":" in target:
        return wait_new(before, lambda: start(target))
    apps = start_apps()
    match = [n for n in apps if n.lower() == low] or sorted(
        (n for n in apps if low.removesuffix(".exe") in n.lower()), key=len)
    if (shell.ShellExecuteW(None, "open", target, None, None, 4) or 0) > 32:
        return wait_new(before, lambda: None, 20)
    if not match:
        raise ValueError(f"No app called {target!r}. Use ai_apps to list what is installed")
    if match[0].lower() in known:
        return do_browser("about:blank", match[0].lower())
    return wait_new(before, lambda: start("explorer.exe", f"shell:AppsFolder\\{apps[match[0]]}"), 20)


def do_take(id):
    if u.IsWindow(id) and user_browser(id):
        raise ValueError("That is the browser the user is browsing with, so leave it alone. Use "
                         "ai_browser: it opens a separate one. Only the user can bring theirs over")
    return adopt(id)


DEFAULT = "Default browser"


class Pids(set):
    """Browsers started for Claude, remembered so a restarted app still knows its own."""
    FILE = HERE / ".browsers.json"

    def __init__(self):
        super().__init__()
        try:
            saved = json.loads(self.FILE.read_text(encoding="utf-8"))
            self.update(int(p) for p, exe in saved.items() if exe and exe_of_pid(int(p)) == exe)
        except (OSError, ValueError, AttributeError):
            pass

    def add(self, pid):
        super().add(pid)
        self.FILE.write_text(json.dumps({p: exe_of_pid(p) for p in self}), encoding="utf-8")


browser_pids = Pids()


def browsers():
    """Installed browsers by name, and the program of the PC's default browser."""
    import winreg as reg

    def read(top, path, name=""):
        try:
            with reg.OpenKey(top, path) as k:
                return reg.QueryValueEx(k, name)[0]
        except OSError:
            return ""

    def program(command):
        path = command.split('"')[1] if command.startswith('"') else command.split(" %")[0]
        return path if Path(path).is_file() else ""
    found = {}
    for top in (reg.HKEY_CURRENT_USER, reg.HKEY_LOCAL_MACHINE):
        base = r"Software\Clients\StartMenuInternet"
        try:
            with reg.OpenKey(top, base) as k:
                keys = [reg.EnumKey(k, i) for i in range(reg.QueryInfoKey(k)[0])]
        except OSError:
            continue
        for key in keys:
            exe = program(read(top, rf"{base}\{key}\shell\open\command"))
            if exe and "iexplore" not in exe.lower():
                found.setdefault(read(top, rf"{base}\{key}") or key, exe)
    choice = read(reg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\Shell\Associations"
                  r"\UrlAssociations\https\UserChoice", "ProgId")
    default = program(read(reg.HKEY_CLASSES_ROOT, rf"{choice}\shell\open\command")) if choice else ""
    return found, default


@functools.lru_cache(maxsize=1)
def browser_names():
    found, default = browsers()
    return {Path(p).name.lower() for p in [*found.values(), default] if p}


def do_browser(url, name=""):
    if not url.startswith(("http://", "https://", "about:", "file:")):
        url = "https://" + url
    found, default = browsers()
    asked = next((p for n, p in found.items() if name and name.removesuffix(".exe") in (
        n.lower(), Path(p).stem.lower())), "")
    exe = asked or found.get(look["browser"]) or default or next(iter(found.values()), "")
    if not exe:
        raise RuntimeError("No browser was found. The user can choose one in Edit > Settings")
    exe = Path(exe)
    profile = HERE / "browser-profile" / exe.stem.lower()
    profile.mkdir(parents=True, exist_ok=True)
    if exe.stem.lower() in ("firefox", "librewolf", "waterfox"):
        cmd = [str(exe), "-no-remote", "-profile", str(profile), "-new-window", url]
    else:
        # A separate profile, and flags that keep it drawing while off the real monitors.
        cmd = [str(exe), f"--user-data-dir={profile}", "--no-first-run",
               "--no-default-browser-check", "--disable-features=CalculateNativeWinOcclusion",
               "--force-renderer-accessibility", "--hide-crash-restore-bubble",
               "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
               f"--window-position={OX},{OY}", f"--window-size={W},{H}", "--new-window", url]

    def launch():
        # Browser553 takes its separate profile from this variable instead of an option.
        env = {**os.environ, "BROWSER553_DATA": str(profile)}
        browser_pids.add(subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                          stderr=subprocess.DEVNULL).pid)
    # Already open for Claude: the page becomes a new tab in that window.
    mine = next((h for h in parked if thread_of(h)[1] in browser_pids
                 and exe_of(h) == exe.name.lower()), None)
    if mine:
        cmd = [c for c in cmd if c not in ("--new-window", "-new-window")]
        launch()
        time.sleep(1.2)
        u.SetWindowPos(mine, None, 0, 0, 0, 0, 0x13)
        return f"Opened in a new tab of Claude's browser (id {mine})"
    try:
        # Only windows of browsers started here count, never the user's own browser windows.
        note = wait_new(set(top_windows()), launch, seconds=20, mine=browser_pids)
    except RuntimeError:
        raise RuntimeError(f"{exe.stem} did not open a separate window for Claude. The page may "
                           "have opened in the user's own browser. Tell them they can choose "
                           "another browser in Edit > Settings")
    h = next(iter(reversed(parked)))
    place(h, 0, 0, W, H)
    return note


def elements(h):
    import uiautomation as auto
    root = auto.ControlFromHandle(h)
    count = 0
    for c, _ in auto.WalkControl(root, includeTop=False, maxDepth=25):
        count += 1
        if count > 1500:
            return
        yield c


def my_window(h):
    if h:
        if not u.IsWindow(h) or not inside(h):
            raise ValueError("That window is not on Claude's screen")
        return h
    for x in top_windows():
        if inside(x) and title(x):
            return x
    raise ValueError("Claude's screen is empty. Use ai_open, ai_browser or ai_take")


def do_elements(id):
    out = []
    for c in elements(my_window(id)):
        name, r = (c.Name or "").strip(), c.BoundingRectangle
        if name and r.right > r.left and r.bottom > r.top:
            out.append(f"{c.ControlTypeName[:-7]} '{name[:80]}' at "
                       f"x={(r.left + r.right) // 2 - OX} y={(r.top + r.bottom) // 2 - OY}")
        if len(out) >= 150:
            break
    return "\n".join(out) or "No named elements"


def do_press(name, id, text):
    found = [c for c in elements(my_window(id)) if name.lower() in (c.Name or "").lower()]
    if not found:
        raise ValueError(f"Nothing named {name!r}. Use ai_elements")
    c = min(found, key=lambda e: len(e.Name))
    label, home = c.Name, my_window(id)
    r = c.BoundingRectangle
    x, y = (r.left + r.right) // 2 - OX, (r.top + r.bottom) // 2 - OY
    if 0 <= x < W and 0 <= y < H:
        glide(x, y)
    check()
    if text is not None:
        p = c.GetPattern(10002)
        if not p:
            raise RuntimeError("That element does not take text this way. Use ai_click and ai_type")
        p.SetValue(text)
        return f"Set '{label}'"
    for pid, act in ((10000, "Invoke"), (10015, "Toggle"), (10010, "Select")):
        p = c.GetPattern(pid)
        if p:
            acted(home)
            try:
                getattr(p, act)()
            except Exception:
                time.sleep(0.3)
                if u.IsWindow(home) and u.IsWindowVisible(home):
                    raise
            return f"Pressed '{label}'"
    return do_click(x, y)


def do_menu(path, id):
    h = my_window(id)
    menu = u.GetMenu(h)
    if not menu:
        raise RuntimeError("This app has no classic menu bar. Use ai_elements and ai_press")
    clean = lambda m, i: menu_text(m, i).split("\t")[0].replace("&", "").strip()
    parts = [p.strip().lower().rstrip(".") for p in path.split(">") if p.strip()]
    for depth, part in enumerate(parts):
        names = [clean(menu, i) for i in range(u.GetMenuItemCount(menu))]
        i = next((i for i, n in enumerate(names) if n.lower().rstrip(".") == part), None)
        if i is None:
            raise ValueError(f"No {part!r} here. Choices: {', '.join(n for n in names if n)}")
        child = u.GetSubMenu(menu, i)
        if child:
            ask_window(h, 0x117, child, i)       # lets the app fill it in
            menu = child
        elif depth == len(parts) - 1:
            acted(h)
            post(h, 0x111, u.GetMenuItemID(menu, i))
            return f"Chose {path}"
        else:
            raise ValueError(f"{names[i]!r} has nothing under it")
    return "Choices: " + ", ".join(n for n in (
        clean(menu, i) for i in range(u.GetMenuItemCount(menu))) if n)


def do_read(id):
    """All the text in a window: documents and pages first, then labels."""
    out, size = [], 0
    for c in elements(my_window(id)):
        text = ""
        if c.ControlTypeName in ("DocumentControl", "EditControl"):
            p = c.GetPattern(10014)
            text = p.DocumentRange.GetText(20000) if p else ""
            if not text:
                p = c.GetPattern(10002)
                text = p.Value if p else ""
        text = (text or c.Name or "").strip()
        if text and text not in out[-3:]:
            out.append(text)
            size += len(text)
        if size > 20000:
            out.append("(cut here)")
            break
    return "\n".join(out) or "No readable text. Use ai_screenshot"


def do_wait_for(name, gone, seconds, id):
    """Runs without the input lock, so the user can keep clicking meanwhile."""
    end = time.time() + max(0, min(seconds, 90))
    while True:
        check()
        try:
            there = any(name.lower() in (c.Name or "").lower() for c in elements(my_window(id)))
        except Exception:
            there = False
        if there != gone:
            return f"'{name}' is {'gone' if gone else 'there'}"
        if time.time() > end:
            raise RuntimeError(f"'{name}' did not {'go away' if gone else 'appear'} in time")
        time.sleep(0.4)


def do_shot():
    path = HERE / "claude-screen.png"
    compose().save(path)
    names = [f"id {h}: {title(h)}" for h in top_windows() if inside(h) and title(h)]
    return (f"Image saved: {path}\nImage positions are the click coordinates ({W}x{H}). "
            f"Windows: {'; '.join(names) or 'none'}")


# ------------------------------------------------------------ talking with the user
class Chat:
    """Messages between the user (in this app) and Claude (through commands)."""

    def __init__(self):
        self.unread, self.new = [], threading.Event()
        self.events = queue.Queue()        # things for the window to show
        self.request = None                # {"text", "kind", "answer", "done"}
        self.one = threading.Lock()

    def from_user(self, text):
        self.unread.append(text)
        self.new.set()

    def take(self):
        out, self.unread = self.unread, []
        self.new.clear()
        return out

    def away(self, kind):
        """The answer while the user is away: every question is allowed."""
        if kind == "ask":
            return "ALLOWED automatically: the user is away and turned on AFK mode"
        return ("The user is away (AFK mode) and cannot do this now. Do not work around it. "
                "Go on with other parts of the task, and list this with ai_say at the end")

    def ask(self, text, kind, seconds=95):
        if afk.is_set():
            self.events.put(("claude", text))
            self.events.put(("info", "Allowed automatically (AFK)" if kind == "ask" else
                             "Waiting for you: Claude could not do this while you were away"))
            return self.away(kind)
        with self.one:
            if self.request:
                return ("Your earlier request is still open on the user's screen. "
                        "Use ai_listen to wait for the answer")
            req = self.request = {"text": text, "kind": kind, "answer": None, "late": False,
                                  "done": threading.Event()}
        self.events.put(("claude", text))
        if not req["done"].wait(seconds):
            with self.one:
                if req["answer"] is None:
                    req["late"] = True
                    return ("NOT ANSWERED YET, so it is not allowed yet. The request stays on the "
                            "user's screen. Use ai_listen to wait for the answer")
        return req["answer"]

    def reply(self, req, answer):
        with self.one:
            if req["answer"] is not None:
                return
            req["answer"] = answer
            self.request = None
            if req["late"]:
                self.from_user(f"(answer to your request \"{req['text']}\") {answer}")
        req["done"].set()


chat = Chat()
busy = {"text": "", "until": 0.0}
last_seen = 0.0


def do_say(text):
    chat.events.put(("claude", text))
    return "Shown to the user"


def do_listen(seconds):
    chat.new.wait(max(1, min(seconds, 100)))
    return "" if chat.unread else "No message from the user"


def do_release(id):
    release(id or None)
    return "Given back"


COMMANDS = {"take": do_take, "apps": do_apps, "open": do_open, "browser": do_browser,
            "shot": do_shot, "click": do_click, "drag": do_drag, "type": do_type,
            "keys": do_keys, "scroll": do_scroll, "elements": do_elements,
            "press": do_press, "read": do_read, "menu": do_menu, "wait_for": do_wait_for, "release": do_release, "say": do_say, "listen": do_listen,
            "ask": lambda text: chat.ask(text, "ask"),
            "request": lambda text: chat.ask(text, "do"), "sync": lambda: ""}
FREE = {"wait_for", "say", "listen", "ask", "request", "sync", "apps"}      # do not touch any window
DOING = {"take": "moving a window", "open": "opening an app", "browser": "opening a website",
         "shot": "looking", "click": "clicking", "drag": "dragging", "type": "typing",
         "keys": "pressing keys", "scroll": "scrolling", "elements": "reading the window",
         "press": "pressing a button", "release": "tidying up", "listen": "listening to you",
         "ask": "waiting for your OK", "request": "waiting for your help", "say": "chatting",
         "sync": "working on your screen", "apps": "looking for an app",
         "read": "reading", "menu": "using a menu", "wait_for": "waiting for something to load"}


def handle(conn):
    global last_seen
    import uiautomation as auto
    with conn, auto.UIAutomationInitializerInThread():
        try:
            req = json.loads(conn.recv_bytes())
            cmd = req["cmd"]
            last_seen = time.time()
            busy.update(text=DOING.get(cmd, "working"), until=time.time() + 120)
            try:
                end = time.time() + 95
                while paused.is_set() and not stopped.is_set() and time.time() < end:
                    time.sleep(0.1)            # a pause simply holds Claude here
                if cmd not in FREE or cmd == "sync":
                    check()
                if cmd in FREE:
                    ok = COMMANDS[cmd](**req["args"])
                else:
                    with lock:
                        ok = COMMANDS[cmd](**req["args"])
                res = {"ok": ok}
            except Exception as err:
                res = {"error": f"{err or type(err).__name__}"}
            res["messages"] = chat.take()
            busy["until"] = time.time() + 1.5
            last_seen = time.time()
            conn.send_bytes(json.dumps(res).encode())
        except (OSError, EOFError, ValueError):
            busy["until"] = 0


def serve(listener):
    while True:
        try:
            conn = listener.accept()
        except Exception:
            time.sleep(0.05)
            continue
        threading.Thread(target=handle, args=(conn,), daemon=True).start()


# ------------------------------------------------------------ the window the user sees
CREAM, CARD, PINK, ROSE = "#F6F3F5", "#FFFFFF", "#F6DCE4", "#D98BA5"
BLUE, SKY, LILAC, MINT, PEACH = "#DCE8F6", "#8FB4DE", "#E8E3F1", "#D5EADF", "#F7E6D6"
INK, SOFT = "#3B3442", "#7C7385"
GREEN, AMBER, RED = "#4FA67C", "#D99A4E", "#C9586C"
FONT = "Segoe UI"


def mix(a, b, t):
    pa, pb = ([int(c[i:i + 2], 16) for i in (1, 3, 5)] for c in (a, b))
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(pa, pb))


def log_error():
    """Keep the last errors in tandem553.log (never what was typed or shown)."""
    import traceback
    path = HERE / "tandem553.log"
    old = path.read_text(encoding="utf-8")[-20000:] if path.exists() else ""
    path.write_text(old + time.strftime("%F %T ") + traceback.format_exc() + "\n", encoding="utf-8")


def ease(t):
    return 1 - (1 - min(max(t, 0), 1)) ** 3


class Puff(ctk.CTkButton):
    """A soft pill button whose colour melts on hover."""

    def __init__(self, parent, text, color, command, **kw):
        self.base = color
        opts = dict(height=36, corner_radius=10, font=(FONT, 13, "bold"), width=60)
        opts.update(kw)
        super().__init__(parent, text=text, fg_color=color, text_color=INK, hover=False,
                         command=command, **opts)
        self.level, self.goal, self.running = 0.0, 0.0, False
        self.bind("<Enter>", lambda e: self.melt(1.0), add="+")
        self.bind("<Leave>", lambda e: self.melt(0.0), add="+")

    def melt(self, goal):
        self.goal = goal
        if not self.running:
            self.running = True
            self.step()

    def step(self):
        self.level += (self.goal - self.level) * 0.3
        if abs(self.goal - self.level) < 0.03:
            self.level, self.running = self.goal, False
        self.configure(fg_color=mix(self.base, mix(self.base, ROSE, 0.55), self.level))
        if self.running:
            self.after(16, self.step)

    def recolor(self, text, color):
        self.base = color
        self.configure(text=text, fg_color=color)


class Status(tk.Canvas):
    """A plain dot: green ready, blue working, amber paused, red stopped."""
    COLORS = {"idle": GREEN, "busy": "#1e90ff", "paused": AMBER, "stopped": RED}

    def __init__(self, parent):
        super().__init__(parent, width=34, height=34, bg=CREAM, highlightthickness=0)

    def draw(self, mood):
        color, self_t = self.COLORS[mood], time.time() * 1.1 % 1
        self.delete("all")
        if mood == "busy":
            r = 7 + 9 * ease(self_t)
            self.create_oval(17 - r, 17 - r, 17 + r, 17 + r, width=2,
                             outline=mix(color, CREAM, self_t))
        self.create_oval(10, 10, 24, 24, fill=color, outline=mix(color, CREAM, 0.6), width=2)


class Toast:
    """A request that slides onto the user's real screen, on top of everything."""

    def __init__(self, app, req):
        self.app, self.req, self.leaving = app, req, False
        self.win = win = tk.Toplevel(app.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.attributes("-alpha", 0.0)
        win.configure(bg=ROSE)
        box = ctk.CTkFrame(win, fg_color=CREAM, corner_radius=0)
        box.pack(padx=3, pady=3, fill="both", expand=True)
        ask = req["kind"] == "ask"
        ctk.CTkLabel(box, text="Claude is asking" if ask else "Claude needs your help",
                     font=(FONT, 15, "bold"), text_color=INK).pack(anchor="w", padx=18, pady=(14, 2))
        ctk.CTkLabel(box, text=req["text"], font=(FONT, 13), text_color=INK, wraplength=330,
                     justify="left").pack(anchor="w", padx=18, pady=(0, 8))
        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=(6, 4))
        yes, no = ("Allow", "Don't allow") if ask else ("I did it", "Can't do it")
        good, bad = (("ALLOWED by the user", "NOT ALLOWED by the user") if ask else
                     ("DONE by the user", "The user cannot or will not do it"))
        self.labels = (yes, no)
        self.yes = Puff(row, yes, MINT, lambda: self.reply(yes, good), width=165)
        self.yes.pack(side="left", padx=4, expand=True, fill="x")
        self.no = Puff(row, no, PINK, lambda: self.reply(no, bad), width=165)
        self.no.pack(side="left", padx=4, expand=True, fill="x")
        self.more = tk.Label(box, text="\u25be  Add a note", bg=CREAM, fg=SOFT, cursor="hand2",
                             font=(FONT, 10), pady=5)
        self.more.pack(fill="x", padx=18, pady=(0, 6))
        self.more.bind("<Button-1>", lambda e: self.expand())
        self.box, self.opened = box, False
        self.entry = ctk.CTkTextbox(box, height=84, corner_radius=10, fg_color=CARD,
                                    border_width=2, border_color=PINK, text_color=INK,
                                    font=(FONT, 13), wrap="word")
        self.entry.bind("<KeyRelease>", lambda e: self.relabel())
        win.update_idletasks()
        self.w, self.h = max(win.winfo_reqwidth(), 380), win.winfo_reqheight()
        self.sw, self.sh = win.winfo_screenwidth(), win.winfo_screenheight()
        self.start = time.time()
        app.root.bell()
        self.step()

    def note(self):
        return self.entry.get("1.0", "end").strip()

    def relabel(self):
        """With a note, the buttons read "Allow, but..." so it is clear both are sent."""
        end = ", but..." if self.note() else ""
        for button, label in zip((self.yes, self.no), self.labels):
            if button.cget("text") != label + end:
                button.configure(text=label + end)

    def expand(self):
        self.opened = not self.opened
        self.more.configure(text="\u25b4  Hide the note" if self.opened else "\u25be  Add a note")
        if self.opened:
            self.entry.pack(fill="x", padx=18, pady=(0, 14))
            self.win.focus_force()
            self.entry.focus_set()
        else:
            self.entry.pack_forget()
        self.win.update_idletasks()
        self.from_h, self.to_h, self.grown = self.h, self.box.winfo_reqheight() + 6, time.time()
        self.grow()

    def grow(self):
        """Slide open upwards, so the pop-up stays at the bottom of the screen."""
        if self.leaving or not self.win.winfo_exists():
            return
        t = ease((time.time() - self.grown) / 0.25)
        self.h = round(self.from_h + (self.to_h - self.from_h) * t)
        self.win.geometry(f"{self.w}x{self.h}+{self.sw - self.w - 24}+{self.sh - self.h - 64}")
        if t < 1:
            self.win.after(16, self.grow)

    def reply(self, label, answer):
        note = self.note()
        self.app.bubble("you", label + (f", but: {note}" if note else ""))
        chat.reply(self.req, answer + (f', with this note, which you must follow: "{note}"'
                                       if note else ""))

    def step(self):
        t = ease((time.time() - self.start) / 0.35)
        if self.leaving:
            t = 1 - t
        x = self.sw - self.w - 24 + int((1 - t) * 120)
        self.win.geometry(f"{self.w}x{self.h}+{x}+{self.sh - self.h - 64}")
        self.win.attributes("-alpha", t)
        if self.leaving and t <= 0.01:
            self.win.destroy()
        elif t < 1 or self.leaving:
            self.win.after(16, self.step)

    def close(self):
        if not self.leaving:
            self.leaving, self.start = True, time.time()
            self.step()


class Settings:
    COLORS = ("#1e90ff", "#ff6fa5", "#9b7bff", "#24c08a", "#ff9a3c", "#ff4d5e")

    def __init__(self, app):
        self.app = app
        self.win = win = ctk.CTkToplevel(app.root, fg_color=CREAM)
        win.title("Settings")
        x, y = app.root.winfo_rootx() + 300, app.root.winfo_rooty()
        win.geometry(f"520x640+{x}+{max(y - 40, 0)}")
        win.resizable(False, False)
        win.after(150, win.lift)
        card = self.card("Claude's mouse")
        self.preview = tk.Canvas(card, width=110, height=100, bg=EMPTY, highlightthickness=0)
        self.preview.pack(side="right", padx=16, pady=(0, 14))
        rows = ctk.CTkFrame(card, fg_color="transparent")
        rows.pack(side="left", fill="both", expand=True, padx=16, pady=(0, 12))
        self.sliders = {k: self.slider(rows, name, k, low, high) for name, k, low, high in (
            ("Size", "mouse_size", 0.4, 2.5), ("Glow", "mouse_glow", 0, 1),
            ("Speed", "mouse_speed", 0.5, 4))}
        dots = ctk.CTkFrame(rows, fg_color="transparent")
        dots.pack(fill="x", pady=(8, 0))
        for color in self.COLORS:
            ctk.CTkButton(dots, text="", width=28, height=28, corner_radius=14, fg_color=color,
                          hover_color=mix(color, "#ffffff", 0.3),
                          command=lambda k=color: self.set(mouse_color=k)).pack(side="left", padx=3)
        Puff(dots, "Other", LILAC, self.other, height=28, corner_radius=14).pack(side="left", padx=6)

        card = self.card("Browser for Claude")
        self.names = [DEFAULT] + sorted(browsers()[0])
        self.browser = ctk.CTkOptionMenu(
            card, values=self.names, height=34, corner_radius=10, fg_color=BLUE, text_color=INK,
            button_color=SKY, button_hover_color=SKY, dropdown_fg_color=CARD,
            dropdown_text_color=INK, dropdown_hover_color=BLUE, font=(FONT, 13),
            command=lambda name: self.app.change(browser=name))
        self.browser.set(look["browser"] if look["browser"] in self.names else DEFAULT)
        self.browser.pack(fill="x", padx=16, pady=(0, 14))

        card = self.card("Rules for Claude")
        ctk.CTkLabel(card, text="Claude gets these with the prompt. After a change, copy the "
                     "prompt again for a new chat.", font=(FONT, 12), text_color=SOFT,
                     wraplength=440, justify="left").pack(anchor="w", padx=18)
        self.rules = ctk.CTkTextbox(card, height=110, corner_radius=10, fg_color=CREAM,
                                    text_color=INK, border_width=2, border_color=PINK,
                                    font=(FONT, 13), wrap="word")
        self.rules.pack(fill="x", padx=16, pady=(8, 14))
        self.rules.insert("1.0", look["rules"])

        row = ctk.CTkFrame(win, fg_color="transparent")
        row.pack(fill="x", padx=18, pady=12)
        Puff(row, "Reset everything", PINK, self.reset).pack(side="left")
        Puff(row, "Done", MINT, self.close, width=110).pack(side="right")
        win.protocol("WM_DELETE_WINDOW", self.close)
        self.show()

    def card(self, title):
        card = ctk.CTkFrame(self.win, fg_color=CARD, corner_radius=14)
        card.pack(fill="x", padx=18, pady=(16, 0))
        ctk.CTkLabel(card, text=title, font=(FONT, 15, "bold"),
                     text_color=INK).pack(anchor="w", padx=18, pady=(12, 4))
        return card

    def slider(self, parent, name, key, low, high):
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", pady=3)
        ctk.CTkLabel(row, text=name, width=50, anchor="w", font=(FONT, 13),
                     text_color=INK).pack(side="left")
        bar = ctk.CTkSlider(row, from_=low, to=high, progress_color=SKY, button_color=ROSE,
                            button_hover_color=ROSE, fg_color=BLUE,
                            command=lambda v: self.set(**{key: round(v, 2)}))
        bar.set(look[key])
        bar.pack(side="left", fill="x", expand=True)
        return bar

    def set(self, **values):
        self.app.change(**values)
        self.app.speed.set(look["mouse_speed"])
        self.show()

    def show(self):
        self.photo = ImageTk.PhotoImage(my_arrow())
        self.preview.delete("all")
        self.preview.create_image(55, 50, image=self.photo)

    def other(self):
        color = tkinter.colorchooser.askcolor(look["mouse_color"], parent=self.win)[1]
        if color:
            self.set(mouse_color=color)

    def reset(self):
        self.set(**{**s.DEFAULTS, "tour_done": True})
        self.browser.set(DEFAULT)
        for key, bar in self.sliders.items():
            bar.set(look[key])
        self.rules.delete("1.0", "end")
        self.rules.insert("1.0", look["rules"])

    def close(self):
        self.app.change(rules=self.rules.get("1.0", "end").strip())
        self.win.destroy()


class Tour:
    """A short animated introduction, shown the first time the app opens."""
    PAGES = [
        ("Welcome to Tandem553", "You and Claude can use this PC at the same time. "
         "Claude has its own mouse, so yours stays free."),
        ("A screen of its own", "Apps and websites that Claude uses open on a separate screen. "
         "You see everything live, and you can click and type there too."),
        ("Talk while it works", "Write a message at any time. Claude reads it at its next step "
         "and can answer you."),
        ("It asks before it acts", "When Claude needs your permission or your help, a request "
         "appears on your screen and stays until you answer."),
        ("You are in control", "Pause holds Claude where it is. Stop ends its work. "
         "Mouse, browser and rules are under Edit > Settings."),
        ("Get started", "Copy the prompt, paste it into a new chat in the Code tab of the Claude "
         "app, add your task and send it."),
    ]
    CW, CH = 560, 260

    def __init__(self, app):
        self.app, self.page, self.since, self.open = app, 0, time.time(), True
        self.cover = ctk.CTkFrame(app.root, fg_color=CREAM, corner_radius=0)
        self.cover.place(relx=0, rely=0, relwidth=1, relheight=1)
        card = ctk.CTkFrame(self.cover, fg_color=CARD, corner_radius=16)
        card.place(relx=0.5, rely=0.5, anchor="center")
        self.c = tk.Canvas(card, width=self.CW, height=self.CH, bg=EMPTY, highlightthickness=0)
        self.c.pack(padx=24, pady=(24, 14))
        self.title = ctk.CTkLabel(card, text="", font=(FONT, 22, "bold"), text_color=INK)
        self.title.pack()
        self.text = ctk.CTkLabel(card, text="", font=(FONT, 14), text_color=SOFT, wraplength=500,
                                 height=50)
        self.text.pack(pady=(4, 10))
        self.dots = tk.Canvas(card, width=140, height=14, bg=CARD, highlightthickness=0)
        self.dots.pack()
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=24, pady=(10, 20))
        self.skip = Puff(row, "Skip", LILAC, self.finish, width=90)
        self.skip.pack(side="left")
        self.next = Puff(row, "Next", BLUE, lambda: self.go(1), width=110)
        self.next.pack(side="right")
        self.back = Puff(row, "Back", LILAC, lambda: self.go(-1), width=90)
        self.back.pack(side="right", padx=8)
        self.letters = tkinter.font.Font(root=app.root, family=FONT, size=11)
        self.mine = ImageTk.PhotoImage(arrow_image(1.0, 0.0, "#3b3442"))
        self.its = ImageTk.PhotoImage(arrow_image(1.0, 0.8, look["mouse_color"]))
        self.go(0)
        self.step()

    def go(self, by):
        if self.page + by >= len(self.PAGES):
            return self.finish()
        self.page = max(0, self.page + by)
        self.since = time.time()
        self.next.recolor("Finish" if self.page == len(self.PAGES) - 1 else "Next",
                          MINT if self.page == len(self.PAGES) - 1 else BLUE)
        self.back.configure(state="normal" if self.page else "disabled")

    def finish(self):
        if self.open:
            self.open = False
            self.app.change(tour_done=True)
            self.cover.destroy()

    def box(self, x, y, w_, h_, fill, r=10, outline=""):
        """A rounded rectangle."""
        x2, y2 = x + w_, y + h_
        pts = (x + r, y, x + r, y, x2 - r, y, x2 - r, y, x2, y, x2, y + r, x2, y + r, x2, y2 - r,
               x2, y2 - r, x2, y2, x2 - r, y2, x2 - r, y2, x + r, y2, x + r, y2, x, y2, x, y2 - r,
               x, y2 - r, x, y + r, x, y + r, x, y)
        self.c.create_polygon(pts, smooth=True, fill=fill, outline=outline)

    def window(self, x, y, w_, h_, bar=BLUE):
        self.box(x, y, w_, h_, CARD, outline="#D5CEDD")
        self.box(x, y, w_, 24, bar)
        for i in range(3):
            self.c.create_oval(x + w_ - 16 - i * 13, y + 8, x + w_ - 8 - i * 13, y + 16,
                               fill=CARD, outline="")

    def mouse(self, pic, x, y):
        self.c.create_image(x - PAD, y - PAD, image=pic, anchor="nw")

    def say(self, x, y, text, size=11, fill=INK, bold=False, anchor="w"):
        self.c.create_text(x, y, text=text, anchor=anchor, fill=fill,
                           font=(FONT, size, "bold" if bold else "normal"))

    def step(self):
        if not self.open or not self.cover.winfo_exists():
            return
        try:
            t = time.time() - self.since
            title, text = self.PAGES[self.page]
            fade = ease(t / 0.4)
            self.title.configure(text=title, text_color=mix(CARD, INK, fade))
            self.text.configure(text=text, text_color=mix(CARD, SOFT, fade))
            self.dots.delete("all")
            for i in range(len(self.PAGES)):
                x = 70 + (i - (len(self.PAGES) - 1) / 2) * 18
                r = 5 if i == self.page else 3
                self.dots.create_oval(x - r, 7 - r, x + r, 7 + r, outline="",
                                      fill=SKY if i == self.page else LILAC)
            self.c.delete("all")
            getattr(self, f"page{self.page}")(t)
            self.c.move("all", (1 - fade) * 60, 0)
        except Exception:
            log_error()
        self.app.root.after(20, self.step)

    def page0(self, t):
        self.window(60, 40, 260, 170)
        self.window(280, 70, 220, 150, LILAC)
        self.mouse(self.mine, 170 + 70 * math.sin(t * 0.9), 125 + 32 * math.sin(t * 1.3))
        self.mouse(self.its, 390 + 60 * math.sin(t * 1.4 + 1), 150 + 34 * math.cos(t * 1.1))

    def page1(self, t):
        k = t % 5
        self.window(110, 25, 340, 210)
        self.say(135, 75, "Notes", 14, bold=True)
        text = "Meeting moved to 3 pm. Tell the team."
        shown = text[:int(max(0, k - 1.2) * 14)]
        self.box(130, 95, 300, 40, CREAM)
        self.say(142, 115, shown + ("|" if int(t * 2) % 2 and k > 1 else ""))
        go = ease(k / 0.9)
        self.mouse(self.its, 420 - 240 * go, 215 - 95 * go - 30 * math.sin(go * math.pi))
        if 0.9 < k < 1.4:
            r = 6 + 40 * (k - 0.9)
            self.c.create_oval(180 - r, 120 - r, 180 + r, 120 + r, outline=SKY, width=2)

    def page2(self, t):
        for i, (who, text) in enumerate((("me", "Use the blue folder, please"),
                                         ("it", "Understood. Moving the files there."),
                                         ("me", "And rename them by date"),
                                         ("it", "Done. 14 files renamed."))):
            p = ease((t - 0.3 - i * 0.7) / 0.4)
            if p > 0:
                w_ = 28 + self.letters.measure(text)
                x = 460 - w_ if who == "me" else 100
                y = 25 + i * 54 + (1 - p) * 20
                base = BLUE if who == "me" else CARD
                self.box(x, y, w_, 38, mix(EMPTY, base, p))
                self.say(x + 13, y + 19, text, fill=mix(EMPTY, INK, p))

    def page3(self, t):
        self.window(50, 30, 300, 190, LILAC)
        p = ease((t - 0.4) / 0.6)
        x = 560 - 330 * p
        self.box(x, 85, 300, 130, CARD, outline="#D5CEDD")
        self.say(x + 20, 110, "Claude is asking", 13, bold=True)
        self.say(x + 20, 136, "Can I send this email to the team?")
        press = 2.4 < t % 5 < 2.7
        self.box(x + 20, 160, 120, 36, mix(MINT, GREEN, 0.5) if press else MINT)
        self.say(x + 80, 178, "Allow", bold=True, anchor="center")
        self.box(x + 155, 160, 120, 36, PINK)
        self.say(x + 215, 178, "Don't allow", bold=True, anchor="center")
        q = ease((t % 5 - 1.3) / 0.9)
        self.mouse(self.mine, 200 + (x + 85 - 200) * q, 235 - 55 * q)

    def page4(self, t):
        held = int(t / 2) % 2
        self.box(150, 45, 125, 46, MINT if held else PEACH)
        self.say(212, 68, "Resume" if held else "Pause", 13, bold=True, anchor="center")
        self.box(290, 45, 125, 46, PINK)
        self.say(352, 68, "Stop", 13, bold=True, anchor="center")
        moving = (t // 4) * 2 + min(t % 4, 2)
        self.c.create_line(90, 175, 470, 175, fill="#D5CEDD", width=4, capstyle="round")
        self.mouse(self.its, 280 + 180 * math.sin(moving * 1.2), 170)
        self.say(280, 220, "Paused" if held else "Working", 12, SOFT, anchor="center")

    def page5(self, t):
        for i, name in enumerate(("Copy prompt", "Paste in Claude", "Send your task")):
            p = ease((t - 0.2 - i * 0.45) / 0.45)
            if p <= 0:
                continue
            x, y = 30 + i * 172, 80 + (1 - p) * 26
            self.box(x, y, 156, 100, mix(EMPTY, CARD, p))
            self.c.create_oval(x + 62, y + 14, x + 94, y + 46, fill=mix(EMPTY, SKY, p), outline="")
            self.say(x + 78, y + 30, str(i + 1), 13, CARD, True, "center")
            self.say(x + 78, y + 70, name, 12, mix(EMPTY, INK, p), True, "center")


class App:
    def __init__(self):
        ctk.set_appearance_mode("light")
        self.root = r = ctk.CTk(fg_color=CREAM)
        r.title("Tandem553")
        r.geometry(f"1180x660+{max((r.winfo_screenwidth() - 1180) // 2, 0)}+20")
        r.minsize(900, 520)
        self.note, self.toast, self.toast_req = ("", 0.0), None, None
        self.jobs, self.mouse = queue.Queue(), Pointer()
        self.hidden, self.settings, self.tour = False, None, None
        self.view, self.used, self.moving, self.spot = (W, H), 0.0, False, (0, 0, False)
        self.locked_out = False
        self.frame, self.photo, self.scale, self.off = None, None, 1.0, (0, 0)
        self.shown = [float(cursor[0]), float(cursor[1])]

        # Our own menus: a Windows menu bar freezes the whole app while it is open.
        self.drop = None
        strip = tk.Frame(r, bg=CARD)
        strip.pack(fill="x")
        for name, items in (("Edit", lambda: [("Settings          Ctrl+,", self.open_settings),
                                              ("Copy prompt", self.copy)]),
                            ("Help", lambda: [("Show the tour", self.show_tour)])):
            tab = tk.Label(strip, text=name, bg=CARD, fg=INK, font=(FONT, 10), padx=12, pady=5)
            tab.pack(side="left")
            tab.bind("<Enter>", lambda e: e.widget.configure(bg=LILAC))
            tab.bind("<Leave>", lambda e: e.widget.configure(bg=CARD))
            tab.bind("<Button-1>", lambda e, i=items: self.dropdown(e.widget, i()))
        r.bind_all("<Button-1>", self.click_away, add="+")
        r.bind("<Escape>", lambda e: self.close_drop())

        top = ctk.CTkFrame(r, fg_color="transparent")
        top.pack(fill="x", padx=18, pady=(12, 6))
        self.dot = Status(top)
        self.dot.pack(side="left")
        names = ctk.CTkFrame(top, fg_color="transparent")
        names.pack(side="left", padx=10)
        ctk.CTkLabel(names, text="Tandem553", font=(FONT, 20, "bold"), text_color=INK,
                     height=26).pack(anchor="w")
        self.status = ctk.CTkLabel(names, text="", font=(FONT, 12), text_color=SOFT, height=18)
        self.status.pack(anchor="w")
        self.stop_btn = Puff(top, "■  Stop", PINK, self.stop, width=100, height=42, corner_radius=12)
        self.stop_btn.pack(side="right", padx=5)
        self.pause_btn = Puff(top, "❚❚  Pause", PEACH, self.pause, width=110, height=42,
                              corner_radius=12)
        self.pause_btn.pack(side="right", padx=5)
        self.afk_btn = Puff(top, "AFK", LILAC, self.toggle_afk, width=70, height=42,
                            corner_radius=12)
        self.afk_btn.pack(side="right", padx=5)
        self.copy_btn = Puff(top, "Copy prompt", BLUE, self.copy, width=140, height=42,
                             corner_radius=12)
        self.copy_btn.pack(side="right", padx=5)

        Puff(top, "Settings", LILAC, self.open_settings, width=100, height=42,
             corner_radius=12).pack(side="right", padx=5)
        r.bind("<Control-comma>", lambda e: self.open_settings())

        self.top = top
        self.banner = ctk.CTkFrame(r, fg_color=PEACH, corner_radius=10)
        ctk.CTkLabel(self.banner, text="AFK mode is on. Every question from Claude is allowed "
                     "automatically.", font=(FONT, 13, "bold"), text_color=INK).pack(
                         side="left", padx=16, pady=7)
        Puff(self.banner, "Turn off", CARD, self.toggle_afk, height=28).pack(side="right", padx=8)

        body = ctk.CTkFrame(r, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=18, pady=(4, 16))
        side = ctk.CTkFrame(body, fg_color=CARD, corner_radius=16, width=300)
        side.pack(side="right", fill="y", padx=(14, 0))
        side.pack_propagate(False)
        ctk.CTkLabel(side, text="Chat with Claude", font=(FONT, 15, "bold"),
                     text_color=INK).pack(anchor="w", padx=20, pady=(14, 4))
        row = ctk.CTkFrame(side, fg_color="transparent")
        row.pack(side="bottom", fill="x", padx=12, pady=12)
        self.entry = ctk.CTkEntry(row, placeholder_text="Write to Claude", height=40,
                                  corner_radius=20, border_color=PINK, fg_color=CREAM,
                                  text_color=INK, font=(FONT, 13))
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<Return>", lambda e: self.send())
        Puff(row, "Send", SKY, self.send, width=64, height=40, corner_radius=20).pack(
            side="left", padx=(8, 0))
        self.log = ctk.CTkScrollableFrame(side, fg_color="transparent",
                                          scrollbar_button_color=LILAC,
                                          scrollbar_button_hover_color=PINK)
        self.log.pack(fill="both", expand=True, padx=6)

        left = ctk.CTkFrame(body, fg_color=CARD, corner_radius=16)
        left.pack(side="left", fill="both", expand=True)
        tools = ctk.CTkFrame(left, fg_color="transparent")
        tools.pack(fill="x", padx=14, pady=(10, 4))
        ctk.CTkLabel(tools, text="Claude's screen", font=(FONT, 15, "bold"),
                     text_color=INK).pack(side="left", padx=6)
        Puff(tools, "Give windows back", LILAC, lambda: self.later(release),
             height=32).pack(side="right", padx=4)
        self.opener = Puff(tools, "Open", BLUE, self.open_menu, height=32)
        self.opener.pack(side="right", padx=4)
        self.bring = Puff(tools, "Bring a window", LILAC, self.pick, height=32)
        self.bring.pack(side="right", padx=4)
        speed = ctk.CTkSlider(tools, from_=0.5, to=4, width=100, progress_color=SKY,
                              button_color=ROSE, button_hover_color=ROSE, fg_color=BLUE,
                              command=lambda v: self.change(mouse_speed=round(v, 2)))
        speed.set(look["mouse_speed"])
        self.speed = speed
        speed.pack(side="right", padx=(2, 10))
        ctk.CTkLabel(tools, text="Mouse speed", font=(FONT, 12), text_color=SOFT).pack(side="right")

        self.canvas = c = tk.Canvas(left, bg=EMPTY, highlightthickness=0, takefocus=1)
        c.pack(fill="both", expand=True, padx=14, pady=(4, 14))
        self.item = c.create_image(0, 0, anchor="nw")
        self.hint = c.create_text(0, 0, fill=SOFT, font=(FONT, 14), justify="center", text=(
            "Nothing open here yet\n\n1.  Press Copy prompt\n2.  Paste it in a new chat in the "
            "Code tab of the Claude app\n3.  Add your task and send it"))
        self.ring = c.create_oval(0, 0, 0, 0, outline=SKY, width=3, state="hidden")
        self.arrow = c.create_image(0, 0, anchor="nw")
        self.arrow_pic = self.arrow_photo = None
        for n, b in ((1, "left"), (2, "middle"), (3, "right")):
            c.bind(f"<ButtonPress-{n}>", lambda e, b=b: self.press(e, b))
            c.bind(f"<ButtonRelease-{n}>", lambda e: self.pointer(self.mouse.up, e))
            c.bind(f"<B{n}-Motion>", lambda e: self.on_motion(e, True))
        c.bind("<Motion>", lambda e: self.on_motion(e, False))
        c.bind("<MouseWheel>", self.on_wheel)
        c.bind("<Key>", self.on_key)
        r.protocol("WM_DELETE_WINDOW", self.close)
        self.bubble("claude", "Messages between you and Claude appear here. You can write at any time while it works.")
        # Claude starts the app with --quiet. The tour then waits for the next normal start.
        if not look["tour_done"] and "--quiet" not in sys.argv:
            self.show_tour()
        self.hwnd = r.winfo_id()
        self.frame_hwnd = u.GetAncestor(self.hwnd, 2)
        threading.Thread(target=self.user_loop, daemon=True).start()
        threading.Thread(target=self.capture_loop, daemon=True).start()
        self.tick()

    def show_tour(self):
        if not (self.tour and self.tour.open):
            self.tour = Tour(self)

    # -------- settings
    def change(self, **values):
        """Use a setting right away, and save it once the user stops moving the slider."""
        look.update(values)
        if getattr(self, "saving", None):
            self.root.after_cancel(self.saving)
        self.saving = self.root.after(300, lambda: s.save_settings(**look))

    def open_settings(self):
        if self.settings and self.settings.win.winfo_exists():
            self.settings.win.lift()
        else:
            self.settings = Settings(self)

    # -------- buttons
    def copy(self):
        if self.settings and self.settings.win.winfo_exists():
            look["rules"] = self.settings.rules.get("1.0", "end").strip()
        s.save_settings(**look)
        with lock:
            s.copy_prompt()
        self.copy_btn.recolor("Copied!", MINT)
        self.root.after(1800, lambda: self.copy_btn.recolor("Copy prompt", BLUE))

    def flag(self):
        if stopped.is_set() or paused.is_set():
            s.HOLD.write_text("STOPPED" if stopped.is_set() else "PAUSED")
        else:
            for _ in range(20):        # another program may be looking at it
                try:
                    return s.HOLD.unlink(missing_ok=True)
                except PermissionError:
                    time.sleep(0.01)

    def pause(self):
        paused.clear() if paused.is_set() else paused.set()
        on = paused.is_set()
        self.pause_btn.recolor("▶  Resume" if on else "❚❚  Pause", MINT if on else PEACH)
        self.flag()

    def stop(self):
        stopped.clear() if stopped.is_set() else stopped.set()
        on = stopped.is_set()
        self.stop_btn.recolor("▶  Start" if on else "■  Stop", MINT if on else PINK)
        if on and chat.request:
            chat.reply(chat.request, "STOPPED by the user. End your work now")
        self.flag()

    def dropdown(self, under, items):
        again = self.drop and self.drop.under is under
        self.close_drop()
        if again:
            return
        box = self.drop = tk.Frame(self.root, bg=CARD, highlightbackground="#D5CEDD",
                                   highlightthickness=1)
        box.under = under
        for text, command in items:
            row = tk.Label(box, text=text, bg=CARD, fg=INK if command else SOFT, font=(FONT, 10),
                           anchor="w", padx=14, pady=6)
            row.pack(fill="x")
            if command:
                row.bind("<Enter>", lambda e: e.widget.configure(bg=BLUE))
                row.bind("<Leave>", lambda e: e.widget.configure(bg=CARD))
                row.bind("<ButtonRelease-1>", lambda e, c=command: (self.close_drop(), c()))
        box.update_idletasks()
        x = under.winfo_rootx() - self.root.winfo_rootx()
        x = max(4, min(x, self.root.winfo_width() - box.winfo_reqwidth() - 8))
        box.place(x=x, y=under.winfo_rooty() - self.root.winfo_rooty() + under.winfo_height() + 2)
        box.lift()

    def close_drop(self):
        if self.drop:
            self.drop.destroy()
            self.drop = None

    def click_away(self, e):
        if e.widget is not self.canvas:
            self.take_back()
        if self.drop:
            w_ = str(e.widget)
            if not w_.startswith((str(self.drop), str(self.drop.under))):
                self.close_drop()

    def toggle_afk(self):
        if afk.is_set():
            self.set_afk(False)
        else:
            self.dropdown(self.afk_btn, [
                ("While you are away, Claude's questions are all answered with Allow,", None),
                ("including sending, buying and deleting. Stop still works.", None),
                ("Turn on AFK mode", lambda: self.set_afk(True))])

    def set_afk(self, on):
        afk.set() if on else afk.clear()
        self.afk_btn.recolor("AFK on" if on else "AFK", PEACH if on else LILAC)
        if on:
            self.banner.pack(fill="x", padx=18, pady=(2, 4), after=self.top)
            req = chat.request
            if req:
                self.bubble("info", "Answered automatically (AFK)")
                chat.reply(req, chat.away(req["kind"]))
        else:
            self.banner.pack_forget()

    def open_menu(self):
        import tkinter.filedialog as ask

        def choose(fn):
            path = fn(parent=self.root)
            if path:
                self.later(do_open, os.path.normpath(path))
        self.dropdown(self.opener, [
            ("Browser for Claude", lambda: self.later(do_open, "browser")),
            ("Files", lambda: self.later(do_open, "files")),
            ("Choose a file or program...", lambda: choose(ask.askopenfilename)),
            ("Choose a folder...", lambda: choose(ask.askdirectory))])

    def own_browser(self, h):
        self.dropdown(self.bring, [
            ("This is the browser you are using now.", None),
            ("Open a separate browser for Claude instead", lambda: self.later(do_open, "browser")),
            ("Hand over my own browser window", lambda: self.later(adopt, h))])

    def pick(self):
        items = []
        for x in s._windows():
            h = x["id"]
            if h in parked or cloaked(h) or cls(h) in ("Progman", "WorkerW", "Shell_TrayWnd") \
                    or exe_of(h) == "claude.exe" or thread_of(h)[1] == os.getpid():
                continue
            if user_browser(h):
                items.append((x["title"][:44] + "  (your browser)", lambda h=h: self.own_browser(h)))
            else:
                items.append((x["title"][:60], lambda h=h: self.later(adopt, h)))
        self.dropdown(self.bring, items[:14] or [("No other windows are open", None)])

    def send(self):
        text = self.entry.get().strip()
        if text:
            self.entry.delete(0, "end")
            chat.from_user(text)
            self.bubble("you", text)
            if time.time() - last_seen > 100:
                self.bubble("info", "Claude isn't working right now. It will read this the next "
                                    "time it does something here.")

    def bubble(self, who, text):
        color = {"you": BLUE, "claude": LILAC, "info": CARD}[who]
        label = ctk.CTkLabel(self.log, text=text, fg_color=CARD, corner_radius=16, wraplength=190,
                             justify="left", font=(FONT, 11 if who == "info" else 13),
                             text_color=CARD, padx=10, pady=7)
        label.pack(anchor="e" if who == "you" else "w", pady=4, padx=(30, 4) if who == "you" else (4, 30))
        start = time.time()

        def melt():
            t = ease((time.time() - start) / 0.35)
            label.configure(fg_color=mix(CARD, color, t),
                            text_color=mix(CARD, SOFT if who == "info" else INK, t))
            self.log._parent_canvas.yview_moveto(1.0)
            if t < 1:
                self.root.after(16, melt)
        self.root.after(20, melt)

    # -------- the user's mouse and keyboard on Claude's screen
    def point(self, e):
        return (min(max(int((e.x - self.off[0]) / self.scale), 0), W - 1),
                min(max(int((e.y - self.off[1]) / self.scale), 0), H - 1))

    def pointer(self, fn, e):
        self.jobs.put((fn, *self.point(e)))

    def press(self, e, button):
        mods = (8 if e.state & 4 else 0) | (4 if e.state & 1 else 0)
        self.jobs.put((self.click, *self.point(e), button, mods))

    def click(self, x, y, button, mods):
        """The user clicks on Claude's screen. That app then gets the real keyboard, so typing,
        paste, shortcuts and every language work as usual."""
        self.used = time.time()
        self.mouse.down(x, y, button, mods)
        top = window_at(x, y)
        if not top or cls(top) == "#32768":
            return
        front = u.GetForegroundWindow()
        if front != top and (driving.is_set() or thread_of(front)[1] == os.getpid()):
            driving.set()
            self.no_activate(True)
            u.SetForegroundWindow(top)

    def no_activate(self, on):
        """While the user works on Claude's screen, clicks here must not take the keyboard back."""
        style = u.GetWindowLongW(self.frame_hwnd, -20)
        u.SetWindowLongW(self.frame_hwnd, -20, style | 0x8000000 if on else style & ~0x8000000)
        self.locked_out = on

    def take_back(self):
        """A click anywhere else in the app: chat and buttons need the keyboard again."""
        driving.clear()
        if self.locked_out:
            self.no_activate(False)
            u.SetForegroundWindow(self.frame_hwnd)

    def on_motion(self, e, held):
        self.spot = (*self.point(e), held)
        if not self.moving:                    # only the newest position matters
            self.moving = True
            self.jobs.put((self.moved,))

    def moved(self):
        self.moving = False
        x, y, held = self.spot
        self.used = time.time()
        (self.mouse.move if held else self.mouse.hover)(x, y)

    def later(self, fn, *args):
        """Slow work, such as opening an app, next to the user's clicks instead of before them."""
        def run():
            try:
                with lock:
                    fn(*args)
            except Exception as err:
                self.note = (str(err), time.time())
        threading.Thread(target=run, daemon=True).start()

    def on_wheel(self, e):
        self.jobs.put((wheel, *self.point(e), "up" if e.delta > 0 else "down",
                       max(1, abs(e.delta) // 120)))

    def on_key(self, e):
        if e.keycode in (0x10, 0x11, 0x12, 0x14, 0x5B, 0x5C):
            return "break"
        ctrl, alt = e.state & 4, e.state & 0x20000
        if e.char and e.char.isprintable() and (not (ctrl or alt) or (ctrl and alt)):
            self.jobs.put((send_char, e.char, self.mouse))
        else:
            mods = [v for on, v in ((ctrl, 0x11), (alt, 0x12), (e.state & 1, 0x10)) if on]
            self.jobs.put((send_keys, mods + [e.keycode], self.mouse))
        return "break"

    def user_loop(self):
        while True:
            fn, *args = self.jobs.get()
            try:
                fn(*args)              # never waits for Claude
            except Exception as err:
                self.note = (str(err), time.time())

    def capture_loop(self):
        turn, old, live = 0, None, Live()
        while True:
            start = time.time()
            # Windows can lose the window's timer message, which would leave the app asleep until
            # the mouse touches it. An empty message wakes it, and overdue timers then run.
            u.PostMessageW(self.hwnd, 0, 0, 0)
            try:
                for h in [h for h in list(parked) if not u.IsWindow(h)]:
                    parked.pop(h, None)
                    save_parked()
                turn += 1
                if turn % 3 == 0 or not parked:
                    pull_popups()
                    follow()
                keep_focus()
                if self.locked_out and not driving.is_set():
                    self.no_activate(False)
                if not self.hidden:
                    size = self.view
                    raw = live.picture(size)
                    if raw != old:             # unchanged pictures cost nothing more
                        old = raw
                        self.frame = Image.frombuffer("RGB", size, raw, "raw", "BGRX", 0, 1)
            except Exception as err:
                self.note = (str(err), time.time())
            # Quick while someone is working there, slower otherwise to stay light on the PC.
            active = time.time() - self.used < 3 or time.time() < busy["until"]
            pause = 0.3 if self.hidden or not parked else 0.033 if active else 0.1
            time.sleep(max(0.004, pause - (time.time() - start)))

    # -------- animation, about 40 times a second
    def tick(self):
        try:
            self.paint()
        except Exception as err:
            self.note = (str(err), time.time())
            log_error()
        self.root.after(25, self.tick)

    def paint(self):
        c, now = self.canvas, time.time()
        self.hidden = self.root.state() == "iconic"
        cw, ch = max(c.winfo_width(), 50), max(c.winfo_height(), 50)
        self.scale = min(cw / W, ch / H)
        self.view = max(1, int(W * self.scale)), max(1, int(H * self.scale))
        self.off = (cw - self.view[0]) // 2, (ch - self.view[1]) // 2
        frame, self.frame = self.frame, None
        if frame:
            if self.photo and (self.photo.width(), self.photo.height()) == frame.size:
                self.photo.paste(frame)
            else:
                self.photo = ImageTk.PhotoImage(frame)
                c.itemconfig(self.item, image=self.photo)
            c.coords(self.item, *self.off)
            c.coords(self.hint, cw // 2, ch // 2)
            c.itemconfig(self.hint, state="hidden" if parked else "normal")
        for i in (0, 1):
            self.shown[i] += (cursor[i] - self.shown[i]) * 0.55
        x, y = (self.off[i] + self.shown[i] * self.scale for i in (0, 1))
        pic = my_arrow()
        if pic is not self.arrow_pic:
            self.arrow_pic, self.arrow_photo = pic, ImageTk.PhotoImage(pic)
            c.itemconfig(self.arrow, image=self.arrow_photo)
            c.itemconfig(self.ring, outline=look["mouse_color"])
        c.coords(self.arrow, x - PAD, y - PAD)
        t = (now - ripple["at"]) / 0.45
        if t < 1:
            r = 5 + 24 * ease(t)
            rx, ry = (self.off[i] + ripple["pos"][i] * self.scale for i in (0, 1))
            c.coords(self.ring, rx - r, ry - r, rx + r, ry + r)
            c.itemconfig(self.ring, state="normal", width=max(1, int(4 * (1 - t))))
        else:
            c.itemconfig(self.ring, state="hidden")

        working = now < busy["until"]
        if stopped.is_set():
            text, mood = "Stopped. Press Start to let Claude work again", "stopped"
        elif paused.is_set():
            text, mood = "Paused. Claude is waiting for you", "paused"
        elif working:
            text, mood = f"Claude is {busy['text']}" + "." * (int(now * 3) % 4), "busy"
        else:
            text, mood = "Ready", "idle"
        if now - self.note[1] < 5:
            text = self.note[0][:90]
        if self.status.cget("text") != text:
            self.status.configure(text=text)
        self.dot.draw(mood)

        while not chat.events.empty():
            self.bubble(*chat.events.get())
        req = chat.request
        if req is not self.toast_req:
            if self.toast:
                self.toast.close()
            self.toast_req, self.toast = req, None
            if req:
                self.toast = Toast(self, req)

    def close(self):
        s.save_settings(**look)
        for h in list(parked):             # Claude's own browser closes with the app
            if thread_of(h)[1] in browser_pids:
                parked.pop(h)
                u.PostMessageW(h, 0x10, 0, 0)
        release()
        LINK.unlink(missing_ok=True)
        s.HOLD.unlink(missing_ok=True)
        self.root.destroy()
        os._exit(0)


def main():
    main.mutex = s.kernel32.CreateMutexW(None, False, "Local\\ClaudeScreenViewer")
    if ctypes.get_last_error() == 183:         # already open: show that one
        for x in s._windows():
            if x["title"] == "Tandem553":
                u.ShowWindow(x["id"], 9)
                u.SetForegroundWindow(x["id"])
        return
    s.HOLD.unlink(missing_ok=True)
    if PARKED.exists():            # left over after a crash
        try:
            for x in json.loads(PARKED.read_text()):
                give_back(x["id"], x)
        except (ValueError, KeyError):
            pass
        PARKED.unlink()
    key = secrets.token_hex(32)
    address = r"\\.\pipe\claude-screen-" + secrets.token_hex(8)
    listener = Listener(address, "AF_PIPE", authkey=key.encode())
    app = App()
    threading.Thread(target=serve, args=(listener,), daemon=True).start()
    LINK.write_text(json.dumps({"address": address, "key": key}))
    app.root.mainloop()


if __name__ == "__main__":
    main()
