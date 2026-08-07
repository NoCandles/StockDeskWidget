from __future__ import annotations

import json
import os
import ctypes
import calendar
import math
from bisect import bisect_left
from concurrent.futures import ThreadPoolExecutor, as_completed
import _tkinter
import queue
import shutil
import statistics
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import tkinter as tk
from tkinter import colorchooser, messagebox

try:
    import pystray
    from PIL import Image, ImageDraw, ImageGrab, ImageTk
except ImportError:  # Source mode remains usable without optional tray packages.
    pystray = None
    Image = ImageDraw = ImageGrab = ImageTk = None


APP_NAME = "浮盈"
APP_VERSION = "2.3.2"
APP_AUTHOR = "没有蜡烛"
APP_CONTACT = "1414324637@qq.com"
WINDOW_WIDTH = 288
FULL_HEIGHT = 440
COMPACT_HEIGHT = 174
LIST_VIEWPORT_HEIGHT = 230
TASKBAR_WIDGET_WIDTH = 158
TASKBAR_WIDGET_HEIGHT = 42
TASKBAR_SUMMARY_WIDTH = 152
TASKBAR_RESIZE_HANDLE_WIDTH = 6
TASKBAR_HOLDING_WIDTH = 136
TASKBAR_POPUP_WIDTH = 150
TASKBAR_POPUP_HEIGHT = 130
WINDOW_OPACITY = 0.74
BG = "#EAF2F6"
PANEL = "#F4F8FA"
PANEL_HOVER = "#DCEAF2"
TEXT = "#18232D"
MUTED = "#657582"
LINE = "#FFFFFF"
ACCENT = "#0A84FF"
ACCENT_HOVER = "#0077ED"
CONTROL = "#DFEAF0"
CONTROL_HOVER = "#D2E1E9"
HINT = "#82919C"
PROFIT = "#FF453A"  # Chinese market convention: red is up/profit.
LOSS = "#30B96A"
WARNING = "#E88B00"

MARKET_CONFIG = {
    "CN": {
        "label": "A股",
        "timezone": "Asia/Shanghai",
        "sessions": ((9 * 60 + 30, 11 * 60 + 30), (13 * 60, 15 * 60)),
    },
    "HK": {
        "label": "港股",
        "timezone": "Asia/Hong_Kong",
        "sessions": ((9 * 60 + 30, 12 * 60), (13 * 60, 16 * 60)),
    },
    "US": {
        "label": "美股",
        "timezone": "America/New_York",
        "sessions": ((9 * 60 + 30, 16 * 60),),
    },
}

# Official 2026 full-day exchange closures. Weekends are handled separately.
MARKET_HOLIDAYS_2026 = {
    "CN": {
        "2026-01-01", "2026-01-02",
        "2026-02-16", "2026-02-17", "2026-02-18", "2026-02-19", "2026-02-20", "2026-02-23",
        "2026-04-06",
        "2026-05-01", "2026-05-04", "2026-05-05",
        "2026-06-19",
        "2026-09-25",
        "2026-10-01", "2026-10-02", "2026-10-05", "2026-10-06", "2026-10-07",
    },
    "HK": {
        "2026-01-01",
        "2026-02-17", "2026-02-18", "2026-02-19",
        "2026-04-03", "2026-04-06", "2026-04-07",
        "2026-05-01", "2026-05-25",
        "2026-07-01",
        "2026-10-01", "2026-10-19",
        "2026-12-25",
    },
    "US": {
        "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03",
        "2026-05-25", "2026-06-19", "2026-07-03", "2026-09-07",
        "2026-11-26", "2026-12-25",
    },
}

MARKET_EARLY_CLOSE_2026 = {
    "HK": {"2026-12-24": 12 * 60, "2026-12-31": 12 * 60},
    "US": {"2026-07-02": 13 * 60, "2026-11-27": 13 * 60, "2026-12-24": 13 * 60},
}

DYNAMIC_MARKET_HOLIDAYS: dict[int, dict[str, set[str]]] = {}
INSTANCE_MUTEX_HANDLE = None
INSTANCE_SHOW_EVENT_HANDLE = None


def enable_process_dpi_awareness() -> None:
    if os.name != "nt":
        return
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except (AttributeError, OSError, ctypes.ArgumentError):
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError, ctypes.ArgumentError):
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except (AttributeError, OSError):
                pass


enable_process_dpi_awareness()


def acquire_single_instance() -> bool:
    global INSTANCE_MUTEX_HANDLE, INSTANCE_SHOW_EVENT_HANDLE
    if os.environ.get("STOCK_WIDGET_TEST_ALLOW_MULTI") == "1":
        return True
    if os.name != "nt":
        return True
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateEventW.restype = ctypes.c_void_p
        INSTANCE_SHOW_EVENT_HANDLE = kernel32.CreateEventW(None, True, False, "Local\\StockDeskWidget.Show.v2")
        INSTANCE_MUTEX_HANDLE = kernel32.CreateMutexW(None, False, "Local\\StockDeskWidget.SingleInstance.v2")
        if kernel32.GetLastError() != 183:
            return True
        if INSTANCE_SHOW_EVENT_HANDLE:
            kernel32.SetEvent(ctypes.c_void_p(INSTANCE_SHOW_EVENT_HANDLE))
        user32 = ctypes.windll.user32
        user32.FindWindowW.restype = ctypes.c_void_p
        hwnd = user32.FindWindowW(None, f"{APP_NAME} · 股票桌面小组件")
        if hwnd:
            user32.ShowWindow(ctypes.c_void_p(hwnd), 5)
            user32.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(-1), 0, 0, 0, 0, 0x0053)
        return False
    except (AttributeError, OSError, ctypes.ArgumentError):
        return True


def is_network_available() -> bool:
    if os.name != "nt":
        return True
    try:
        flags = ctypes.c_ulong()
        return bool(ctypes.windll.wininet.InternetGetConnectedState(ctypes.byref(flags), 0))
    except (AttributeError, OSError, ctypes.ArgumentError):
        return True


def get_dpi_for_point(x: int, y: int) -> int:
    if os.name != "nt":
        return 96
    try:
        class Point(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

        user32 = ctypes.windll.user32
        monitor = user32.MonitorFromPoint(Point(x, y), 2)
        dpi_x, dpi_y = ctypes.c_uint(96), ctypes.c_uint(96)
        if monitor and ctypes.windll.shcore.GetDpiForMonitor(ctypes.c_void_p(monitor), 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y)) == 0:
            return max(96, int(dpi_x.value))
    except (AttributeError, OSError, ctypes.ArgumentError):
        pass
    return 96


def clamp_window_position(window: tk.Misc, x: int, y: int, width: int, height: int, margin: int = 20) -> tuple[int, int]:
    """Keep saved desktop geometry reachable after monitor topology changes."""
    if os.name == "nt":
        try:
            user32 = ctypes.windll.user32
            left = user32.GetSystemMetrics(76)
            top = user32.GetSystemMetrics(77)
            right = left + user32.GetSystemMetrics(78)
            bottom = top + user32.GetSystemMetrics(79)
        except (AttributeError, OSError, ctypes.ArgumentError):
            left, top, right, bottom = 0, 0, window.winfo_screenwidth(), window.winfo_screenheight()
    else:
        left, top, right, bottom = 0, 0, window.winfo_screenwidth(), window.winfo_screenheight()
    safe_x = max(left + margin, min(int(x), max(left + margin, right - width - margin)))
    safe_y = max(top + margin, min(int(y), max(top + margin, bottom - height - margin)))
    return safe_x, safe_y


def market_key_for_symbol(symbol: str) -> str:
    upper = symbol.upper()
    if upper.endswith((".SS", ".SZ", ".BJ")):
        return "CN"
    if upper.endswith(".HK"):
        return "HK"
    return "US"


def _fallback_market_timezone(market: str, utc_now: datetime) -> timezone:
    if market in ("CN", "HK"):
        return timezone(timedelta(hours=8))
    year = utc_now.year
    march_first = datetime(year, 3, 1, tzinfo=timezone.utc)
    november_first = datetime(year, 11, 1, tzinfo=timezone.utc)
    second_sunday_march = 8 + (6 - march_first.weekday()) % 7
    first_sunday_november = 1 + (6 - november_first.weekday()) % 7
    dst_start = datetime(year, 3, second_sunday_march, 7, tzinfo=timezone.utc)
    dst_end = datetime(year, 11, first_sunday_november, 6, tzinfo=timezone.utc)
    return timezone(timedelta(hours=-4 if dst_start <= utc_now < dst_end else -5))


def market_local_time(market: str, now: datetime | None = None) -> datetime:
    utc_now = now or datetime.now(timezone.utc)
    if utc_now.tzinfo is None:
        utc_now = utc_now.replace(tzinfo=timezone.utc)
    else:
        utc_now = utc_now.astimezone(timezone.utc)
    try:
        target_timezone = ZoneInfo(MARKET_CONFIG[market]["timezone"])
    except ZoneInfoNotFoundError:
        target_timezone = _fallback_market_timezone(market, utc_now)
    return utc_now.astimezone(target_timezone)


def market_status(symbol: str, now: datetime | None = None) -> tuple[bool, str]:
    market = market_key_for_symbol(symbol)
    config = MARKET_CONFIG[market]
    label = config["label"]
    local_now = market_local_time(market, now)
    day = local_now.date().isoformat()
    dynamic_holidays = DYNAMIC_MARKET_HOLIDAYS.get(local_now.year, {}).get(market, set())
    built_in_holidays = MARKET_HOLIDAYS_2026.get(market, set()) if local_now.year == 2026 else set()
    if local_now.weekday() >= 5 or day in dynamic_holidays or day in built_in_holidays:
        return False, f"{label}休市"

    minute = local_now.hour * 60 + local_now.minute + local_now.second / 60
    sessions = list(config["sessions"])
    early_close = MARKET_EARLY_CLOSE_2026.get(market, {}).get(day)
    if early_close:
        if len(sessions) > 1 and early_close <= sessions[-1][0]:
            sessions = sessions[:-1]
            sessions[-1] = (sessions[-1][0], min(sessions[-1][1], early_close))
        else:
            sessions[-1] = (sessions[-1][0], early_close)
    if any(start <= minute < end for start, end in sessions):
        return True, f"{label}交易中"
    if len(sessions) > 1 and sessions[0][1] <= minute < sessions[1][0]:
        return False, f"{label}午休"
    if minute < sessions[0][0]:
        return False, f"{label}未开盘"
    return False, f"{label}已收盘"


def market_calendar_cache_file() -> Path:
    return data_file().parent / "market_calendar.json"


def load_market_calendar_cache() -> None:
    global DYNAMIC_MARKET_HOLIDAYS
    try:
        raw = json.loads(market_calendar_cache_file().read_text(encoding="utf-8"))
        parsed: dict[int, dict[str, set[str]]] = {}
        for year, markets in raw.get("years", {}).items():
            parsed[int(year)] = {market: set(days) for market, days in markets.items()}
        DYNAMIC_MARKET_HOLIDAYS = parsed
    except (OSError, ValueError, TypeError):
        DYNAMIC_MARKET_HOLIDAYS = {}


def _fetch_json(url: str, timeout: int = 8) -> object:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 StockDeskWidget/2.0", "Accept": "application/json", "Referer": "https://timor.tech/"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _easter_sunday(year: int) -> datetime:
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = (h + l - 7 * m + 114) % 31 + 1
    return datetime(year, month, day, tzinfo=timezone.utc)


def _observed_us_holiday(value: datetime) -> str:
    if value.weekday() == 5:
        value -= timedelta(days=1)
    elif value.weekday() == 6:
        value += timedelta(days=1)
    return value.date().isoformat()


def _nth_weekday(year: int, month: int, weekday: int, nth: int) -> datetime:
    first = datetime(year, month, 1, tzinfo=timezone.utc)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (nth - 1))


def _last_weekday(year: int, month: int, weekday: int) -> datetime:
    last_day = calendar.monthrange(year, month)[1]
    value = datetime(year, month, last_day, tzinfo=timezone.utc)
    return value - timedelta(days=(value.weekday() - weekday) % 7)


def us_exchange_holidays(year: int) -> set[str]:
    return {
        _observed_us_holiday(datetime(year, 1, 1, tzinfo=timezone.utc)),
        _nth_weekday(year, 1, 0, 3).date().isoformat(),
        _nth_weekday(year, 2, 0, 3).date().isoformat(),
        (_easter_sunday(year) - timedelta(days=2)).date().isoformat(),
        _last_weekday(year, 5, 0).date().isoformat(),
        _observed_us_holiday(datetime(year, 6, 19, tzinfo=timezone.utc)),
        _observed_us_holiday(datetime(year, 7, 4, tzinfo=timezone.utc)),
        _nth_weekday(year, 9, 0, 1).date().isoformat(),
        _nth_weekday(year, 11, 3, 4).date().isoformat(),
        _observed_us_holiday(datetime(year, 12, 25, tzinfo=timezone.utc)),
    }


def fetch_market_calendar_year(year: int) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {"CN": set(), "HK": set(), "US": set()}
    # Mainland statutory rest days closely match exchange closures; weekend
    # make-up workdays remain closed because exchanges never trade weekends.
    cn = _fetch_json(f"http://timor.tech/api/holiday/year/{year}/")
    if isinstance(cn, dict):
        for item in (cn.get("holiday") or {}).values():
            if isinstance(item, dict) and item.get("holiday") is True and item.get("date"):
                result["CN"].add(str(item["date"]))

    for country, market in (("HK", "HK"), ("US", "US")):
        entries = _fetch_json(f"https://date.nager.at/api/v3/PublicHolidays/{year}/{country}")
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict) or not entry.get("date"):
                continue
            name = str(entry.get("name", "")).lower()
            if market == "US" and not any(
                token in name
                for token in ("new year", "martin luther", "washington", "memorial", "juneteenth", "independence", "labor", "thanksgiving", "christmas")
            ):
                continue
            result[market].add(str(entry["date"]))
    # Nager's US feed intentionally varies by subdivision. Fill the stable
    # exchange-wide NYSE closures algorithmically so no federal date is missed.
    result["US"].update(us_exchange_holidays(year))
    return result


def update_market_calendars(callback=None) -> None:
    """Refresh current/next-year calendars in the background and cache them."""
    def worker() -> None:
        global DYNAMIC_MARKET_HOLIDAYS
        now = datetime.now()
        cache_path = market_calendar_cache_file()
        try:
            if cache_path.exists() and time.time() - cache_path.stat().st_mtime < 7 * 24 * 60 * 60:
                if callback:
                    callback(True)
                return
            updated = {year: fetch_market_calendar_year(year) for year in (now.year, now.year + 1)}
            DYNAMIC_MARKET_HOLIDAYS = {**DYNAMIC_MARKET_HOLIDAYS, **updated}
            payload = {
                "updated_at": time.time(),
                "years": {str(year): {market: sorted(days) for market, days in markets.items()} for year, markets in DYNAMIC_MARKET_HOLIDAYS.items()},
            }
            temp = cache_path.with_suffix(".tmp")
            temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            temp.replace(cache_path)
            if callback:
                callback(True)
        except Exception:
            if callback:
                callback(False)

    threading.Thread(target=worker, daemon=True).start()


def enable_liquid_glass(window: tk.Misc) -> None:
    """Explicitly disable Acrylic; keep only Tk's stable color transparency."""
    if os.name != "nt":
        return
    try:
        window.update_idletasks()
        user32 = ctypes.windll.user32
        hwnd = window.winfo_id()
        parent = user32.GetParent(hwnd)
        while parent:
            hwnd = parent
            parent = user32.GetParent(hwnd)

        # Snapshot transitions handle resize atomically. WS_EX_COMPOSITED makes
        # Tk's many child widgets repaint serially and can add hundreds of ms.
        ex_style = user32.GetWindowLongW(ctypes.c_void_p(hwnd), -20)
        ws_ex_composited = 0x02000000
        if ex_style & ws_ex_composited:
            user32.SetWindowLongW(ctypes.c_void_p(hwnd), -20, ex_style & ~ws_ex_composited)
            user32.SetWindowPos(ctypes.c_void_p(hwnd), 0, 0, 0, 0, 0, 0x0037)

        rounded = ctypes.c_int(2)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 33, ctypes.byref(rounded), ctypes.sizeof(rounded))
        no_backdrop = ctypes.c_int(1)  # DWMSBT_NONE
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd), 38, ctypes.byref(no_backdrop), ctypes.sizeof(no_backdrop)
        )

        # Clear any AccentPolicy left by an older process/version. The window
        # remains translucent through Tk's -alpha property, but no background
        # blur surface is allocated when its height changes.
        class AccentPolicy(ctypes.Structure):
            _fields_ = [
                ("AccentState", ctypes.c_int),
                ("AccentFlags", ctypes.c_int),
                ("GradientColor", ctypes.c_uint),
                ("AnimationId", ctypes.c_int),
            ]

        class WindowCompositionAttributeData(ctypes.Structure):
            _fields_ = [
                ("Attribute", ctypes.c_int),
                ("Data", ctypes.c_void_p),
                ("SizeOfData", ctypes.c_size_t),
            ]

        accent = AccentPolicy(0, 0, 0, 0)  # ACCENT_DISABLED
        data = WindowCompositionAttributeData(19, ctypes.addressof(accent), ctypes.sizeof(accent))
        user32.SetWindowCompositionAttribute(ctypes.c_void_p(hwnd), ctypes.byref(data))
    except (AttributeError, OSError, ctypes.ArgumentError):
        # Tk color transparency remains available even if DWM is unavailable.
        pass


def force_full_redraw(window: tk.Misc) -> None:
    """Commit a resized transparent Tk window as one fully painted frame."""
    if os.name != "nt":
        window.update_idletasks()
        return
    try:
        window.update_idletasks()
        user32 = ctypes.windll.user32
        hwnd = window.winfo_id()
        parent = user32.GetParent(hwnd)
        while parent:
            hwnd = parent
            parent = user32.GetParent(hwnd)
        # INVALIDATE | ALLCHILDREN | UPDATENOW | FRAME. Deliberately omit
        # ERASE: erasing a layered window is the operation that exposes black.
        user32.RedrawWindow(ctypes.c_void_p(hwnd), None, None, 0x0581)
        ctypes.windll.dwmapi.DwmFlush()
    except (AttributeError, OSError, ctypes.ArgumentError, tk.TclError):
        pass


def resize_layered_window(window: tk.Misc, geometry: str, opacity: float) -> None:
    """Hide a layered resize behind a pixel-perfect snapshot of the old frame."""
    overlay = None
    hwnd = None
    user32 = None
    try:
        if ImageGrab is not None and ImageTk is not None:
            x, y = window.winfo_x(), window.winfo_y()
            width, height = max(1, window.winfo_width()), max(1, window.winfo_height())
            snapshot = ImageGrab.grab((x, y, x + width, y + height), all_screens=True)
            overlay = tk.Toplevel()
            overlay.overrideredirect(True)
            overlay.configure(bg=BG)
            overlay.geometry(f"{width}x{height}+{x}+{y}")
            overlay.attributes("-topmost", True)
            photo = ImageTk.PhotoImage(snapshot, master=overlay)
            overlay._transition_photo = photo
            tk.Label(overlay, image=photo, bd=0, highlightthickness=0).pack(fill="both", expand=True)
            overlay.update_idletasks()

        if os.name == "nt":
            user32 = ctypes.windll.user32
            hwnd = window.winfo_id()
            parent = user32.GetParent(hwnd)
            while parent:
                hwnd = parent
                parent = user32.GetParent(hwnd)
            cloaked = ctypes.c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd), 13, ctypes.byref(cloaked), ctypes.sizeof(cloaked)
            )
        window.geometry(geometry)
        window.update_idletasks()
        # Process only paint/configure/idles, never timer callbacks. A normal
        # update() can be held open forever by quote/hotkey polling; this bounded
        # pump makes the hidden list canvas and all row widgets finish painting.
        paint_flags = _tkinter.DONT_WAIT | _tkinter.WINDOW_EVENTS | _tkinter.IDLE_EVENTS
        for _ in range(40):
            if not window.tk.dooneevent(paint_flags):
                break
        if hwnd and user32:
            # Safe to erase while cloaked: no intermediate pixels are visible.
            user32.RedrawWindow(ctypes.c_void_p(hwnd), None, None, 0x0585)
            for _ in range(20):
                if not window.tk.dooneevent(paint_flags):
                    break
            cloaked = ctypes.c_int(0)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd), 13, ctypes.byref(cloaked), ctypes.sizeof(cloaked)
            )
            ctypes.windll.dwmapi.DwmFlush()
    except (AttributeError, OSError, ctypes.ArgumentError, tk.TclError):
        window.geometry(geometry)
        window.update_idletasks()
    finally:
        if hwnd and user32:
            try:
                cloaked = ctypes.c_int(0)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    ctypes.c_void_p(hwnd), 13, ctypes.byref(cloaked), ctypes.sizeof(cloaked)
                )
            except (AttributeError, OSError, ctypes.ArgumentError):
                pass
        if overlay and overlay.winfo_exists():
            overlay.destroy()


def apply_rounded_region(window: tk.Misc, radius: int = 14) -> None:
    """Use anti-aliased DWM corners; keep a region fallback for old Windows."""
    if os.name != "nt" or os.environ.get("STOCK_WIDGET_DEBUG_WINDOW") == "1":
        return
    try:
        window.update_idletasks()
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        hwnd = window.winfo_id()
        parent = user32.GetParent(hwnd)
        while parent:
            hwnd = parent
            parent = user32.GetParent(hwnd)
        try:
            windows_build = sys.getwindowsversion().build
        except AttributeError:
            windows_build = 0
        if windows_build >= 22000:
            # GDI HRGNs are binary masks and therefore visibly stair-step on
            # translucent surfaces. Windows 11's compositor rounds the native
            # window after blending, producing a genuinely anti-aliased edge.
            user32.SetWindowRgn(ctypes.c_void_p(hwnd), ctypes.c_void_p(0), True)
            corner_preference = ctypes.c_int(2)  # DWMWCP_ROUND
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd), 33, ctypes.byref(corner_preference), ctypes.sizeof(corner_preference)
            )
            border_color = ctypes.c_uint(0xFFFFFFFE)  # DWMWA_COLOR_NONE
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd), 34, ctypes.byref(border_color), ctypes.sizeof(border_color)
            )
            return
        diameter = max(2, radius * 2)
        region = gdi32.CreateRoundRectRgn(0, 0, window.winfo_width() + 1, window.winfo_height() + 1, diameter, diameter)
        if region:
            user32.SetWindowRgn(hwnd, region, True)
    except (AttributeError, OSError, ctypes.ArgumentError, tk.TclError):
        pass


def clear_window_region(window: tk.Misc) -> None:
    """Remove a stale taskbar-sized clip before restoring the desktop window."""
    if os.name != "nt" or os.environ.get("STOCK_WIDGET_DEBUG_WINDOW") == "1":
        return
    try:
        window.update_idletasks()
        user32 = ctypes.windll.user32
        hwnd = window.winfo_id()
        parent = user32.GetParent(hwnd)
        while parent:
            hwnd = parent
            parent = user32.GetParent(hwnd)
        user32.SetWindowRgn(ctypes.c_void_p(hwnd), ctypes.c_void_p(0), True)
    except (AttributeError, OSError, ctypes.ArgumentError, tk.TclError):
        pass


def blend_rgb(base: tuple[int, int, int], target: tuple[int, int, int], amount: float) -> str:
    values = [round(base[i] * (1 - amount) + target[i] * amount) for i in range(3)]
    return "#" + "".join(f"{value:02X}" for value in values)


def hex_to_rgb(value: str, fallback: tuple[int, int, int] = (218, 232, 240)) -> tuple[int, int, int]:
    try:
        cleaned = value.strip().lstrip("#")
        if len(cleaned) != 6:
            raise ValueError
        return tuple(int(cleaned[index:index + 2], 16) for index in (0, 2, 4))
    except (AttributeError, TypeError, ValueError):
        return fallback


def apply_caption_colors(window: tk.Misc, background: str, foreground: str) -> None:
    """Match a native Windows 11 title bar to the widget's sampled palette."""
    if os.name != "nt":
        return
    try:
        window.update_idletasks()
        if sys.getwindowsversion().build < 22000:
            return
        user32 = ctypes.windll.user32
        hwnd = window.winfo_id()
        parent = user32.GetParent(hwnd)
        while parent:
            hwnd = parent
            parent = user32.GetParent(hwnd)

        def colorref(value: str) -> ctypes.c_uint:
            red, green, blue = hex_to_rgb(value)
            return ctypes.c_uint(red | (green << 8) | (blue << 16))

        caption = colorref(background)
        text_color = colorref(foreground)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 35, ctypes.byref(caption), ctypes.sizeof(caption))
        ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 36, ctypes.byref(text_color), ctypes.sizeof(text_color))
    except (AttributeError, OSError, ctypes.ArgumentError, tk.TclError):
        pass


def sample_underlay_color(window: tk.Misc) -> tuple[int, int, int] | None:
    """Estimate the background from pixels around the window without hiding it."""
    if os.name != "nt":
        return None
    screen_dc = None
    try:
        user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
        screen_dc = user32.GetDC(0)
        x, y = window.winfo_x(), window.winfo_y()
        width, height = max(1, window.winfo_width()), max(1, window.winfo_height())
        virtual_left = user32.GetSystemMetrics(76)
        virtual_top = user32.GetSystemMetrics(77)
        virtual_right = virtual_left + user32.GetSystemMetrics(78)
        virtual_bottom = virtual_top + user32.GetSystemMetrics(79)
        margin = 18  # Stay outside the DWM shadow/acrylic edge.
        points: list[tuple[int, int]] = []
        # Two representative samples per edge keep the post-drag update below
        # a perceptible UI pause while still handling split-color backgrounds.
        for ratio in (0.3, 0.7):
            sample_y = y + int(height * ratio)
            sample_x = x + int(width * ratio)
            points.extend(
                (
                    (x - margin, sample_y),
                    (x + width + margin, sample_y),
                    (sample_x, y - margin),
                    (sample_x, y + height + margin),
                )
            )
        channels = [[], [], []]
        for sample_x, sample_y in points:
            if not (virtual_left <= sample_x < virtual_right and virtual_top <= sample_y < virtual_bottom):
                continue
            color = gdi32.GetPixel(screen_dc, sample_x, sample_y)
            if color == 0xFFFFFFFF:
                continue
            channels[0].append(color & 0xFF)
            channels[1].append((color >> 8) & 0xFF)
            channels[2].append((color >> 16) & 0xFF)
        if not channels[0]:
            return None
        return tuple(round(statistics.median(channel)) for channel in channels)
    except (AttributeError, OSError, ctypes.ArgumentError, tk.TclError):
        return None
    finally:
        if screen_dc:
            ctypes.windll.user32.ReleaseDC(0, screen_dc)


def set_taskbar_presence(window: tk.Misc, visible: bool) -> None:
    """Make the borderless widget retrievable from taskbar/Alt+Tab in normal mode."""
    if os.name != "nt":
        return
    try:
        window.update_idletasks()
        user32 = ctypes.windll.user32
        hwnd = user32.GetParent(window.winfo_id()) or window.winfo_id()
        gwl_exstyle = -20
        ws_ex_toolwindow = 0x00000080
        ws_ex_appwindow = 0x00040000

        def apply_style() -> None:
            style = user32.GetWindowLongW(hwnd, gwl_exstyle)
            if visible:
                style = (style & ~ws_ex_toolwindow) | ws_ex_appwindow
            else:
                style = (style & ~ws_ex_appwindow) | ws_ex_toolwindow
            user32.SetWindowLongW(hwnd, gwl_exstyle, style)
            # Tell the Windows shell to rebuild the non-client/taskbar state.
            user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0037)

        apply_style()
        # Windows refreshes taskbar membership when the native window is re-shown.
        user32.ShowWindow(hwnd, 0)

        def restore() -> None:
            user32.ShowWindow(hwnd, 5)
            # Tk reapplies TOOLWINDOW while mapping an overrideredirect window.
            apply_style()
            taskbar_mode = bool(window.store.settings.get("taskbar_mode"))
            window.attributes("-topmost", taskbar_mode or bool(window.store.settings["topmost"]))

        window.after(30, restore)
    except (AttributeError, OSError, ctypes.ArgumentError, tk.TclError):
        pass


@dataclass(frozen=True)
class TaskbarInfo:
    hwnd: int
    rect: tuple[int, int, int, int]
    monitor_rect: tuple[int, int, int, int]
    device: str
    edge: str
    dpi: int
    auto_hidden: bool = False


def enumerate_taskbars() -> list[TaskbarInfo]:
    """Find primary and secondary taskbars, including vertical/auto-hide layouts."""
    if os.name != "nt":
        return []
    results: list[TaskbarInfo] = []
    try:
        class Rect(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        class MonitorInfo(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", Rect), ("rcWork", Rect), ("dwFlags", ctypes.c_ulong), ("szDevice", ctypes.c_wchar * 32)]

        class AppBarData(ctypes.Structure):
            _fields_ = [
                ("cbSize", ctypes.c_ulong), ("hWnd", ctypes.c_void_p),
                ("uCallbackMessage", ctypes.c_uint), ("uEdge", ctypes.c_uint),
                ("rc", Rect), ("lParam", ctypes.c_ssize_t),
            ]

        user32 = ctypes.windll.user32
        appbar = AppBarData()
        appbar.cbSize = ctypes.sizeof(AppBarData)
        global_auto_hide = bool(ctypes.windll.shell32.SHAppBarMessage(4, ctypes.byref(appbar)) & 1)  # ABM_GETSTATE / ABS_AUTOHIDE
        user32.MonitorFromWindow.restype = ctypes.c_void_p
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def callback(hwnd, _lparam):
            class_name = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(ctypes.c_void_p(hwnd), class_name, 128)
            if class_name.value not in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd") or not user32.IsWindowVisible(ctypes.c_void_p(hwnd)):
                return True
            rect = Rect()
            if not user32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(rect)):
                return True
            monitor = user32.MonitorFromWindow(ctypes.c_void_p(hwnd), 2)
            info = MonitorInfo()
            info.cbSize = ctypes.sizeof(MonitorInfo)
            if not monitor or not user32.GetMonitorInfoW(ctypes.c_void_p(monitor), ctypes.byref(info)):
                return True
            raw = (rect.left, rect.top, rect.right, rect.bottom)
            mon = (info.rcMonitor.left, info.rcMonitor.top, info.rcMonitor.right, info.rcMonitor.bottom)
            width, height = raw[2] - raw[0], raw[3] - raw[1]
            if width >= height:
                edge = "top" if abs(raw[1] - mon[1]) <= abs(mon[3] - raw[3]) else "bottom"
                visible_thickness = max(0, min(raw[3], mon[3]) - max(raw[1], mon[1]))
            else:
                edge = "left" if abs(raw[0] - mon[0]) <= abs(mon[2] - raw[2]) else "right"
                visible_thickness = max(0, min(raw[2], mon[2]) - max(raw[0], mon[0]))
            dpi = get_dpi_for_point((mon[0] + mon[2]) // 2, (mon[1] + mon[3]) // 2)
            auto_hidden = global_auto_hide or visible_thickness < max(8, round(8 * dpi / 96))
            if auto_hidden:
                desired = max(40, round(48 * dpi / 96))
                if edge == "bottom":
                    raw = (mon[0], mon[3] - desired, mon[2], mon[3])
                elif edge == "top":
                    raw = (mon[0], mon[1], mon[2], mon[1] + desired)
                elif edge == "left":
                    raw = (mon[0], mon[1], mon[0] + desired, mon[3])
                else:
                    raw = (mon[2] - desired, mon[1], mon[2], mon[3])
            results.append(TaskbarInfo(int(hwnd), raw, mon, info.szDevice, edge, dpi, auto_hidden))
            return True

        user32.EnumWindows(callback_type(callback), 0)
    except (AttributeError, OSError, ctypes.ArgumentError):
        return []
    return results


def get_taskbar_info(window: tk.Misc | None = None, preferred_device: str = "") -> TaskbarInfo | None:
    taskbars = enumerate_taskbars()
    if not taskbars:
        return None
    if preferred_device:
        preferred = next((item for item in taskbars if item.device == preferred_device), None)
        if preferred:
            return preferred
    if window:
        x = window.winfo_x() + max(1, window.winfo_width()) // 2
        y = window.winfo_y() + max(1, window.winfo_height()) // 2
    else:
        try:
            class Point(ctypes.Structure):
                _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
            point = Point()
            ctypes.windll.user32.GetCursorPos(ctypes.byref(point))
            x, y = point.x, point.y
        except (AttributeError, OSError, ctypes.ArgumentError):
            x = y = 0
    return min(
        taskbars,
        key=lambda item: (x - (item.monitor_rect[0] + item.monitor_rect[2]) // 2) ** 2
        + (y - (item.monitor_rect[1] + item.monitor_rect[3]) // 2) ** 2,
    )


def get_taskbar_rect(window: tk.Misc | None = None, preferred_device: str = "") -> tuple[int, int, int, int] | None:
    info = get_taskbar_info(window, preferred_device)
    return info.rect if info else None


def keep_window_above_taskbar(window: tk.Misc) -> None:
    """Reassert the overlay above Explorer's own topmost taskbar window."""
    if os.name != "nt":
        return
    try:
        window.update_idletasks()
        user32 = ctypes.windll.user32
        hwnd = window.winfo_id()
        parent = user32.GetParent(hwnd)
        while parent:
            hwnd = parent
            parent = user32.GetParent(hwnd)
        hwnd_topmost = ctypes.c_void_p(-1)
        flags = 0x0001 | 0x0002 | 0x0010 | 0x0040  # NOSIZE | NOMOVE | NOACTIVATE | SHOWWINDOW
        user32.SetWindowPos(ctypes.c_void_p(hwnd), hwnd_topmost, 0, 0, 0, 0, flags)
    except (AttributeError, OSError, ctypes.ArgumentError, tk.TclError):
        pass


def window_visible_at_center(window: tk.Misc) -> bool:
    """Check whether this process owns the visible window at the widget center."""
    if os.name != "nt":
        return True
    try:
        class Point(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

        user32 = ctypes.windll.user32
        user32.WindowFromPoint.restype = ctypes.c_void_p
        point = Point(
            window.winfo_x() + max(1, window.winfo_width()) // 2,
            window.winfo_y() + max(1, window.winfo_height()) // 2,
        )
        visible_hwnd = user32.WindowFromPoint(point)
        if not visible_hwnd:
            return False
        process_id = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(ctypes.c_void_p(visible_hwnd), ctypes.byref(process_id))
        return process_id.value == os.getpid()
    except (AttributeError, OSError, ctypes.ArgumentError, tk.TclError):
        return True


def data_file() -> Path:
    base = Path(os.environ.get("APPDATA", Path.home())) / "StockDeskWidget"
    base.mkdir(parents=True, exist_ok=True)
    return base / "data.json"


def intraday_cache_file(day: str | None = None) -> Path:
    date_value = day or datetime.now().date().isoformat()
    return data_file().parent / f"intraday-{date_value}.json"


def trading_session_progress(symbol: str, timestamp: float) -> float:
    market = market_key_for_symbol(symbol)
    try:
        zone = ZoneInfo(MARKET_CONFIG[market]["timezone"])
    except ZoneInfoNotFoundError:
        zone = timezone.utc
    local_time = datetime.fromtimestamp(timestamp, zone)
    seconds = local_time.hour * 3600 + local_time.minute * 60 + local_time.second
    sessions = [(start * 60, end * 60) for start, end in MARKET_CONFIG[market]["sessions"]]
    total = sum(end - start for start, end in sessions)
    elapsed = 0
    for start, end in sessions:
        if seconds < start:
            break
        elapsed += min(seconds, end) - start
        if seconds < end:
            break
    return max(0.0, min(1.0, elapsed / total if total else 0.0))


def intraday_axis_labels(symbol: str) -> list[tuple[float, str]]:
    market = market_key_for_symbol(symbol)
    if market == "CN":
        return [(0.0, "9:30"), (0.25, "10:30"), (0.5, "11:30/13:00"), (0.75, "14:00"), (1.0, "15:00")]
    if market == "HK":
        return [(0.0, "9:30"), (0.27, "11:00"), (0.45, "12:00/13:00"), (0.73, "14:30"), (1.0, "16:00")]
    return [(0.0, "9:30"), (0.23, "11:00"), (0.54, "13:00"), (0.77, "14:30"), (1.0, "16:00")]


def aggregate_realtime_points(points: list[tuple[float, float]], pixel_step: float = 2.0) -> list[tuple[float, float]]:
    """Create a calm display path while retaining the raw points for hover data."""
    if len(points) <= 2 or pixel_step <= 0:
        return list(points)
    buckets: list[list[tuple[float, float]]] = []
    current_key: int | None = None
    for point in points:
        key = int(point[0] // pixel_step)
        if key != current_key:
            buckets.append([])
            current_key = key
        buckets[-1].append(point)
    aggregated = [
        (sum(point[0] for point in bucket) / len(bucket), sum(point[1] for point in bucket) / len(bucket))
        for bucket in buckets
    ]
    if len(aggregated) >= 3:
        smoothed = [aggregated[0]]
        for index in range(1, len(aggregated) - 1):
            x = aggregated[index][0]
            y = (aggregated[index - 1][1] + aggregated[index][1] * 2 + aggregated[index + 1][1]) / 4
            smoothed.append((x, y))
        smoothed.append(aggregated[-1])
        aggregated = smoothed
    # The current-price dot must land on the true latest value.
    aggregated[0] = points[0]
    aggregated[-1] = points[-1]
    return aggregated


def normalize_symbol(raw: str) -> str:
    value = raw.strip().upper().replace(" ", "")
    if not value:
        return value
    for suffix in (".XSHG", ".SH"):
        if value.endswith(suffix):
            return value[:-len(suffix)] + ".SS"
    for suffix in (".XSHE", ".SHE"):
        if value.endswith(suffix):
            return value[:-len(suffix)] + ".SZ"
    if "." in value or "=" in value or "^" in value:
        return value
    if value.isdigit() and len(value) == 6:
        if value.startswith(("6", "5", "9")):
            return f"{value}.SS"
        if value.startswith(("0", "1", "2", "3")):
            return f"{value}.SZ"
        if value.startswith(("4", "8")):
            return f"{value}.BJ"
    return value


def money_symbol(currency: str) -> str:
    return {"CNY": "¥", "USD": "$", "HKD": "HK$", "JPY": "JP¥"}.get(currency, currency + " ")


def format_price(value: float, precision: int = 2) -> str:
    return f"{value:,.{max(0, min(4, precision))}f}"


def compact_number(value: float) -> str:
    absolute = abs(value)
    if absolute >= 100_000_000:
        return f"{value / 100_000_000:.2f}亿"
    if absolute >= 10_000:
        return f"{value / 10_000:.2f}万"
    return f"{value:,.2f}"


def autostart_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    pythonw = Path(sys.executable).with_name("pythonw.exe") if os.name == "nt" else Path(sys.executable)
    return f'"{pythonw}" "{Path(__file__).resolve()}"'


def set_autostart(enabled: bool) -> bool:
    if os.name != "nt":
        return False
    try:
        import winreg
        path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, "StockDeskWidget", 0, winreg.REG_SZ, autostart_command())
            else:
                try:
                    winreg.DeleteValue(key, "StockDeskWidget")
                except FileNotFoundError:
                    pass
        return True
    except (OSError, ImportError):
        return False


def autostart_enabled() -> bool:
    if os.name != "nt":
        return False
    try:
        import winreg
        path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_READ) as key:
            value, _ = winreg.QueryValueEx(key, "StockDeskWidget")
            return bool(value)
    except (OSError, ImportError):
        return False


@dataclass
class Position:
    id: str
    symbol: str
    name: str
    shares: float
    cost: float
    price: float = 0.0
    previous_close: float = 0.0
    currency: str = "CNY"
    precision: int = 2
    custom_name: bool = False
    updated_at: float = 0.0
    error: str = ""
    source: str = ""
    failure_count: int = 0
    retry_after: float = 0.0

    @property
    def market_value(self) -> float:
        return self.shares * self.price

    @property
    def cost_value(self) -> float:
        return self.shares * self.cost

    @property
    def profit(self) -> float:
        return self.market_value - self.cost_value

    @property
    def profit_percent(self) -> float:
        return self.profit / self.cost_value * 100 if self.cost_value else 0.0

    @property
    def day_percent(self) -> float:
        return (self.price / self.previous_close - 1) * 100 if self.previous_close else 0.0


class Store:
    def __init__(self) -> None:
        self.path = data_file()
        self.backup_dir = self.path.parent / "backups"
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        backups = sorted(self.backup_dir.glob("data-*.json"), key=lambda item: item.stat().st_mtime, reverse=True)
        self._last_backup_time = backups[0].stat().st_mtime if backups else 0.0
        self.positions: list[Position] = []
        self.daily_returns: dict[str, dict[str, float]] = {}
        self.settings = {
            "x": 80,
            "y": 80,
            "topmost": True,
            "locked": False,
            "compact": False,
            "taskbar_mode": False,
            "taskbar_offset": None,
            "taskbar_width": TASKBAR_WIDGET_WIDTH,
            "taskbar_device": "",
            "desktop_x": 80,
            "desktop_y": 80,
            "display": "amount",
            "daily_display": "amount",
            "focus_id": "total",
            "interval": 3,
            "privacy_mode": False,
            "privacy_hover": True,
            "paused": False,
            "autostart": False,
            "minimize_to_tray": True,
            "auto_theme": True,
            "theme_color": "#DAE8F0",
            "theme_opacity": 74,
        }
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            return
        try:
            self._load_path(self.path)
        except (OSError, ValueError, TypeError):
            backups = sorted(self.backup_dir.glob("data-*.json"), key=lambda item: item.stat().st_mtime, reverse=True)
            for backup in backups:
                try:
                    self._load_path(backup)
                    return
                except (OSError, ValueError, TypeError):
                    continue
            self.positions = []

    def _load_path(self, path: Path) -> None:
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw_settings = raw.get("settings", {})
        if isinstance(raw_settings, dict):
            self.settings.update({key: value for key, value in raw_settings.items() if key in self.settings})
        self._sanitize_settings()
        self.positions = self._sanitize_positions(raw.get("positions", []))
        daily_returns = raw.get("daily_returns", {})
        self.daily_returns = {}
        if isinstance(daily_returns, dict):
            for day, entry in daily_returns.items():
                if not isinstance(day, str) or not isinstance(entry, dict):
                    continue
                try:
                    profit = float(entry.get("profit", 0.0))
                    base = float(entry.get("base", 0.0))
                    updated_at = float(entry.get("updated_at", 0.0))
                except (TypeError, ValueError):
                    continue
                if all(math.isfinite(value) for value in (profit, base, updated_at)) and base >= 0:
                    self.daily_returns[day] = {"profit": profit, "base": base, "updated_at": max(0.0, updated_at)}

    def _sanitize_settings(self) -> None:
        bool_defaults = {
            "topmost": True, "locked": False, "compact": False, "taskbar_mode": False,
            "privacy_mode": False, "privacy_hover": True, "paused": False,
            "autostart": False, "minimize_to_tray": True, "auto_theme": True,
        }
        for key, default in bool_defaults.items():
            if not isinstance(self.settings.get(key), bool):
                self.settings[key] = bool(self.settings.get(key)) if isinstance(self.settings.get(key), (int, float)) else default
        for key in ("x", "y", "desktop_x", "desktop_y"):
            value = self.settings.get(key, 80)
            self.settings[key] = int(value) if isinstance(value, (int, float)) and math.isfinite(value) else 80
        offset = self.settings.get("taskbar_offset")
        self.settings["taskbar_offset"] = int(offset) if isinstance(offset, (int, float)) and math.isfinite(offset) else None
        width = self.settings.get("taskbar_width", TASKBAR_WIDGET_WIDTH)
        self.settings["taskbar_width"] = max(TASKBAR_WIDGET_WIDTH, min(4000, int(width))) if isinstance(width, (int, float)) and math.isfinite(width) else TASKBAR_WIDGET_WIDTH
        opacity = self.settings.get("theme_opacity", round(WINDOW_OPACITY * 100))
        self.settings["theme_opacity"] = max(40, min(95, int(opacity))) if isinstance(opacity, (int, float)) and math.isfinite(opacity) else round(WINDOW_OPACITY * 100)
        self.settings["display"] = self.settings.get("display") if self.settings.get("display") in ("amount", "percent") else "amount"
        self.settings["daily_display"] = self.settings.get("daily_display") if self.settings.get("daily_display") in ("amount", "percent") else "amount"
        self.settings["focus_id"] = str(self.settings.get("focus_id") or "total")
        self.settings["taskbar_device"] = str(self.settings.get("taskbar_device") or "")
        color = str(self.settings.get("theme_color") or "").strip().upper()
        self.settings["theme_color"] = color if len(color) == 7 and color.startswith("#") and all(char in "0123456789ABCDEF" for char in color[1:]) else "#DAE8F0"
        self.settings["interval"] = 3

    @staticmethod
    def _sanitize_positions(raw_positions) -> list[Position]:
        if not isinstance(raw_positions, list):
            return []
        positions: list[Position] = []
        seen_ids: set[str] = set()
        for item in raw_positions:
            if not isinstance(item, dict):
                continue
            try:
                symbol = normalize_symbol(str(item.get("symbol") or ""))
                shares = float(item.get("shares", 0.0))
                cost = float(item.get("cost", 0.0))
                price = float(item.get("price", 0.0))
                previous_close = float(item.get("previous_close", 0.0))
                updated_at = float(item.get("updated_at", 0.0))
                retry_after = float(item.get("retry_after", 0.0))
                failure_count = int(item.get("failure_count", 0))
                precision = int(item.get("precision", 2))
            except (TypeError, ValueError, OverflowError):
                continue
            numeric_values = (shares, cost, price, previous_close, updated_at, retry_after)
            if not symbol or not all(math.isfinite(value) for value in numeric_values) or shares <= 0 or cost < 0 or price < 0 or previous_close < 0:
                continue
            position_id = str(item.get("id") or uuid.uuid4().hex)
            if position_id in seen_ids:
                position_id = uuid.uuid4().hex
            seen_ids.add(position_id)
            name = str(item.get("name") or symbol).strip() or symbol
            positions.append(Position(
                id=position_id,
                symbol=symbol,
                name=name[:80],
                shares=shares,
                cost=cost,
                price=price,
                previous_close=previous_close,
                currency=str(item.get("currency") or "CNY").upper()[:8],
                precision=max(0, min(6, precision)),
                custom_name=bool(item.get("custom_name", False)),
                updated_at=max(0.0, updated_at),
                error=str(item.get("error") or "")[:240],
                source=str(item.get("source") or "")[:40],
                failure_count=max(0, min(20, failure_count)),
                retry_after=max(0.0, retry_after),
            ))
        return positions

    def save(self) -> None:
        now = time.time()
        if self.path.exists() and now - self._last_backup_time >= 6 * 60 * 60:
            try:
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                shutil.copy2(self.path, self.backup_dir / f"data-{stamp}.json")
                self._last_backup_time = now
                backups = sorted(self.backup_dir.glob("data-*.json"), key=lambda item: item.stat().st_mtime, reverse=True)
                for old_backup in backups[5:]:
                    old_backup.unlink(missing_ok=True)
            except OSError:
                pass
        recent_days = sorted(self.daily_returns)[-400:]
        self.daily_returns = {day: self.daily_returns[day] for day in recent_days}
        payload = {
            "settings": self.settings,
            "positions": [asdict(p) for p in self.positions],
            "daily_returns": self.daily_returns,
        }
        temp = self.path.with_suffix(".tmp")
        try:
            temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
            temp.replace(self.path)
        except (OSError, TypeError, ValueError):
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass


class QuoteService:
    CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{}?interval=1m&range=1d"
    CHINA_URL = "https://push2.eastmoney.com/api/qt/stock/get?secid={}&fields=f43,f57,f58,f60,f59"
    TENCENT_URL = "https://qt.gtimg.cn/q={}"
    SINA_URL = "https://hq.sinajs.cn/list={}"
    CANDLE_PERIODS = {
        "realtime": ("1m", "1d", 6000),
        "day": ("1d", "6mo", 90),
        "week": ("1wk", "2y", 80),
    }

    @staticmethod
    def fetch(symbol: str) -> dict:
        if symbol.endswith((".SS", ".SZ", ".BJ")):
            # Domestic providers are tried in order. Any network exception falls
            # through to the next provider instead of killing the refresh thread.
            for provider in (
                QuoteService.fetch_china_tencent,
                QuoteService.fetch_china_sina,
                QuoteService.fetch_china,
            ):
                try:
                    return QuoteService.validate_quote(provider(symbol))
                except Exception:
                    continue
        last_error = None
        for provider in (QuoteService.fetch_yahoo, QuoteService.fetch_global_tencent):
            try:
                return QuoteService.validate_quote(provider(symbol))
            except Exception as exc:
                last_error = exc
        raise last_error or ValueError("行情源暂不可用")

    @staticmethod
    def validate_quote(quote: dict) -> dict:
        price = float(quote.get("price", 0.0))
        previous_close = float(quote.get("previous_close", price))
        if not math.isfinite(price) or not math.isfinite(previous_close) or price <= 0 or previous_close <= 0:
            raise ValueError("行情价格无效")
        quote["price"] = price
        quote["previous_close"] = previous_close
        quote["precision"] = max(0, min(6, int(quote.get("precision", 2))))
        return quote

    @staticmethod
    def china_query_symbol(symbol: str) -> str:
        code, suffix = symbol.rsplit(".", 1)
        return ("sh" if suffix == "SS" else "sz" if suffix == "SZ" else "bj") + code

    @staticmethod
    def precision_from_text(value: str) -> int:
        return len(value.rsplit(".", 1)[1]) if "." in value else 2

    @staticmethod
    def fetch_china_tencent(symbol: str) -> dict:
        query_symbol = QuoteService.china_query_symbol(symbol)
        request = urllib.request.Request(
            QuoteService.TENCENT_URL.format(query_symbol),
            headers={"User-Agent": "Mozilla/5.0 StockDeskWidget/1.0", "Referer": "https://gu.qq.com/"},
        )
        with urllib.request.urlopen(request, timeout=6) as response:
            text = response.read().decode("gb18030", errors="replace")
        payload = text.split('="', 1)[1].rsplit('"', 1)[0].split("~")
        if len(payload) < 6 or not payload[3]:
            raise ValueError("腾讯行情暂无最新价格")
        return {
            "price": float(payload[3]),
            "previous_close": float(payload[4] or payload[3]),
            "currency": "CNY",
            "precision": QuoteService.precision_from_text(payload[3]),
            "name": payload[1],
            "source": "腾讯",
        }

    @staticmethod
    def fetch_china_sina(symbol: str) -> dict:
        query_symbol = QuoteService.china_query_symbol(symbol)
        request = urllib.request.Request(
            QuoteService.SINA_URL.format(query_symbol),
            headers={"User-Agent": "Mozilla/5.0 StockDeskWidget/1.0", "Referer": "https://finance.sina.com.cn/"},
        )
        with urllib.request.urlopen(request, timeout=6) as response:
            text = response.read().decode("gbk", errors="replace")
        payload = text.split('="', 1)[1].rsplit('"', 1)[0].split(",")
        if len(payload) < 4 or not payload[3]:
            raise ValueError("新浪行情暂无最新价格")
        return {
            "price": float(payload[3]),
            "previous_close": float(payload[2] or payload[3]),
            "currency": "CNY",
            "precision": QuoteService.precision_from_text(payload[3]),
            "name": payload[0],
            "source": "新浪",
        }

    @staticmethod
    def fetch_china(symbol: str) -> dict:
        code, suffix = symbol.rsplit(".", 1)
        market = "1" if suffix == "SS" else "0"
        url = QuoteService.CHINA_URL.format(f"{market}.{code}")
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 StockDeskWidget/1.0"})
        with urllib.request.urlopen(request, timeout=8) as response:
            body = json.loads(response.read().decode("utf-8"))
        data = body.get("data") or {}
        precision = int(data.get("f59", 2))
        scale = 10 ** precision
        latest = data.get("f43")
        previous = data.get("f60")
        if not isinstance(latest, (int, float)):
            raise ValueError("国内行情暂无最新价格")
        return {
            "price": float(latest) / scale,
            "previous_close": float(previous) / scale if isinstance(previous, (int, float)) else float(latest) / scale,
            "currency": "CNY",
            "precision": precision,
            "name": data.get("f58") or "",
            "source": "东方财富",
        }

    @staticmethod
    def fetch_yahoo(symbol: str) -> dict:
        url = QuoteService.CHART_URL.format(urllib.parse.quote(symbol, safe="=^.-"))
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 StockDeskWidget/1.0"})
        with urllib.request.urlopen(request, timeout=8) as response:
            body = json.loads(response.read().decode("utf-8"))
        result = body["chart"]["result"][0]
        meta = result.get("meta", {})
        price = meta.get("regularMarketPrice")
        if price is None:
            closes = result.get("indicators", {}).get("quote", [{}])[0].get("close", [])
            price = next((v for v in reversed(closes) if v is not None), None)
        if price is None:
            raise ValueError("行情暂无最新价格")
        return {
            "price": float(price),
            "previous_close": float(meta.get("chartPreviousClose") or meta.get("previousClose") or price),
            "currency": meta.get("currency") or "CNY",
            "precision": int(meta.get("priceHint", 2)),
            "name": meta.get("shortName") or meta.get("longName") or "",
            "source": "Yahoo",
        }

    @staticmethod
    def fetch_candles(symbol: str, period: str) -> list[dict[str, float]]:
        interval, range_value, limit = QuoteService.CANDLE_PERIODS.get(period, QuoteService.CANDLE_PERIODS["realtime"])
        encoded_symbol = urllib.parse.quote(symbol, safe="=^.-")
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded_symbol}?interval={interval}&range={range_value}"
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 StockDeskWidget/2.2"})
        with urllib.request.urlopen(request, timeout=10) as response:
            body = json.loads(response.read().decode("utf-8"))
        result = body["chart"]["result"][0]
        timestamps = result.get("timestamp") or []
        quote = (result.get("indicators", {}).get("quote") or [{}])[0]
        opens = quote.get("open") or []
        highs = quote.get("high") or []
        lows = quote.get("low") or []
        closes = quote.get("close") or []
        candles: list[dict[str, float]] = []
        for index, timestamp in enumerate(timestamps):
            values = [series[index] if index < len(series) else None for series in (opens, highs, lows, closes)]
            if any(value is None for value in values):
                continue
            open_value, high_value, low_value, close_value = map(float, values)
            if not all(math.isfinite(value) and value > 0 for value in (open_value, high_value, low_value, close_value)):
                continue
            candles.append({
                "timestamp": float(timestamp),
                "open": open_value,
                "high": high_value,
                "low": low_value,
                "close": close_value,
            })
        if not candles:
            raise ValueError("暂无可用K线数据")
        return candles[-limit:]

    @staticmethod
    def fetch_global_tencent(symbol: str) -> dict:
        upper = symbol.upper()
        if upper.endswith(".HK"):
            code = upper.split(".", 1)[0].zfill(5)
            query_symbol, currency = f"r_hk{code}", "HKD"
        elif upper.replace(".", "").isalnum() and "=" not in upper and "^" not in upper:
            query_symbol, currency = f"us{upper}", "USD"
        else:
            raise ValueError("腾讯不支持该代码")
        request = urllib.request.Request(
            QuoteService.TENCENT_URL.format(query_symbol),
            headers={"User-Agent": "Mozilla/5.0 StockDeskWidget/2.0", "Referer": "https://gu.qq.com/"},
        )
        with urllib.request.urlopen(request, timeout=6) as response:
            text = response.read().decode("gb18030", errors="replace")
        payload = text.split('="', 1)[1].rsplit('"', 1)[0].split("~")
        if len(payload) < 6 or not payload[3]:
            raise ValueError("腾讯全球行情暂无最新价格")
        return {
            "price": float(payload[3]),
            "previous_close": float(payload[4] or payload[3]),
            "currency": currency,
            "precision": QuoteService.precision_from_text(payload[3]),
            "name": payload[1],
            "source": "腾讯",
        }

    @staticmethod
    def fx_to_cny(currency: str) -> float:
        if currency == "CNY":
            return 1.0
        symbol, invert = {
            "USD": ("CNY=X", False),
            "HKD": ("CNYHKD=X", True),
            "JPY": ("CNYJPY=X", True),
        }.get(currency, ("", False))
        if not symbol:
            return 1.0
        rate = QuoteService.fetch(symbol)["price"]
        return 1.0 / rate if invert else rate


class PositionDialog(tk.Toplevel):
    def __init__(self, parent: "StockWidget", position: Position | None = None) -> None:
        super().__init__(parent)
        self.parent = parent
        self.position = position
        self.result: Position | None = None
        self.title("编辑持仓" if position else "添加持仓")
        self.configure(bg=BG)
        self.attributes("-alpha", 0.96)
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.protocol("WM_DELETE_WINDOW", self.destroy)

        fields = [
            ("股票代码", "symbol", position.symbol if position else "", "例如 600519 / 0700.HK / AAPL"),
            ("股票名称", "name", position.name if position else "", "可留空，刷新后自动补全"),
            ("持仓数量", "shares", str(position.shares) if position else "", "支持小数"),
            ("成本价", "cost", str(position.cost) if position else "", "每股买入成本"),
        ]
        self.entries: dict[str, tk.Entry] = {}
        body = tk.Frame(self, bg=BG, padx=18, pady=16)
        body.pack(fill="both", expand=True)
        tk.Label(body, text="编辑持仓" if position else "添加持仓", bg=BG, fg=TEXT, font=("Microsoft YaHei UI", 13, "bold")).pack(anchor="w", pady=(0, 12))
        for label, key, value, hint in fields:
            tk.Label(body, text=label, bg=BG, fg=MUTED, font=("Microsoft YaHei UI", 9)).pack(anchor="w")
            entry = tk.Entry(body, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat", font=("Microsoft YaHei UI", 10), width=30)
            entry.insert(0, value)
            entry.pack(fill="x", ipady=6, pady=(3, 1))
            tk.Label(body, text=hint, bg=BG, fg=HINT, font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(0, 7))
            self.entries[key] = entry

        actions = tk.Frame(body, bg=BG)
        actions.pack(fill="x", pady=(8, 0))
        tk.Button(actions, text="取消", command=self.destroy, bg=PANEL, fg=TEXT, activebackground=PANEL_HOVER, activeforeground=TEXT, relief="flat", bd=0, padx=16, pady=7).pack(side="right")
        tk.Button(actions, text="保存", command=self.submit, bg=ACCENT, fg="#FFFFFF", activebackground=ACCENT_HOVER, activeforeground="#FFFFFF", relief="flat", bd=0, padx=18, pady=7, font=("Microsoft YaHei UI", 9, "bold")).pack(side="right", padx=(0, 7))
        self.bind("<Return>", lambda _e: self.submit())
        self.bind("<Escape>", lambda _e: self.destroy())
        self.after(10, self._center)
        self.after(40, lambda: enable_liquid_glass(self))

    def _center(self) -> None:
        self.update_idletasks()
        x = self.parent.winfo_x() + (self.parent.winfo_width() - self.winfo_width()) // 2
        y = self.parent.winfo_y() + 70
        self.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.entries["symbol"].focus_set()

    def submit(self) -> None:
        symbol = normalize_symbol(self.entries["symbol"].get())
        name = self.entries["name"].get().strip()
        try:
            shares = float(self.entries["shares"].get())
            cost = float(self.entries["cost"].get())
            if not symbol or not math.isfinite(shares) or not math.isfinite(cost) or shares <= 0 or cost < 0:
                raise ValueError
        except ValueError:
            messagebox.showwarning("请检查输入", "股票代码不能为空，持仓数量需大于 0，成本不能为负。", parent=self)
            return
        old = self.position
        symbol_changed = bool(old and old.symbol != symbol)
        if symbol_changed and old and not old.custom_name and name == old.name:
            name = ""
        custom_name = bool(name) and (old is None or old.custom_name or name != old.name)
        self.result = Position(
            id=old.id if old else uuid.uuid4().hex,
            symbol=symbol,
            name=name or symbol,
            shares=shares,
            cost=cost,
            price=old.price if old and not symbol_changed else 0,
            previous_close=old.previous_close if old and not symbol_changed else 0,
            currency=old.currency if old and not symbol_changed else ("CNY" if market_key_for_symbol(symbol) == "CN" else "HKD" if market_key_for_symbol(symbol) == "HK" else "USD"),
            precision=old.precision if old and not symbol_changed else 2,
            custom_name=custom_name,
            updated_at=old.updated_at if old and not symbol_changed else 0,
            error=old.error if old and not symbol_changed else "",
            source=old.source if old and not symbol_changed else "",
            failure_count=old.failure_count if old and not symbol_changed else 0,
            retry_after=old.retry_after if old and not symbol_changed else 0,
        )
        self.destroy()


class InsightsWindow(tk.Toplevel):
    """Daily-return calendar and incremental candlestick viewer."""

    def __init__(self, parent: "StockWidget", position: Position | None = None, tab: str = "calendar") -> None:
        super().__init__(parent)
        self.parent = parent
        self.current_month = datetime.now().replace(day=1)
        self.calendar_mode = str(parent.store.settings.get("daily_display", "amount"))
        self.current_position_id = position.id if position else (parent.store.positions[0].id if parent.store.positions else "")
        self.chart_period = "realtime"
        self.chart_generation = 0
        self.chart_cache: dict[tuple[str, str], list[dict[str, float]]] = {}
        self.candles: list[dict[str, float]] = []
        self.candle_items: list[tuple[int, int]] = []
        self.axis_items: list[tuple[int, int]] = []
        self.axis_percent_items: list[int] = []
        self.time_items: list[int] = []
        self.realtime_line_item: int | None = None
        self.realtime_area_item: int | None = None
        self.realtime_last_item: int | None = None
        self.chart_point_coords: list[tuple[float, float]] = []
        self.chart_point_x: list[float] = []
        self.chart_bounds = (0.0, 0.0, 0.0, 0.0)
        self.hover_items: dict[str, int] = {}
        self.hover_pointer: tuple[float, float] | None = None
        self.hover_index: int | None = None
        self.pending_hover: tuple[float, float] | None = None
        self.hover_after_id: str | None = None
        self.active_tab = tab
        self.displayed_chart_key: tuple[str, str] | None = None

        self.title("浮盈 · 收益日历与K线")
        self.configure(bg=BG)
        self.geometry(f"{parent.px(720)}x{parent.px(500)}")
        self.minsize(parent.px(660), parent.px(460))
        self.transient(parent)
        self.attributes("-topmost", bool(parent.store.settings.get("topmost", True)))
        self.protocol("WM_DELETE_WINDOW", self.close)

        shell = tk.Frame(self, bg=BG, padx=16, pady=14)
        shell.pack(fill="both", expand=True)
        header = tk.Frame(shell, bg=BG)
        header.pack(fill="x", pady=(0, 12))
        tk.Label(header, text="收益与行情", bg=BG, fg=TEXT, font=("Microsoft YaHei UI", 14, "bold")).pack(side="left")
        self.calendar_tab_btn = self._tab_button(header, "收益日历", lambda: self.select_tab("calendar"))
        self.chart_tab_btn = self._tab_button(header, "持仓K线", lambda: self.select_tab("chart"))
        self.chart_tab_btn.pack(side="right")
        self.calendar_tab_btn.pack(side="right", padx=(0, 6))

        self.content = tk.Frame(shell, bg=BG)
        self.content.pack(fill="both", expand=True)
        self.calendar_view = tk.Frame(self.content, bg=BG, padx=14, pady=12)
        self.chart_view = tk.Frame(self.content, bg=BG, padx=14, pady=12)
        self._build_calendar()
        self._build_chart()
        self.select_tab(tab)
        self.apply_theme()
        self.after(20, self._center)
        self.after(30, lambda: (apply_rounded_region(self, 14), apply_caption_colors(self, BG, TEXT)))

    @staticmethod
    def _tab_button(parent: tk.Widget, text: str, command) -> tk.Button:
        return tk.Button(
            parent,
            text=text,
            command=command,
            bg=BG,
            fg=TEXT,
            activebackground=PANEL_HOVER,
            activeforeground=TEXT,
            relief="flat",
            bd=0,
            padx=12,
            pady=5,
            font=("Microsoft YaHei UI", 8, "bold"),
            cursor="hand2",
        )

    def _center(self) -> None:
        if not self.winfo_exists():
            return
        self.update_idletasks()
        x = self.parent.winfo_x() + (self.parent.winfo_width() - self.winfo_width()) // 2
        y = self.parent.winfo_y() + (self.parent.winfo_height() - self.winfo_height()) // 2
        self.geometry(f"+{max(10, x)}+{max(10, y)}")

    def apply_theme(self) -> None:
        """Use one sampled glass color across the complete secondary window."""
        if not self.winfo_exists():
            return

        def walk(widget: tk.Misc):
            yield widget
            for child in widget.winfo_children():
                yield from walk(child)

        self.configure(bg=BG)
        for widget in walk(self):
            try:
                if isinstance(widget, (tk.Frame, tk.Label, tk.Canvas)):
                    widget.configure(bg=BG)
                elif isinstance(widget, (tk.Button, tk.Menubutton)):
                    widget.configure(bg=BG, activebackground=PANEL_HOVER)
            except tk.TclError:
                pass
        self.position_menu.configure(bg=BG, activebackground=PANEL_HOVER, fg=TEXT, activeforeground=TEXT)
        self.chart_canvas.configure(bg=BG, highlightbackground=LINE)
        self.calendar_tab_btn.configure(bg=ACCENT if self.active_tab == "calendar" else BG, fg="#FFFFFF" if self.active_tab == "calendar" else TEXT)
        self.chart_tab_btn.configure(bg=ACCENT if self.active_tab == "chart" else BG, fg="#FFFFFF" if self.active_tab == "chart" else TEXT)
        for key, button in self.period_buttons.items():
            button.configure(bg=ACCENT if key == self.chart_period else BG, fg="#FFFFFF" if key == self.chart_period else TEXT)
        grid_color = blend_rgb(hex_to_rgb(BG), hex_to_rgb(TEXT), 0.16)
        for line_item, text_item in self.axis_items:
            self.chart_canvas.itemconfigure(line_item, fill=grid_color)
            self.chart_canvas.itemconfigure(text_item, fill=MUTED)
        for item in self.time_items:
            self.chart_canvas.itemconfigure(item, fill=MUTED)
        if self.hover_items:
            self.chart_canvas.itemconfigure(self.hover_items["tooltip_bg"], fill=BG, outline=LINE)
            self.chart_canvas.itemconfigure(self.hover_items["tooltip"], fill=TEXT)
        apply_caption_colors(self, BG, TEXT)

    def _build_calendar(self) -> None:
        toolbar = tk.Frame(self.calendar_view, bg=BG)
        toolbar.pack(fill="x", pady=(0, 10))
        tk.Button(toolbar, text="‹", command=lambda: self.change_month(-1), bg=BG, fg=TEXT, relief="flat", bd=0, width=3, cursor="hand2").pack(side="left")
        self.month_label = tk.Label(toolbar, text="", bg=BG, fg=TEXT, font=("Microsoft YaHei UI", 11, "bold"))
        self.month_label.pack(side="left", padx=10)
        tk.Button(toolbar, text="›", command=lambda: self.change_month(1), bg=BG, fg=TEXT, relief="flat", bd=0, width=3, cursor="hand2").pack(side="left")
        self.calendar_mode_btn = tk.Button(toolbar, command=self.toggle_calendar_mode, bg=BG, fg=ACCENT, relief="flat", bd=0, padx=10, pady=4, font=("Microsoft YaHei UI", 8, "bold"), cursor="hand2")
        self.calendar_mode_btn.pack(side="right")
        self.month_total_label = tk.Label(toolbar, text="", bg=BG, fg=MUTED, font=("Microsoft YaHei UI", 8, "bold"))
        self.month_total_label.pack(side="right", padx=(0, 12))

        grid = tk.Frame(self.calendar_view, bg=BG)
        grid.pack(fill="both", expand=True)
        for column, title in enumerate(("一", "二", "三", "四", "五", "六", "日")):
            grid.grid_columnconfigure(column, weight=1, uniform="calendar")
            tk.Label(grid, text=title, bg=BG, fg=MUTED, font=("Microsoft YaHei UI", 8, "bold")).grid(row=0, column=column, sticky="nsew", pady=(0, 6))
        for row in range(1, 7):
            grid.grid_rowconfigure(row, weight=1, uniform="calendar-row")

        self.calendar_cells: list[dict[str, tk.Widget]] = []
        for index in range(42):
            row, column = divmod(index, 7)
            cell = tk.Frame(grid, bg=BG, padx=7, pady=5, highlightthickness=1, highlightbackground=LINE)
            cell.grid(row=row + 1, column=column, sticky="nsew", padx=2, pady=2)
            day_label = tk.Label(cell, text="", bg=BG, fg=MUTED, font=("Segoe UI", 8, "bold"), anchor="w")
            day_label.pack(fill="x")
            value_label = tk.Label(cell, text="", bg=BG, fg=TEXT, font=("Segoe UI", 9, "bold"), anchor="w")
            value_label.pack(fill="x", pady=(5, 0))
            self.calendar_cells.append({"frame": cell, "day": day_label, "value": value_label})

    def _build_chart(self) -> None:
        toolbar = tk.Frame(self.chart_view, bg=BG)
        toolbar.pack(fill="x", pady=(0, 8))
        self.position_button = tk.Menubutton(toolbar, bg=BG, fg=TEXT, activebackground=PANEL_HOVER, relief="flat", bd=0, padx=10, pady=4, font=("Microsoft YaHei UI", 9, "bold"), cursor="hand2")
        self.position_menu = tk.Menu(self.position_button, tearoff=0, bg=BG, fg=TEXT, activebackground=PANEL_HOVER, activeforeground=TEXT)
        self.position_button.configure(menu=self.position_menu)
        self.position_button.pack(side="left")
        self.period_buttons: dict[str, tk.Button] = {}
        for period, title in (("week", "周K"), ("day", "日K"), ("realtime", "实时")):
            button = tk.Button(toolbar, text=title, command=lambda value=period: self.set_chart_period(value), bg=BG, fg=TEXT, activebackground=PANEL_HOVER, relief="flat", bd=0, padx=10, pady=4, font=("Microsoft YaHei UI", 8, "bold"), cursor="hand2")
            button.pack(side="right", padx=(5, 0))
            self.period_buttons[period] = button
        self.chart_status = tk.Label(self.chart_view, text="请选择持仓", bg=BG, fg=MUTED, font=("Microsoft YaHei UI", 8), anchor="w")
        self.chart_status.pack(fill="x", pady=(0, 5))
        self.chart_canvas = tk.Canvas(self.chart_view, bg=BG, highlightthickness=1, highlightbackground=LINE, bd=0, cursor="crosshair")
        self.chart_canvas.pack(fill="both", expand=True)
        self.chart_canvas.bind("<Configure>", lambda _event: self.redraw_chart())
        self.chart_canvas.bind("<Motion>", self.queue_chart_hover)
        self.chart_canvas.bind("<Leave>", lambda _event: self.hide_chart_hover())
        self.refresh_position_menu()

    def select_tab(self, tab: str) -> None:
        self.active_tab = tab
        self.calendar_view.pack_forget()
        self.chart_view.pack_forget()
        if tab == "chart":
            self.chart_view.pack(fill="both", expand=True)
            self.calendar_tab_btn.configure(bg=BG, fg=TEXT)
            self.chart_tab_btn.configure(bg=ACCENT, fg="#FFFFFF")
            self.refresh_position_menu()
            self.load_chart()
        else:
            self.calendar_view.pack(fill="both", expand=True)
            self.calendar_tab_btn.configure(bg=ACCENT, fg="#FFFFFF")
            self.chart_tab_btn.configure(bg=BG, fg=TEXT)
            self.refresh_calendar()

    def change_month(self, offset: int) -> None:
        month = self.current_month.month - 1 + offset
        year = self.current_month.year + month // 12
        self.current_month = self.current_month.replace(year=year, month=month % 12 + 1, day=1)
        self.refresh_calendar()

    def toggle_calendar_mode(self) -> None:
        self.calendar_mode = "percent" if self.calendar_mode == "amount" else "amount"
        self.parent.store.settings["daily_display"] = self.calendar_mode
        self.parent.store.save()
        self.refresh_calendar()

    def refresh_calendar(self) -> None:
        if not self.winfo_exists():
            return
        year, month = self.current_month.year, self.current_month.month
        self.month_label.configure(text=f"{year}年{month}月")
        self.calendar_mode_btn.configure(text="显示金额" if self.calendar_mode == "percent" else "显示比例")
        first_weekday, days_in_month = calendar.monthrange(year, month)
        month_entries: list[dict[str, float]] = []
        today = datetime.now().date()
        for index, widgets in enumerate(self.calendar_cells):
            day = index - first_weekday + 1
            frame, day_label, value_label = widgets["frame"], widgets["day"], widgets["value"]
            if not 1 <= day <= days_in_month:
                day_label.configure(text="")
                value_label.configure(text="")
                frame.configure(bg=BG, highlightbackground=BG)
                day_label.configure(bg=BG)
                value_label.configure(bg=BG)
                continue
            date_value = datetime(year, month, day).date()
            is_today = date_value == today
            cell_bg = BG
            frame.configure(bg=cell_bg, highlightbackground=ACCENT if is_today else LINE)
            day_label.configure(text=str(day), bg=cell_bg, fg=TEXT if date_value.weekday() < 5 else HINT)
            value_label.configure(bg=cell_bg)
            entry = self.parent.store.daily_returns.get(date_value.isoformat())
            if not entry:
                value_label.configure(text="", fg=MUTED)
                continue
            month_entries.append(entry)
            profit = float(entry.get("profit", 0.0))
            base = float(entry.get("base", 0.0))
            if self.calendar_mode == "percent":
                value = f"{profit / base * 100:+.2f}%" if base else "0.00%"
            else:
                sign = "+" if profit > 0 else "-" if profit < 0 else ""
                value = f"{sign}¥{abs(profit):.2f}"
            value_label.configure(text=value, fg=PROFIT if profit > 0 else LOSS if profit < 0 else TEXT)
        total_profit = sum(float(item.get("profit", 0.0)) for item in month_entries)
        if self.calendar_mode == "percent":
            bases = [float(item.get("base", 0.0)) for item in month_entries if float(item.get("base", 0.0)) > 0]
            average_base = sum(bases) / len(bases) if bases else 0.0
            total_text = f"本月 {total_profit / average_base * 100:+.2f}%" if average_base else "本月 0.00%"
        else:
            total_sign = "+" if total_profit > 0 else "-" if total_profit < 0 else ""
            total_text = f"本月 {total_sign}¥{abs(total_profit):.2f}"
        self.month_total_label.configure(text=total_text, fg=PROFIT if total_profit > 0 else LOSS if total_profit < 0 else MUTED)

    def refresh_position_menu(self) -> None:
        positions = self.parent.store.positions
        valid_ids = {position.id for position in positions}
        if self.current_position_id not in valid_ids:
            self.current_position_id = positions[0].id if positions else ""
        self.position_menu.delete(0, "end")
        for position in positions:
            self.position_menu.add_command(label=position.name, command=lambda value=position.id: self.select_position(value))
        current = next((position for position in positions if position.id == self.current_position_id), None)
        self.position_button.configure(text=(current.name[:16] + "⌄") if current else "暂无持仓")

    def select_position(self, position_id: str) -> None:
        self.current_position_id = position_id
        self.refresh_position_menu()
        self.load_chart()

    def set_chart_period(self, period: str) -> None:
        if self.chart_period == period:
            return
        self.chart_period = period
        self.load_chart()

    def clear_chart(self) -> None:
        self.candles = []
        self.chart_canvas.delete("all")
        self.candle_items = []
        self.axis_items = []
        self.axis_percent_items = []
        self.time_items = []
        self.realtime_line_item = None
        self.realtime_area_item = None
        self.realtime_last_item = None
        self.chart_point_coords = []
        self.chart_point_x = []
        self.hover_items = {}
        self.hover_pointer = None
        self.hover_index = None
        self.pending_hover = None
        if self.hover_after_id is not None:
            try:
                self.after_cancel(self.hover_after_id)
            except tk.TclError:
                pass
            self.hover_after_id = None
        self.displayed_chart_key = None

    def load_chart(self) -> None:
        position = next((item for item in self.parent.store.positions if item.id == self.current_position_id), None)
        for key, button in self.period_buttons.items():
            button.configure(bg=ACCENT if key == self.chart_period else BG, fg="#FFFFFF" if key == self.chart_period else TEXT)
        if not position:
            self.clear_chart()
            self.chart_status.configure(text="暂无持仓", fg=MUTED)
            return
        cache_key = (position.symbol, self.chart_period)
        if cache_key in self.chart_cache:
            self.apply_chart_data(cache_key, self.chart_cache[cache_key])
            return
        if self.displayed_chart_key != cache_key:
            self.clear_chart()
        self.chart_generation += 1
        generation = self.chart_generation
        self.chart_status.configure(text=f"{position.name} · K线加载中…", fg=WARNING)
        if self.chart_period == "realtime":
            local_candles = self.parent.merge_intraday_candles(position.symbol, [])
            if not local_candles and position.price and market_status(position.symbol)[0]:
                now = time.time()
                local_candles = [{"timestamp": now, "open": position.price, "high": position.price, "low": position.price, "close": position.price}]
            if local_candles:
                self.candles = [dict(candle) for candle in local_candles]
                self.displayed_chart_key = cache_key
                self.chart_status.configure(text=f"{position.name} · 本地实时记录 · 补充历史中…", fg=MUTED)
                self.redraw_chart()

        def worker() -> None:
            try:
                candles = QuoteService.fetch_candles(position.symbol, self.chart_period)
                self.parent.quote_queue.put(("ui", lambda: self.finish_chart_load(generation, cache_key, candles, "")))
            except Exception as exc:
                message = str(exc).strip() or "K线加载失败"
                self.parent.quote_queue.put(("ui", lambda: self.finish_chart_load(generation, cache_key, [], message)))
        threading.Thread(target=worker, daemon=True).start()

    def finish_chart_load(self, generation: int, cache_key: tuple[str, str], candles: list[dict[str, float]], error: str) -> None:
        if not self.winfo_exists() or generation != self.chart_generation:
            return
        if error:
            if self.chart_period == "realtime" and self.candles:
                self.chart_status.configure(text=f"本地实时记录 · 历史暂不可用：{error}", fg=WARNING)
            else:
                self.chart_status.configure(text=error, fg=WARNING)
            return
        self.chart_cache[cache_key] = candles
        self.apply_chart_data(cache_key, candles)

    def apply_chart_data(self, cache_key: tuple[str, str], candles: list[dict[str, float]]) -> None:
        position = next((item for item in self.parent.store.positions if item.id == self.current_position_id), None)
        if not position or cache_key != (position.symbol, self.chart_period):
            return
        source_candles = self.parent.merge_intraday_candles(position.symbol, candles) if self.chart_period == "realtime" else candles
        self.candles = [dict(candle) for candle in source_candles]
        self.displayed_chart_key = cache_key
        self.chart_status.configure(text=f"{position.name} · {position.symbol} · {len(self.candles)}根", fg=MUTED)
        self.redraw_chart()

    def _same_candle_bucket(self, left: float, right: float, symbol: str) -> bool:
        market = market_key_for_symbol(symbol)
        if self.chart_period == "realtime":
            return int(left // 60) == int(right // 60)
        timezone_name = MARKET_CONFIG[market]["timezone"]
        try:
            zone = ZoneInfo(timezone_name)
        except ZoneInfoNotFoundError:
            zone = timezone.utc
        left_date = datetime.fromtimestamp(left, zone)
        right_date = datetime.fromtimestamp(right, zone)
        if self.chart_period == "day":
            return left_date.date() == right_date.date()
        return left_date.isocalendar()[:2] == right_date.isocalendar()[:2]

    def on_quote(self, position: Position) -> None:
        if not self.winfo_exists() or position.id != self.current_position_id or not self.candles or not position.price:
            return
        if self.chart_period == "realtime":
            is_open, state = market_status(position.symbol)
            if not is_open:
                market_label = MARKET_CONFIG[market_key_for_symbol(position.symbol)]["label"]
                self.chart_status.configure(text=f"{position.name} · {state.replace(market_label, '')} · 保留最后分时", fg=MUTED)
                return
        now = time.time()
        latest = self.candles[-1]
        if self.chart_period == "realtime" and now - float(latest["timestamp"]) >= 2.0:
            self.candles.append({"timestamp": now, "open": position.price, "high": position.price, "low": position.price, "close": position.price})
            self.candles = self.candles[-QuoteService.CANDLE_PERIODS["realtime"][2]:]
        elif self._same_candle_bucket(float(latest["timestamp"]), now, position.symbol):
            latest["close"] = position.price
            latest["high"] = max(float(latest["high"]), position.price)
            latest["low"] = min(float(latest["low"]), position.price)
        else:
            previous = float(latest["close"])
            self.candles.append({"timestamp": now, "open": previous, "high": max(previous, position.price), "low": min(previous, position.price), "close": position.price})
            limit = QuoteService.CANDLE_PERIODS[self.chart_period][2]
            self.candles = self.candles[-limit:]
        self.chart_cache[(position.symbol, self.chart_period)] = [dict(candle) for candle in self.candles]
        self.chart_status.configure(text=f"{position.name} · 最新 {format_price(position.price, position.precision)} · {datetime.now().strftime('%H:%M:%S')}", fg=MUTED)
        self.redraw_chart()

    def redraw_chart(self) -> None:
        if not self.candles or not self.chart_canvas.winfo_exists():
            return
        canvas = self.chart_canvas
        width, height = max(200, canvas.winfo_width()), max(160, canvas.winfo_height())
        is_realtime = self.chart_period == "realtime"
        left, top = (72 if is_realtime else 46), 14
        right, bottom = width - (52 if is_realtime else 12), height - 25
        reference_price = 0.0
        limit_ratio: float | None = None
        if is_realtime:
            values = [float(candle["close"]) for candle in self.candles]
            first = self.candles[0]
            reference_price = float(first.get("open") or first.get("close") or 0.0)
            if reference_price <= 0:
                reference_price = values[0]
            position = next((item for item in self.parent.store.positions if item.id == self.current_position_id), None)
            market = market_key_for_symbol(position.symbol) if position else ""
            if market == "CN":
                code = position.symbol.split(".", 1)[0] if position else ""
                name = (position.name if position else "").upper()
                if "ST" in name:
                    limit_ratio = 0.05
                elif code.startswith(("300", "301", "688", "689")):
                    limit_ratio = 0.20
                elif (position and position.symbol.endswith(".BJ")) or code.startswith(("4", "8")):
                    limit_ratio = 0.30
                else:
                    limit_ratio = 0.10
            observed_ratio = max((abs(value / reference_price - 1.0) for value in values), default=0.0)
            # Keep the opening price exactly in the middle, then choose a calm,
            # symmetric scale.  Nice percentage steps avoid the old behavior
            # where a few ticks were stretched to the full chart height.  For
            # A shares, the scale never exceeds the price limit unless the
            # source itself reports an out-of-range value.
            target_span = max(0.005, observed_ratio * 1.12)
            nice_spans = (0.005, 0.01, 0.015, 0.02, 0.03, 0.05, 0.075, 0.10, 0.15, 0.20, 0.30)
            half_span = next((span for span in nice_spans if span >= target_span), target_span)
            if limit_ratio is not None and target_span <= limit_ratio:
                half_span = min(half_span, limit_ratio)
            low = max(0.000001, reference_price * (1.0 - half_span))
            high = reference_price * (1.0 + half_span)
        else:
            lows = [float(candle["low"]) for candle in self.candles]
            highs = [float(candle["high"]) for candle in self.candles]
            low, high = min(lows), max(highs)
            padding = max((high - low) * 0.08, abs(high) * 0.001, 0.001)
            low, high = low - padding, high + padding
        chart_height = max(1, bottom - top)
        chart_width = max(1, right - left)
        step = chart_width / max(1, len(self.candles))
        self.chart_bounds = (left, top, right, bottom)
        position = next((item for item in self.parent.store.positions if item.id == self.current_position_id), None)
        precision = position.precision if position else 2

        grid_color = blend_rgb(hex_to_rgb(BG), hex_to_rgb(TEXT), 0.16)
        required_axis_items = 5 if is_realtime else 4
        while len(self.axis_items) < required_axis_items:
            self.axis_items.append((canvas.create_line(0, 0, 0, 0, fill=grid_color, width=1), canvas.create_text(0, 0, fill=MUTED, font=("Segoe UI", 7), anchor="e")))
        while len(self.axis_percent_items) < 5:
            self.axis_percent_items.append(canvas.create_text(0, 0, fill=MUTED, font=("Segoe UI", 7), anchor="w"))
        for index, (line_item, text_item) in enumerate(self.axis_items):
            if index >= required_axis_items:
                canvas.itemconfigure(line_item, state="hidden")
                canvas.itemconfigure(text_item, state="hidden")
                continue
            ratio = index / (required_axis_items - 1)
            y = top + chart_height * ratio
            price = high - (high - low) * ratio
            canvas.coords(line_item, left, y, right, y)
            canvas.coords(text_item, left - 5, y)
            is_middle = is_realtime and index == 2
            label = format_price(price, precision)
            reaches_limit = limit_ratio is not None and half_span >= limit_ratio - 0.000001
            if is_realtime and index == 0:
                label = f"{'涨停' if reaches_limit else '涨'} {label}"
            elif is_realtime and is_middle:
                label = f"开盘 {label}"
            elif is_realtime and index == required_axis_items - 1:
                label = f"{'跌停' if reaches_limit else '跌'} {label}"
            canvas.itemconfigure(line_item, fill=blend_rgb(hex_to_rgb(BG), hex_to_rgb(TEXT), 0.28) if is_middle else grid_color, width=2 if is_middle else 1, state="normal")
            canvas.itemconfigure(text_item, text=label, fill=MUTED, state="normal")
            if is_realtime:
                change = (price / reference_price - 1.0) * 100
                percent_item = self.axis_percent_items[index]
                canvas.coords(percent_item, right + 6, y)
                color = PROFIT if change > 0.0001 else LOSS if change < -0.0001 else MUTED
                canvas.itemconfigure(percent_item, text=f"{change:+.2f}%" if abs(change) > 0.0001 else "0.00%", fill=color, state="normal")
        if not is_realtime:
            for item in self.axis_percent_items:
                canvas.itemconfigure(item, state="hidden")

        to_y = lambda value: top + (high - value) / (high - low) * chart_height
        if self.chart_period == "realtime" and position:
            self.chart_point_coords = [
                (left + chart_width * trading_session_progress(position.symbol, float(candle["timestamp"])), to_y(float(candle["close"])))
                for candle in self.candles
            ]
        else:
            self.chart_point_coords = [
                (left + step * (index + 0.5), to_y(float(candle["close"])))
                for index, candle in enumerate(self.candles)
            ]
        self.chart_point_x = [point[0] for point in self.chart_point_coords]

        if is_realtime:
            for wick, body in self.candle_items:
                canvas.itemconfigure(wick, state="hidden")
                canvas.itemconfigure(body, state="hidden")
            if self.realtime_area_item is None:
                self.realtime_area_item = canvas.create_polygon(0, 0, 0, 0, fill="#D7EAF5", outline="")
            if self.realtime_line_item is None:
                self.realtime_line_item = canvas.create_line(0, 0, 0, 0, fill="#087FC0", width=2, joinstyle="round")
            if self.realtime_last_item is None:
                self.realtime_last_item = canvas.create_oval(0, 0, 0, 0, fill="#087FC0", outline=BG, width=2)
            display_points = aggregate_realtime_points(self.chart_point_coords)
            line_coords = [coordinate for point in display_points for coordinate in point]
            if len(line_coords) == 2:
                line_coords.extend(line_coords)
            first_x, last_x = display_points[0][0], display_points[-1][0]
            area_coords = [first_x, bottom, *line_coords, last_x, bottom]
            canvas.coords(self.realtime_area_item, *area_coords)
            canvas.coords(self.realtime_line_item, *line_coords)
            last_x, last_y = self.chart_point_coords[-1]
            canvas.coords(self.realtime_last_item, last_x - 3, last_y - 3, last_x + 3, last_y + 3)
            area_fill = blend_rgb(hex_to_rgb(BG), hex_to_rgb("#087FC0"), 0.12)
            canvas.itemconfigure(self.realtime_area_item, fill=area_fill, stipple="", state="normal")
            canvas.itemconfigure(self.realtime_line_item, state="normal")
            canvas.itemconfigure(self.realtime_last_item, state="normal")
            canvas.tag_lower(self.realtime_area_item)
            canvas.tag_raise(self.realtime_line_item)
            canvas.tag_raise(self.realtime_last_item)
        else:
            if self.realtime_area_item is not None:
                canvas.itemconfigure(self.realtime_area_item, state="hidden")
            if self.realtime_line_item is not None:
                canvas.itemconfigure(self.realtime_line_item, state="hidden")
            if self.realtime_last_item is not None:
                canvas.itemconfigure(self.realtime_last_item, state="hidden")
            while len(self.candle_items) < len(self.candles):
                self.candle_items.append((canvas.create_line(0, 0, 0, 0, width=1), canvas.create_rectangle(0, 0, 0, 0, width=1)))
            while len(self.candle_items) > len(self.candles):
                wick, body = self.candle_items.pop(0)
                canvas.delete(wick)
                canvas.delete(body)
            body_width = max(2, min(9, step * 0.58))
            for index, candle in enumerate(self.candles):
                x = self.chart_point_coords[index][0]
                open_y, close_y = to_y(float(candle["open"])), self.chart_point_coords[index][1]
                high_y, low_y = to_y(float(candle["high"])), to_y(float(candle["low"]))
                color = PROFIT if float(candle["close"]) >= float(candle["open"]) else LOSS
                wick, body = self.candle_items[index]
                canvas.coords(wick, x, high_y, x, low_y)
                canvas.itemconfigure(wick, fill=color, state="normal")
                canvas.coords(body, x - body_width / 2, min(open_y, close_y), x + body_width / 2, max(open_y, close_y, min(open_y, close_y) + 1))
                canvas.itemconfigure(body, outline=color, fill=color, state="normal")

        required_time_items = 5 if self.chart_period == "realtime" else 2
        while len(self.time_items) < required_time_items:
            self.time_items.append(canvas.create_text(0, 0, fill=MUTED, font=("Segoe UI", 7)))
        for item in self.time_items:
            canvas.itemconfigure(item, state="hidden")
        if self.chart_period == "realtime" and position:
            for index, (progress, label) in enumerate(intraday_axis_labels(position.symbol)):
                x = left + chart_width * progress
                anchor = "w" if progress == 0 else "e" if progress == 1 else "center"
                canvas.coords(self.time_items[index], x, bottom + 13)
                canvas.itemconfigure(self.time_items[index], text=label, anchor=anchor, state="normal")
        else:
            canvas.coords(self.time_items[0], left, bottom + 13)
            canvas.itemconfigure(self.time_items[0], text=datetime.fromtimestamp(float(self.candles[0]["timestamp"])).strftime("%m-%d"), anchor="w", state="normal")
            canvas.coords(self.time_items[1], right, bottom + 13)
            canvas.itemconfigure(self.time_items[1], text=datetime.fromtimestamp(float(self.candles[-1]["timestamp"])).strftime("%m-%d"), anchor="e", state="normal")
        self._ensure_hover_items()
        for item in self.hover_items.values():
            canvas.tag_raise(item)
        if self.hover_pointer:
            self.show_chart_hover_at(self.hover_pointer[0], self.hover_pointer[1], force=True)

    def _ensure_hover_items(self) -> None:
        if self.hover_items:
            return
        canvas = self.chart_canvas
        self.hover_items = {
            "vertical": canvas.create_line(0, 0, 0, 0, fill="#6D8492", dash=(3, 3), state="hidden"),
            "horizontal": canvas.create_line(0, 0, 0, 0, fill="#9CB0BC", dash=(3, 3), state="hidden"),
            "point": canvas.create_oval(0, 0, 0, 0, fill="#087FC0", outline="#FFFFFF", width=2, state="hidden"),
            "tooltip_bg": canvas.create_rectangle(0, 0, 0, 0, fill=BG, outline=LINE, state="hidden"),
            "tooltip": canvas.create_text(0, 0, fill=TEXT, font=("Microsoft YaHei UI", 8, "bold"), anchor="nw", state="hidden"),
            "tooltip_change": canvas.create_text(0, 0, fill="#FFFFFF", font=("Microsoft YaHei UI", 8, "bold"), anchor="nw", state="hidden"),
        }

    def queue_chart_hover(self, event) -> None:
        """Coalesce Windows motion messages so stale pointer positions never queue up."""
        self.pending_hover = (float(event.x), float(event.y))
        if self.hover_after_id is None:
            self.hover_after_id = self.after_idle(self.flush_chart_hover)

    def flush_chart_hover(self) -> None:
        self.hover_after_id = None
        pointer = self.pending_hover
        self.pending_hover = None
        if pointer is not None and self.winfo_exists():
            self.show_chart_hover_at(pointer[0], pointer[1])

    def show_chart_hover(self, event) -> None:
        """Immediate compatibility entry point used by tests and internal callers."""
        self.show_chart_hover_at(float(event.x), float(event.y))

    def show_chart_hover_at(self, pointer_x: float, pointer_y: float, force: bool = False) -> None:
        if not self.candles or not self.chart_point_coords:
            return
        left, top, right, bottom = self.chart_bounds
        if not (left <= pointer_x <= right and top <= pointer_y <= bottom):
            self.hide_chart_hover()
            return
        self.hover_pointer = (pointer_x, pointer_y)
        self._ensure_hover_items()
        insertion = bisect_left(self.chart_point_x, pointer_x)
        candidates = [max(0, min(len(self.chart_point_x) - 1, insertion + offset)) for offset in (-1, 0)]
        index = min(candidates, key=lambda item: abs(self.chart_point_x[item] - pointer_x))
        if not force and index == self.hover_index:
            return
        self.hover_index = index
        x, y = self.chart_point_coords[index]
        candle = self.candles[index]
        position = next((item for item in self.parent.store.positions if item.id == self.current_position_id), None)
        precision = position.precision if position else 2
        close_value = float(candle["close"])
        previous_close = float(position.previous_close) if position and position.previous_close else 0.0
        change = (close_value / previous_close - 1) * 100 if previous_close else 0.0
        time_format = "%Y-%m-%d %H:%M:%S" if self.chart_period == "realtime" else "%Y-%m-%d"
        stamp = datetime.fromtimestamp(float(candle["timestamp"])).strftime(time_format)
        text = f"{stamp}   价格 {format_price(close_value, precision)}   "
        change_text = f"涨跌 {change:+.2f}%"
        change_color = PROFIT if change > 0 else LOSS if change < 0 else MUTED
        canvas = self.chart_canvas
        canvas.coords(self.hover_items["vertical"], x, top, x, bottom)
        canvas.coords(self.hover_items["horizontal"], left, y, right, y)
        radius = 4
        canvas.coords(self.hover_items["point"], x - radius, y - radius, x + radius, y + radius)
        tooltip_x = x + 12 if x < (left + right) / 2 else x - 12
        tooltip_on_right = x < (left + right) / 2
        tooltip_anchor = "nw" if tooltip_on_right else "ne"
        tooltip_y = max(top + 6, min(y - 30, bottom - 26))
        canvas.itemconfigure(self.hover_items["tooltip"], text=text, anchor=tooltip_anchor)
        canvas.itemconfigure(
            self.hover_items["tooltip_change"],
            text=change_text,
            fill=change_color,
            anchor=tooltip_anchor,
        )
        canvas.itemconfigure(self.hover_items["tooltip"], state="normal")
        canvas.itemconfigure(self.hover_items["tooltip_change"], state="normal")
        if tooltip_on_right:
            canvas.coords(self.hover_items["tooltip"], tooltip_x, tooltip_y)
            prefix_bbox = canvas.bbox(self.hover_items["tooltip"])
            change_x = prefix_bbox[2] if prefix_bbox else tooltip_x
            canvas.coords(self.hover_items["tooltip_change"], change_x, tooltip_y)
        else:
            canvas.coords(self.hover_items["tooltip_change"], tooltip_x, tooltip_y)
            change_bbox = canvas.bbox(self.hover_items["tooltip_change"])
            prefix_x = change_bbox[0] if change_bbox else tooltip_x
            canvas.coords(self.hover_items["tooltip"], prefix_x, tooltip_y)
        prefix_bbox = canvas.bbox(self.hover_items["tooltip"])
        change_bbox = canvas.bbox(self.hover_items["tooltip_change"])
        if prefix_bbox and change_bbox:
            canvas.coords(
                self.hover_items["tooltip_bg"],
                min(prefix_bbox[0], change_bbox[0]) - 6,
                min(prefix_bbox[1], change_bbox[1]) - 4,
                max(prefix_bbox[2], change_bbox[2]) + 6,
                max(prefix_bbox[3], change_bbox[3]) + 4,
            )
        for item in self.hover_items.values():
            canvas.itemconfigure(item, state="normal")
            canvas.tag_raise(item)
        canvas.tag_raise(self.hover_items["tooltip"])
        canvas.tag_raise(self.hover_items["tooltip_change"])

    def hide_chart_hover(self) -> None:
        self.hover_pointer = None
        self.hover_index = None
        self.pending_hover = None
        if self.hover_after_id is not None:
            try:
                self.after_cancel(self.hover_after_id)
            except tk.TclError:
                pass
            self.hover_after_id = None
        if not self.hover_items:
            return
        for item in self.hover_items.values():
            self.chart_canvas.itemconfigure(item, state="hidden")

    def close(self) -> None:
        if self.hover_after_id is not None:
            try:
                self.after_cancel(self.hover_after_id)
            except tk.TclError:
                pass
            self.hover_after_id = None
        self.parent.insights_window = None
        self.destroy()


class StockWidget(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.store = Store()
        self.intraday_day = datetime.now().date().isoformat()
        self.intraday_points: dict[str, list[list[float]]] = {}
        self.last_intraday_save_at = 0.0
        self.load_intraday_cache()
        load_market_calendar_cache()
        self.ui_scale = get_dpi_for_point(int(self.store.settings["x"]), int(self.store.settings["y"])) / 96.0
        try:
            self.tk.call("tk", "scaling", 96 * self.ui_scale / 72)
        except tk.TclError:
            pass
        self.quote_queue: queue.Queue = queue.Queue()
        self.refreshing = False
        self.fx_rates: dict[str, float] = {"CNY": 1.0}
        self.drag_origin: tuple[int, int, int, int] | None = None
        self.taskbar_resize_origin: tuple[int, int, int] | None = None
        self.after_id = None
        self.taskbar_watchdog_id = None
        self.taskbar_popup: tk.Toplevel | None = None
        self.row_widgets: dict[str, dict[str, tk.Widget]] = {}
        self.drag_widgets: list[tk.Widget] = []
        self.privacy_reveal = False
        self.hidden_to_tray = False
        self.tray_icon = None
        self.online_state = is_network_available()
        self.hotkey_privacy_down = False
        self.hotkey_hide_down = False
        self.privacy_hover_job = None
        self.compact_animating = False
        self.settings_window: tk.Toplevel | None = None
        self.insights_window: InsightsWindow | None = None
        self.last_refresh_at = 0.0
        self.refresh_started_at = 0.0
        self.last_fx_refresh_at = 0.0
        self.taskbar_vertical = False
        self.taskbar_position_widgets: dict[str, dict[str, tk.Widget]] = {}
        self.last_underlay_color: tuple[int, int, int] | None = None
        self.underlay_candidate: tuple[int, int, int] | None = None
        self.underlay_candidate_count = 0
        self.store.settings["autostart"] = autostart_enabled()

        self.title(f"{APP_NAME} · 股票桌面小组件")
        # A normal frame is useful for accessibility/visual QA; production stays borderless.
        self.overrideredirect(os.environ.get("STOCK_WIDGET_DEBUG_WINDOW") != "1")
        self.configure(bg=BG)
        self.attributes("-topmost", self.store.settings["topmost"])
        opacity = max(40, min(95, int(self.store.settings.get("theme_opacity", round(WINDOW_OPACITY * 100)))))
        self.store.settings["theme_opacity"] = opacity
        self.attributes("-alpha", opacity / 100)
        initial_width, initial_height = self.px(WINDOW_WIDTH), self.px(FULL_HEIGHT)
        initial_x, initial_y = clamp_window_position(self, self.store.settings["x"], self.store.settings["y"], initial_width, initial_height, self.px(20))
        self.store.settings["x"], self.store.settings["y"] = initial_x, initial_y
        self.geometry(f"{initial_width}x{initial_height}+{initial_x}+{initial_y}")
        self.protocol("WM_DELETE_WINDOW", self.request_close)
        self.bind("<Escape>", lambda _e: self.request_close())
        self.bind("<FocusOut>", self.on_focus_out, add="+")
        self.build_ui()
        self.render()
        set_taskbar_presence(self, False if self.store.settings.get("taskbar_mode") else not self.store.settings["topmost"])
        self.after(40, lambda: enable_liquid_glass(self))
        self.after(80, lambda: apply_rounded_region(self))
        self.after(160, self.adapt_to_underlay)
        self.after(1200, self.watch_underlay)
        self.after(250, self.poll_quotes)
        self.after(500, self.refresh_quotes)
        self.after(700, self.poll_connectivity)
        self.after(120, self.poll_hotkeys)
        self.after(300, self.poll_single_instance_signal)
        self.after(800, self.start_tray)
        update_market_calendars(lambda ok: self.quote_queue.put(("calendar", ok)))

    def load_intraday_cache(self) -> None:
        merged: dict[str, dict[float, float]] = {}
        today = datetime.now().date()
        for day in ((today - timedelta(days=1)).isoformat(), today.isoformat()):
            try:
                raw = json.loads(intraday_cache_file(day).read_text(encoding="utf-8"))
                points = raw.get("symbols", {})
                if not isinstance(points, dict):
                    continue
                for symbol, values in points.items():
                    if not isinstance(values, list):
                        continue
                    target = merged.setdefault(str(symbol), {})
                    for item in values[-6000:]:
                        if not isinstance(item, list) or len(item) != 2:
                            continue
                        timestamp, price = float(item[0]), float(item[1])
                        if math.isfinite(timestamp) and math.isfinite(price) and timestamp > 0 and price > 0:
                            target[timestamp] = price
            except (OSError, ValueError, TypeError):
                continue
        cutoff = time.time() - 36 * 60 * 60
        self.intraday_points = {
            symbol: [[timestamp, values[timestamp]] for timestamp in sorted(values) if timestamp >= cutoff][-6000:]
            for symbol, values in merged.items()
        }

    def save_intraday_cache(self) -> None:
        try:
            path = intraday_cache_file(self.intraday_day)
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps({"date": self.intraday_day, "symbols": self.intraday_points}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            temp.replace(path)
            self.last_intraday_save_at = time.time()
        except OSError:
            pass

    def record_intraday_point(self, position: Position) -> None:
        today = datetime.now().date().isoformat()
        if today != self.intraday_day:
            self.save_intraday_cache()
            self.intraday_day = today
            cutoff = time.time() - 36 * 60 * 60
            self.intraday_points = {
                symbol: [point for point in points if point[0] >= cutoff]
                for symbol, points in self.intraday_points.items()
            }
        if not position.price or not market_status(position.symbol)[0]:
            return
        now = time.time()
        points = self.intraday_points.setdefault(position.symbol, [])
        if points and now - points[-1][0] < 2.0:
            points[-1] = [now, float(position.price)]
        else:
            points.append([now, float(position.price)])
            del points[:-6000]
        if now - self.last_intraday_save_at >= 30:
            self.save_intraday_cache()

    def merge_intraday_candles(self, symbol: str, candles: list[dict[str, float]]) -> list[dict[str, float]]:
        local_points = self.intraday_points.get(symbol, [])
        market = market_key_for_symbol(symbol)
        try:
            zone = ZoneInfo(MARKET_CONFIG[market]["timezone"])
        except ZoneInfoNotFoundError:
            zone = timezone.utc
        candle_dates = [datetime.fromtimestamp(float(candle["timestamp"]), zone).date() for candle in candles]
        point_dates = [datetime.fromtimestamp(float(point[0]), zone).date() for point in local_points]
        target_date = max(candle_dates + point_dates, default=None)
        merged = {
            float(candle["timestamp"]): dict(candle)
            for candle in candles
            if not target_date or datetime.fromtimestamp(float(candle["timestamp"]), zone).date() == target_date
        }
        for timestamp, price in local_points:
            if target_date and datetime.fromtimestamp(float(timestamp), zone).date() != target_date:
                continue
            merged[float(timestamp)] = {
                "timestamp": float(timestamp),
                "open": float(price),
                "high": float(price),
                "low": float(price),
                "close": float(price),
            }
        return [merged[key] for key in sorted(merged)][-6000:]

    def px(self, value: int | float) -> int:
        return max(1, round(value * self.ui_scale))

    def apply_dpi(self, dpi: int) -> bool:
        new_scale = max(1.0, dpi / 96.0)
        if abs(new_scale - self.ui_scale) < 0.01:
            return False
        self.ui_scale = new_scale
        try:
            self.tk.call("tk", "scaling", dpi / 72)
        except tk.TclError:
            pass
        self.header.configure(height=self.px(40))
        self.list_container.configure(height=self.px(LIST_VIEWPORT_HEIGHT))
        self.list_canvas.configure(height=self.px(LIST_VIEWPORT_HEIGHT))
        return True

    def build_ui(self) -> None:
        self.header = tk.Frame(self, bg=BG, height=self.px(40), padx=11)
        self.header.pack(fill="x")
        self.header.pack_propagate(False)
        self.brand = tk.Label(self.header, text="浮盈", bg=BG, fg=TEXT, font=("Microsoft YaHei UI", 10, "bold"), cursor="fleur")
        self.brand.pack(side="left")
        self.status_dot = tk.Label(self.header, text="●", bg=BG, fg=MUTED, font=("Arial", 8))
        self.status_dot.pack(side="left", padx=(8, 0))
        self.status_text = tk.Label(self.header, text="等待刷新", bg=BG, fg=MUTED, font=("Microsoft YaHei UI", 7))
        self.status_text.pack(side="left", padx=(3, 0))
        for widget in (self.header, self.brand, self.status_dot, self.status_text):
            self.drag_widgets.append(widget)
            widget.bind("<ButtonPress-1>", self.start_drag)
            widget.bind("<B1-Motion>", self.do_drag)
            widget.bind("<ButtonRelease-1>", self.stop_drag)
            widget.bind("<Button-3>", lambda _e: self.show_settings_dialog())

        self.close_btn = self.icon_button(self.header, "×", self.request_close, "关闭")
        self.close_btn.pack(side="right")
        self.tray_btn = self.icon_button(self.header, "盘", self.hide_to_tray, "最小化到托盘")
        self.tray_btn.pack(side="right", padx=(0, 2))
        self.privacy_btn = self.icon_button(self.header, "隐", self.toggle_privacy, "隐私模式")
        self.privacy_btn.pack(side="right", padx=(0, 2))
        self.taskbar_btn = self.icon_button(self.header, "栏", self.toggle_taskbar_mode, "放到任务栏")
        self.taskbar_btn.pack(side="right", padx=(0, 2))
        self.compact_btn = self.icon_button(self.header, "折", self.toggle_compact, "展开或折叠持仓")
        self.compact_btn.pack(side="right", padx=(0, 2))
        self.pin_btn = self.icon_button(self.header, "置顶", self.toggle_topmost, "保持置顶")
        self.pin_btn.pack(side="right", padx=(0, 2))
        self.lock_btn = self.icon_button(self.header, "锁", self.toggle_lock, "锁定位置")
        self.lock_btn.pack(side="right", padx=(0, 2))

        self.separator = tk.Frame(self, bg=LINE, height=1)
        self.separator.pack(fill="x", padx=10)

        self.hero = tk.Frame(self, bg=PANEL, padx=12, pady=9)
        self.hero.pack(fill="x", padx=8)
        hero_top = tk.Frame(self.hero, bg=PANEL)
        hero_top.pack(fill="x")
        self.focus_btn = tk.Button(hero_top, text="总收益⌄", command=self.cycle_focus, bg=PANEL, fg=MUTED, activebackground=PANEL, activeforeground=TEXT, relief="flat", bd=0, padx=0, font=("Microsoft YaHei UI", 8), cursor="hand2")
        self.focus_btn.pack(side="left")
        self.mode_btn = tk.Button(hero_top, text="金额", command=self.toggle_display, bg=CONTROL, fg=TEXT, activebackground=CONTROL_HOVER, activeforeground=TEXT, relief="flat", bd=0, padx=8, pady=2, font=("Microsoft YaHei UI", 7), cursor="hand2")
        self.mode_btn.pack(side="right")
        self.profit_label = tk.Label(self.hero, text="¥0.00", bg=PANEL, fg=TEXT, font=("Segoe UI", 21, "bold"))
        self.profit_label.pack(anchor="w", pady=(3, 0))
        self.metrics_frame = tk.Frame(self.hero, bg=PANEL)
        self.metrics_frame.pack(fill="x", pady=(3, 0))
        self.metric_titles: list[tk.Label] = []
        self.metric_values: list[tk.Label] = []
        for title in ("市值", "成本", "收益率"):
            metric = tk.Frame(self.metrics_frame, bg=PANEL)
            metric.pack(side="left", fill="x", expand=True)
            title_label = tk.Label(metric, text=title, bg=PANEL, fg=MUTED, font=("Microsoft YaHei UI", 7), anchor="w")
            title_label.pack(anchor="w")
            value_label = tk.Label(metric, text="--", bg=PANEL, fg=TEXT, font=("Segoe UI", 8, "bold"), anchor="w")
            value_label.pack(anchor="w")
            self.metric_titles.append(title_label)
            self.metric_values.append(value_label)
        self.bind_drag_surface(self.hero, {self.focus_btn, self.mode_btn})

        self.list_header = tk.Frame(self, bg=BG, padx=11, pady=7)
        self.list_header.pack(fill="x")
        tk.Label(self.list_header, text="持仓", bg=BG, fg=MUTED, font=("Microsoft YaHei UI", 8, "bold")).pack(side="left")
        self.count_label = tk.Label(self.list_header, text="0", bg=BG, fg=HINT, font=("Segoe UI", 9))
        self.count_label.pack(side="left", padx=(6, 0))
        self.add_btn = tk.Button(self.list_header, text="＋ 添加", command=self.add_position, bg=BG, fg=ACCENT, activebackground=BG, activeforeground=ACCENT_HOVER, relief="flat", bd=0, font=("Microsoft YaHei UI", 8, "bold"), cursor="hand2")
        self.add_btn.pack(side="right")
        self.refresh_btn = tk.Button(self.list_header, text="↻", command=lambda: self.refresh_quotes(force=True), bg=BG, fg=MUTED, activebackground=BG, activeforeground=TEXT, relief="flat", bd=0, font=("Segoe UI Symbol", 10), cursor="hand2")
        self.refresh_btn.pack(side="right", padx=(0, 8))
        self.calendar_btn = tk.Button(self.list_header, text="日历", command=lambda: self.show_insights(tab="calendar"), bg=BG, fg=ACCENT, activebackground=BG, activeforeground=ACCENT_HOVER, relief="flat", bd=0, font=("Microsoft YaHei UI", 8, "bold"), cursor="hand2")
        self.calendar_btn.pack(side="right", padx=(0, 8))

        self.list_container = tk.Frame(self, bg=BG, height=self.px(LIST_VIEWPORT_HEIGHT))
        self.list_container.pack(fill="x")
        self.list_container.pack_propagate(False)
        self.list_canvas = tk.Canvas(self.list_container, bg=BG, height=self.px(LIST_VIEWPORT_HEIGHT), highlightthickness=0, bd=0)
        self.list_scrollbar = tk.Scrollbar(
            self.list_container,
            orient="vertical",
            command=self.list_canvas.yview,
            width=7,
            bg=CONTROL,
            troughcolor=BG,
            activebackground=CONTROL_HOVER,
            relief="flat",
            bd=0,
        )
        self.list_canvas.configure(yscrollcommand=self.list_scrollbar.set)
        self.list_scrollbar.pack(side="right", fill="y", padx=(0, 4))
        self.list_canvas.pack(side="left", fill="both", expand=True)
        self.list_frame = tk.Frame(self.list_canvas, bg=BG)
        self.list_window_id = self.list_canvas.create_window((0, 0), window=self.list_frame, anchor="nw")
        self.list_canvas.bind("<Configure>", self.resize_list_window)
        self.list_frame.bind("<Configure>", self.update_scroll_region)
        self.bind("<MouseWheel>", self.scroll_holdings)

        # The compact summary stays fixed while the right edge can reveal one
        # holding tile for every TASKBAR_HOLDING_WIDTH logical pixels.
        self.taskbar_frame = tk.Frame(self, bg=PANEL, cursor="fleur")
        self.taskbar_summary = tk.Frame(
            self.taskbar_frame,
            bg=PANEL,
            width=self.px(TASKBAR_SUMMARY_WIDTH),
            padx=8,
            pady=3,
            cursor="fleur",
        )
        self.taskbar_summary.pack(side="left", fill="y")
        self.taskbar_summary.pack_propagate(False)
        taskbar_top = tk.Frame(self.taskbar_summary, bg=PANEL, cursor="fleur")
        taskbar_top.pack(fill="x")
        self.taskbar_focus_btn = tk.Button(
            taskbar_top,
            text="总收益⌄",
            command=self.cycle_focus,
            bg=PANEL,
            fg=TEXT,
            activebackground=PANEL_HOVER,
            activeforeground=TEXT,
            relief="flat",
            bd=0,
            padx=0,
            pady=0,
            font=("Microsoft YaHei UI", 8),
            cursor="hand2",
        )
        self.taskbar_focus_btn.pack(side="left")
        self.taskbar_mode_btn = tk.Button(
            taskbar_top,
            text="比例",
            command=self.toggle_display,
            bg=PANEL,
            fg=ACCENT,
            activebackground=PANEL_HOVER,
            activeforeground=TEXT,
            relief="flat",
            bd=0,
            padx=2,
            pady=0,
            font=("Microsoft YaHei UI", 8),
            cursor="hand2",
        )
        self.taskbar_mode_btn.pack(side="right")
        self.taskbar_profit_label = tk.Label(
            self.taskbar_summary,
            text="¥0.00",
            bg=PANEL,
            fg=TEXT,
            font=("Segoe UI", 13, "bold"),
            cursor="fleur",
            anchor="w",
        )
        self.taskbar_profit_label.pack(fill="x")

        self.taskbar_resize_handle = tk.Frame(
            self.taskbar_frame,
            bg=LINE,
            width=self.px(TASKBAR_RESIZE_HANDLE_WIDTH),
            cursor="sb_h_double_arrow",
        )
        self.taskbar_resize_handle.pack(side="right", fill="y")
        self.taskbar_resize_handle.pack_propagate(False)
        self.taskbar_holdings_frame = tk.Frame(self.taskbar_frame, bg=PANEL, cursor="fleur")
        self.taskbar_holdings_frame.pack(side="left", fill="both", expand=True)
        self.taskbar_resize_handle.bind("<ButtonPress-1>", self.start_taskbar_resize)
        self.taskbar_resize_handle.bind("<B1-Motion>", self.do_taskbar_resize)
        self.taskbar_resize_handle.bind("<ButtonRelease-1>", self.stop_taskbar_resize)
        self.taskbar_resize_handle.bind("<Button-3>", self.show_taskbar_menu)
        self.taskbar_resize_handle.bind("<Enter>", lambda _event: self.taskbar_resize_handle.configure(bg=ACCENT))
        self.taskbar_resize_handle.bind("<Leave>", lambda _event: self.taskbar_resize_handle.configure(bg=LINE))

        for widget in (self.taskbar_frame, self.taskbar_summary, taskbar_top, self.taskbar_profit_label, self.taskbar_holdings_frame):
            self.drag_widgets.append(widget)
            widget.bind("<ButtonPress-1>", self.start_drag)
            widget.bind("<B1-Motion>", self.do_drag)
            widget.bind("<ButtonRelease-1>", self.stop_drag)
            widget.bind("<Button-3>", self.show_taskbar_menu)
        for widget in (self.taskbar_focus_btn, self.taskbar_mode_btn):
            widget.bind("<Button-3>", self.show_taskbar_menu)
        for widget in (self.hero, self.profit_label, self.metrics_frame, self.taskbar_frame, self.taskbar_profit_label, self.taskbar_holdings_frame):
            widget.bind("<Enter>", lambda _e: self.set_privacy_reveal(True), add="+")
            widget.bind("<Leave>", lambda _e: self.defer_privacy_hide(), add="+")

    @staticmethod
    def icon_button(parent, text: str, command, tooltip: str) -> tk.Button:
        button = tk.Button(parent, text=text, command=command, bg=BG, fg=MUTED, activebackground=PANEL_HOVER, activeforeground=TEXT, relief="flat", bd=0, padx=5, pady=3, font=("Microsoft YaHei UI", 7), cursor="hand2", takefocus=False)
        button._tooltip_job = None
        button._tooltip_window = None

        def hide_tip(_event=None) -> None:
            if button._tooltip_job:
                try:
                    button.after_cancel(button._tooltip_job)
                except tk.TclError:
                    pass
                button._tooltip_job = None
            tip = button._tooltip_window
            button._tooltip_window = None
            if tip and tip.winfo_exists():
                tip.destroy()

        def show_tip() -> None:
            button._tooltip_job = None
            if not button.winfo_exists() or button._tooltip_window:
                return
            tip = tk.Toplevel(button)
            button._tooltip_window = tip
            tip.overrideredirect(True)
            tip.configure(bg=LINE)
            tip.attributes("-topmost", True)
            tk.Label(tip, text=tooltip, bg=BG, fg=TEXT, padx=7, pady=4, font=("Microsoft YaHei UI", 7)).pack(padx=1, pady=1)
            tip.update_idletasks()
            x = button.winfo_rootx() + button.winfo_width() // 2 - tip.winfo_width() // 2
            y = button.winfo_rooty() + button.winfo_height() + 5
            tip.geometry(f"+{x}+{y}")
            apply_rounded_region(tip, 7)

        def schedule_tip(_event=None) -> None:
            hide_tip()
            button._tooltip_job = button.after(480, show_tip)

        button.bind("<Enter>", schedule_tip, add="+")
        button.bind("<Leave>", hide_tip, add="+")
        button.bind("<ButtonPress-1>", hide_tip, add="+")
        return button

    def bind_drag_surface(self, root: tk.Widget, excluded: set[tk.Widget] | None = None) -> None:
        """Make a visual card draggable while preserving its real buttons."""
        excluded = excluded or set()

        def walk(widget: tk.Widget):
            if widget not in excluded and not isinstance(widget, tk.Button):
                if widget not in self.drag_widgets:
                    self.drag_widgets.append(widget)
                try:
                    widget.configure(cursor="fleur")
                except tk.TclError:
                    pass
                widget.bind("<ButtonPress-1>", self.start_drag, add="+")
                widget.bind("<B1-Motion>", self.do_drag, add="+")
                widget.bind("<ButtonRelease-1>", self.stop_drag, add="+")
            for child in widget.winfo_children():
                walk(child)

        walk(root)

    def resize_list_window(self, event) -> None:
        self.list_canvas.itemconfigure(self.list_window_id, width=event.width)

    def update_scroll_region(self, _event=None) -> None:
        self.list_canvas.configure(scrollregion=self.list_canvas.bbox("all"))

    def scroll_holdings(self, event) -> None:
        if self.store.settings["compact"] or self.store.settings.get("taskbar_mode"):
            return
        x, y = self.winfo_pointerx(), self.winfo_pointery()
        left, top = self.list_canvas.winfo_rootx(), self.list_canvas.winfo_rooty()
        if left <= x <= left + self.list_canvas.winfo_width() and top <= y <= top + self.list_canvas.winfo_height():
            self.list_canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def adapt_to_underlay(self, sampled_color: tuple[int, int, int] | None = None) -> None:
        """Tint the glass from the median color underneath the current position."""
        auto_theme = bool(self.store.settings.get("auto_theme", True))
        base = (sampled_color or sample_underlay_color(self)) if auto_theme else hex_to_rgb(self.store.settings.get("theme_color", "#DAE8F0"))
        if base is None:
            return
        if auto_theme:
            self.last_underlay_color = base
        self.underlay_candidate = None
        self.underlay_candidate_count = 0
        luminance = base[0] * 0.299 + base[1] * 0.587 + base[2] * 0.114
        if luminance < 135:
            new_bg = blend_rgb(base, (255, 255, 255), 0.08)
            new_panel = blend_rgb(base, (255, 255, 255), 0.15)
            new_hover = blend_rgb(base, (255, 255, 255), 0.23)
            new_control = blend_rgb(base, (255, 255, 255), 0.20)
            new_control_hover = blend_rgb(base, (255, 255, 255), 0.29)
            new_text, new_muted, new_hint = "#F5F8FA", "#CDD7DE", "#AAB8C2"
            new_line = blend_rgb(base, (255, 255, 255), 0.38)
        else:
            new_bg = blend_rgb(base, (255, 255, 255), 0.18)
            new_panel = blend_rgb(base, (255, 255, 255), 0.32)
            new_hover = blend_rgb(base, (255, 255, 255), 0.43)
            new_control = blend_rgb(base, (255, 255, 255), 0.38)
            new_control_hover = blend_rgb(base, (255, 255, 255), 0.50)
            new_text, new_muted, new_hint = "#18232D", "#586976", "#758691"
            new_line = blend_rgb(base, (255, 255, 255), 0.68)
        self.apply_palette(
            new_bg,
            new_panel,
            new_hover,
            new_text,
            new_muted,
            new_hint,
            new_line,
            new_control,
            new_control_hover,
        )

    @staticmethod
    def color_distance(first: tuple[int, int, int], second: tuple[int, int, int]) -> float:
        return sum((first[index] - second[index]) ** 2 for index in range(3)) ** 0.5

    def watch_underlay(self) -> None:
        """Follow stationary background changes without causing theme flicker."""
        try:
            if not self.store.settings.get("auto_theme", True):
                return
            if self.hidden_to_tray or not self.winfo_ismapped() or self.drag_origin or self.compact_animating:
                return
            sampled = sample_underlay_color(self)
            if sampled is None:
                return
            if self.last_underlay_color is None:
                self.adapt_to_underlay(sampled)
                return
            # Ignore tiny DWM/acrylic noise. A new color must be observed twice
            # before it becomes the theme, preventing transient windows or a
            # passing cursor from making the glass flash between palettes.
            if self.color_distance(sampled, self.last_underlay_color) < 24:
                self.underlay_candidate = None
                self.underlay_candidate_count = 0
                return
            if self.underlay_candidate and self.color_distance(sampled, self.underlay_candidate) < 18:
                self.underlay_candidate_count += 1
                self.underlay_candidate = tuple(
                    round((self.underlay_candidate[index] + sampled[index]) / 2) for index in range(3)
                )
            else:
                self.underlay_candidate = sampled
                self.underlay_candidate_count = 1
            if self.underlay_candidate_count >= 2:
                self.adapt_to_underlay(self.underlay_candidate)
        finally:
            self.after(1200, self.watch_underlay)

    def apply_palette(self, new_bg, new_panel, new_hover, new_text, new_muted, new_hint, new_line, new_control, new_control_hover) -> None:
        global BG, PANEL, PANEL_HOVER, TEXT, MUTED, HINT, LINE, CONTROL, CONTROL_HOVER
        replacements = {
            BG.upper(): new_bg,
            PANEL.upper(): new_panel,
            PANEL_HOVER.upper(): new_hover,
            TEXT.upper(): new_text,
            MUTED.upper(): new_muted,
            HINT.upper(): new_hint,
            LINE.upper(): new_line,
            CONTROL.upper(): new_control,
            CONTROL_HOVER.upper(): new_control_hover,
        }

        def walk(widget):
            yield widget
            for child in widget.winfo_children():
                yield from walk(child)

        for widget in walk(self):
            options = widget.keys()
            for option in ("background", "activebackground", "foreground", "activeforeground", "troughcolor", "insertbackground"):
                if option not in options:
                    continue
                try:
                    current = str(widget.cget(option)).upper()
                    if current in replacements:
                        widget.configure(**{option: replacements[current]})
                except tk.TclError:
                    pass
        BG, PANEL, PANEL_HOVER = new_bg, new_panel, new_hover
        TEXT, MUTED, HINT, LINE = new_text, new_muted, new_hint, new_line
        CONTROL, CONTROL_HOVER = new_control, new_control_hover
        if self.insights_window and self.insights_window.winfo_exists():
            self.insights_window.apply_theme()
        # Palette adaptation already updates every existing widget above. Only
        # refresh text and semantic colors; a full render remaps the native
        # window and makes unrelated desktop windows visibly flash.
        self.refresh_values()

    def start_drag(self, event) -> None:
        if self.store.settings["locked"] and not self.store.settings.get("taskbar_mode"):
            return
        self.drag_origin = (event.x_root, event.y_root, self.winfo_x(), self.winfo_y())

    def do_drag(self, event) -> None:
        taskbar_mode = self.store.settings.get("taskbar_mode", False)
        if not self.drag_origin or (self.store.settings["locked"] and not taskbar_mode):
            return
        sx, sy, wx, wy = self.drag_origin
        next_x, next_y = wx + event.x_root - sx, wy + event.y_root - sy
        if taskbar_mode:
            taskbars = enumerate_taskbars()
            info = next(
                (item for item in taskbars if item.monitor_rect[0] <= event.x_root < item.monitor_rect[2] and item.monitor_rect[1] <= event.y_root < item.monitor_rect[3]),
                get_taskbar_info(self, self.store.settings.get("taskbar_device", "")),
            )
            if info:
                self.store.settings["taskbar_device"] = info.device
                left, top, right, bottom = info.rect
                if info.edge in ("top", "bottom"):
                    next_x = max(left, min(next_x, right - self.winfo_width()))
                    if info.auto_hidden:
                        next_y = top - self.winfo_height() if info.edge == "bottom" else bottom
                    else:
                        next_y = top + max(0, (bottom - top - self.winfo_height()) // 2)
                else:
                    if info.auto_hidden:
                        next_x = right if info.edge == "left" else left - self.winfo_width()
                    else:
                        next_x = left + max(0, (right - left - self.winfo_width()) // 2)
                    next_y = max(top, min(next_y, bottom - self.winfo_height()))
        self.geometry(f"+{next_x}+{next_y}")

    def stop_drag(self, _event) -> None:
        self.drag_origin = None
        if self.store.settings.get("taskbar_mode"):
            self.save_taskbar_offset()
            self.position_on_taskbar()
        else:
            self.store.settings["x"] = self.winfo_x()
            self.store.settings["y"] = self.winfo_y()
            center_x = self.winfo_x() + self.winfo_width() // 2
            center_y = self.winfo_y() + self.winfo_height() // 2
            if self.apply_dpi(get_dpi_for_point(center_x, center_y)):
                self.render()
        self.store.save()
        self.after(40, self.adapt_to_underlay)

    def start_taskbar_resize(self, event) -> None:
        if not self.store.settings.get("taskbar_mode") or self.taskbar_vertical:
            return
        self.taskbar_resize_origin = (event.x_root, self.winfo_width(), self.winfo_x())
        clear_window_region(self)

    def do_taskbar_resize(self, event) -> None:
        if not self.taskbar_resize_origin or not self.store.settings.get("taskbar_mode") or self.taskbar_vertical:
            return
        start_x, start_width, window_x = self.taskbar_resize_origin
        info = get_taskbar_info(self, self.store.settings.get("taskbar_device", ""))
        available_right = info.rect[2] if info else self.winfo_screenwidth()
        content_width = self.px(TASKBAR_WIDGET_WIDTH + len(self.store.positions) * TASKBAR_HOLDING_WIDTH)
        maximum = max(self.px(TASKBAR_WIDGET_WIDTH), min(content_width, available_right - window_x))
        width = max(self.px(TASKBAR_WIDGET_WIDTH), min(start_width + event.x_root - start_x, maximum))
        self.store.settings["taskbar_width"] = round(width / self.ui_scale)
        self.geometry(f"{width}x{self.winfo_height()}+{window_x}+{self.winfo_y()}")
        self.render_taskbar_holdings(width)

    def stop_taskbar_resize(self, _event) -> None:
        if not self.taskbar_resize_origin:
            return
        self.taskbar_resize_origin = None
        self.store.save()
        self.after(20, lambda: apply_rounded_region(self, self.px(10)))
        self.after(40, self.adapt_to_underlay)

    def save_taskbar_offset(self) -> None:
        info = get_taskbar_info(self, self.store.settings.get("taskbar_device", ""))
        if not info:
            return
        left, top, right, bottom = info.rect
        self.store.settings["taskbar_device"] = info.device
        self.store.settings["taskbar_offset"] = self.winfo_x() - left if info.edge in ("top", "bottom") else self.winfo_y() - top

    def toggle_taskbar_mode(self) -> None:
        entering = not self.store.settings.get("taskbar_mode", False)
        desktop_geometry = None
        desktop_position = None
        if entering:
            self.store.settings["desktop_x"] = self.winfo_x()
            self.store.settings["desktop_y"] = self.winfo_y()
            info = get_taskbar_info(self)
            if info:
                self.store.settings["taskbar_device"] = info.device
                self.apply_dpi(info.dpi)
            self.store.settings["taskbar_mode"] = True
        else:
            self.store.settings["taskbar_mode"] = False
            clear_window_region(self)
            x = int(self.store.settings.get("desktop_x", 80))
            y = int(self.store.settings.get("desktop_y", 80))
            self.apply_dpi(get_dpi_for_point(x, y))
            height = self.px(COMPACT_HEIGHT if self.store.settings["compact"] else FULL_HEIGHT)
            x, y = clamp_window_position(self, x, y, self.px(WINDOW_WIDTH), height, self.px(20))
            self.store.settings["x"], self.store.settings["y"] = x, y
            desktop_geometry = f"{self.px(WINDOW_WIDTH)}x{height}+{x}+{y}"
            desktop_position = (x, y)
        self.store.save()
        self.render()
        if desktop_geometry and desktop_position:
            self.store.settings["x"], self.store.settings["y"] = desktop_position
            self.store.save()
            self.geometry(desktop_geometry)
            # Taskbar membership is rebuilt by briefly remapping the native
            # window; re-assert the saved desktop position after that remap.
            self.after(70, lambda value=desktop_geometry: self.restore_desktop_window(value))
            self.after(170, lambda value=desktop_geometry: self.restore_desktop_window(value))
        self.after(110 if not entering else 40, self.adapt_to_underlay)

    def restore_desktop_window(self, geometry: str) -> None:
        if self.store.settings.get("taskbar_mode"):
            return
        self.geometry(geometry)
        self.update_idletasks()
        apply_rounded_region(self, self.px(14))
        enable_liquid_glass(self)

    def show_taskbar_menu(self, _event=None) -> None:
        self.close_taskbar_popup()
        popup = tk.Toplevel(self)
        self.taskbar_popup = popup
        popup.overrideredirect(True)
        popup.configure(bg=BG)
        popup.attributes("-topmost", True)
        popup.attributes("-alpha", 0.94)

        screen_left = ctypes.windll.user32.GetSystemMetrics(76) if os.name == "nt" else 0
        screen_top = ctypes.windll.user32.GetSystemMetrics(77) if os.name == "nt" else 0
        screen_width = ctypes.windll.user32.GetSystemMetrics(78) if os.name == "nt" else self.winfo_screenwidth()
        screen_height = ctypes.windll.user32.GetSystemMetrics(79) if os.name == "nt" else self.winfo_screenheight()
        screen_right, screen_bottom = screen_left + screen_width, screen_top + screen_height
        popup_width, popup_height = self.px(TASKBAR_POPUP_WIDTH), self.px(TASKBAR_POPUP_HEIGHT)
        info = get_taskbar_info(self, self.store.settings.get("taskbar_device", ""))
        x = self.winfo_x() + (self.winfo_width() - popup_width) // 2
        y = self.winfo_y() - popup_height - self.px(7)
        if info:
            if info.edge == "top":
                y = self.winfo_y() + self.winfo_height() + self.px(7)
            elif info.edge == "left":
                x, y = self.winfo_x() + self.winfo_width() + self.px(7), self.winfo_y()
            elif info.edge == "right":
                x, y = self.winfo_x() - popup_width - self.px(7), self.winfo_y()
        x = max(screen_left + 4, min(x, screen_right - popup_width - 4))
        y = max(screen_top + 4, min(y, screen_bottom - popup_height - 4))
        popup.geometry(f"{popup_width}x{popup_height}+{x}+{y}")

        panel = tk.Frame(popup, bg=PANEL, padx=5, pady=5)
        panel.pack(fill="both", expand=True)

        def add_action(label: str, command, fg: str = TEXT) -> None:
            button = tk.Button(
                panel,
                text=label,
                command=lambda: self.run_taskbar_popup_action(command),
                bg=PANEL,
                fg=fg,
                activebackground=PANEL_HOVER,
                activeforeground=fg,
                relief="flat",
                bd=0,
                anchor="w",
                padx=10,
                pady=5,
                font=("Microsoft YaHei UI", 8),
                cursor="hand2",
                takefocus=False,
            )
            button.pack(fill="x")

        add_action("返回完整组件", self.toggle_taskbar_mode)
        add_action("收益日历与K线", lambda: self.show_insights(tab="calendar"))
        add_action("刷新行情", lambda: self.refresh_quotes(force=True))
        tk.Frame(panel, bg=LINE, height=1).pack(fill="x", padx=8, pady=1)
        add_action("退出", self.close_app, PROFIT)

        popup.update_idletasks()
        enable_liquid_glass(popup)
        apply_rounded_region(popup, self.px(12))
        keep_window_above_taskbar(popup)
        popup.focus_force()
        popup.bind("<FocusOut>", lambda _e: popup.after(80, self.close_taskbar_popup))

    def run_taskbar_popup_action(self, command) -> None:
        self.close_taskbar_popup()
        command()

    def close_taskbar_popup(self) -> None:
        popup = self.taskbar_popup
        self.taskbar_popup = None
        if popup and popup.winfo_exists():
            try:
                popup.destroy()
            except tk.TclError:
                pass

    def privacy_active(self) -> bool:
        return bool(self.store.settings.get("privacy_mode")) and not self.privacy_reveal

    def toggle_privacy(self) -> None:
        self.store.settings["privacy_mode"] = not self.store.settings.get("privacy_mode", False)
        self.privacy_reveal = False
        self.store.save()
        self.refresh_values()
        if self.tray_icon:
            try:
                self.tray_icon.update_menu()
            except Exception:
                pass

    def set_privacy_reveal(self, reveal: bool) -> None:
        if not self.store.settings.get("privacy_mode") or not self.store.settings.get("privacy_hover", True):
            return
        if self.privacy_hover_job:
            try:
                self.after_cancel(self.privacy_hover_job)
            except tk.TclError:
                pass
            self.privacy_hover_job = None
        if self.privacy_reveal != reveal:
            self.privacy_reveal = reveal
            self.refresh_values()

    def defer_privacy_hide(self) -> None:
        if self.privacy_hover_job:
            try:
                self.after_cancel(self.privacy_hover_job)
            except tk.TclError:
                pass
        self.privacy_hover_job = self.after(120, self._privacy_hide_if_outside)

    def _privacy_hide_if_outside(self) -> None:
        self.privacy_hover_job = None
        x, y = self.winfo_pointerx(), self.winfo_pointery()
        left, top = self.winfo_rootx(), self.winfo_rooty()
        inside = left <= x < left + self.winfo_width() and top <= y < top + self.winfo_height()
        if not inside:
            self.set_privacy_reveal(False)

    def hide_to_tray(self) -> None:
        self.close_taskbar_popup()
        self.hidden_to_tray = True
        self.withdraw()

    def show_from_tray(self) -> None:
        self.hidden_to_tray = False
        self.deiconify()
        self.render()
        self.lift()
        if self.store.settings.get("taskbar_mode"):
            self.after(30, self.maintain_taskbar_z_order)

    def toggle_pause(self) -> None:
        self.store.settings["paused"] = not self.store.settings.get("paused", False)
        self.store.save()
        if self.store.settings["paused"]:
            if self.after_id:
                try:
                    self.after_cancel(self.after_id)
                except tk.TclError:
                    pass
                self.after_id = None
            self.set_status("行情已暂停", MUTED)
        else:
            self.refresh_quotes(force=True)
        if self.tray_icon:
            try:
                self.tray_icon.update_menu()
            except Exception:
                pass

    def toggle_autostart(self) -> None:
        enabled = not autostart_enabled()
        if set_autostart(enabled):
            self.store.settings["autostart"] = enabled
            self.store.save()
        else:
            messagebox.showwarning("开机启动", "无法修改 Windows 开机启动设置。", parent=self)
        if self.tray_icon:
            try:
                self.tray_icon.update_menu()
            except Exception:
                pass

    def start_tray(self) -> None:
        if self.tray_icon or pystray is None or Image is None or ImageDraw is None:
            return
        icon_image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        draw = ImageDraw.Draw(icon_image)
        draw.rounded_rectangle((5, 5, 59, 59), radius=15, fill=(10, 132, 255, 235))
        draw.line((16, 43, 27, 31, 36, 37, 49, 20), fill="white", width=6, joint="curve")

        def ui(callback):
            return lambda *_args: self.quote_queue.put(("ui", callback))

        menu = pystray.Menu(
            pystray.MenuItem("显示完整组件", ui(self._tray_show_full), default=True),
            pystray.MenuItem("任务栏模式", ui(self._tray_show_taskbar)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("隐私模式", ui(self.toggle_privacy), checked=lambda _item: bool(self.store.settings.get("privacy_mode"))),
            pystray.MenuItem("暂停行情刷新", ui(self.toggle_pause), checked=lambda _item: bool(self.store.settings.get("paused"))),
            pystray.MenuItem("开机自动启动", ui(self.toggle_autostart), checked=lambda _item: autostart_enabled()),
            pystray.MenuItem("设置", ui(self.show_settings_dialog)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", ui(self.close_app)),
        )
        self.tray_icon = pystray.Icon("StockDeskWidget", icon_image, f"{APP_NAME} {APP_VERSION}", menu)
        threading.Thread(target=self.tray_icon.run, daemon=True).start()

    def _tray_show_full(self) -> None:
        if self.store.settings.get("taskbar_mode"):
            self.toggle_taskbar_mode()
        self.show_from_tray()

    def _tray_show_taskbar(self) -> None:
        # Do not render the restored desktop mode first. Its delayed native
        # remap can overwrite the taskbar geometry applied immediately after.
        self.hidden_to_tray = False
        self.deiconify()
        if not self.store.settings.get("taskbar_mode"):
            self.toggle_taskbar_mode()
        else:
            self.render()
        self.lift()
        self.stabilize_taskbar_window()
        for delay in (55, 150, 320):
            self.after(delay, self.stabilize_taskbar_window)

    def stabilize_taskbar_window(self) -> None:
        """Reassert geometry after Explorer/Tk finishes remapping a tray window."""
        if not self.store.settings.get("taskbar_mode") or self.hidden_to_tray:
            return
        self.update_idletasks()
        self.position_on_taskbar()
        self.attributes("-topmost", True)
        keep_window_above_taskbar(self)
        apply_rounded_region(self, self.px(10))

    def poll_connectivity(self) -> None:
        online = is_network_available()
        if online and not self.online_state and not self.store.settings.get("paused"):
            self.set_status("网络已恢复", LOSS)
            self.refresh_quotes(force=True)
        elif not online and self.online_state:
            self.set_status("网络已断开", WARNING)
        self.online_state = online
        self.after(5000, self.poll_connectivity)

    def poll_hotkeys(self) -> None:
        if os.name == "nt":
            try:
                user32 = ctypes.windll.user32
                ctrl = bool(user32.GetAsyncKeyState(0x11) & 0x8000)
                shift = bool(user32.GetAsyncKeyState(0x10) & 0x8000)
                h_down = ctrl and shift and bool(user32.GetAsyncKeyState(ord("H")) & 0x8000)
                space_down = ctrl and shift and bool(user32.GetAsyncKeyState(0x20) & 0x8000)
                if h_down and not self.hotkey_privacy_down:
                    self.toggle_privacy()
                if space_down and not self.hotkey_hide_down:
                    self.show_from_tray() if self.hidden_to_tray else self.hide_to_tray()
                self.hotkey_privacy_down = h_down
                self.hotkey_hide_down = space_down
            except (AttributeError, OSError, ctypes.ArgumentError, tk.TclError):
                pass
        self.after(120, self.poll_hotkeys)

    def poll_single_instance_signal(self) -> None:
        """Restore the existing widget when its EXE is launched a second time."""
        if os.name == "nt" and INSTANCE_SHOW_EVENT_HANDLE:
            try:
                kernel32 = ctypes.windll.kernel32
                if kernel32.WaitForSingleObject(ctypes.c_void_p(INSTANCE_SHOW_EVENT_HANDLE), 0) == 0:
                    kernel32.ResetEvent(ctypes.c_void_p(INSTANCE_SHOW_EVENT_HANDLE))
                    self.show_from_tray()
                    self.lift()
                    if not self.store.settings.get("taskbar_mode"):
                        self.attributes("-topmost", True)
                        self.after(120, lambda: self.attributes("-topmost", self.store.settings["topmost"]))
            except (AttributeError, OSError, ctypes.ArgumentError, tk.TclError):
                pass
        self.after(500, self.poll_single_instance_signal)

    def show_settings_dialog(self) -> None:
        if self.settings_window and self.settings_window.winfo_exists():
            self.settings_window.lift()
            return
        window = tk.Toplevel(self)
        self.settings_window = window
        window.title("浮盈设置")
        window.configure(bg=BG)
        window.resizable(False, False)
        window.transient(self)
        window.attributes("-topmost", True)
        body = tk.Frame(window, bg=PANEL, padx=18, pady=15)
        body.pack(fill="both", expand=True, padx=1, pady=1)
        tk.Label(body, text="组件设置", bg=PANEL, fg=TEXT, font=("Microsoft YaHei UI", 12, "bold")).pack(anchor="w", pady=(0, 9))
        original_theme = {
            "auto_theme": bool(self.store.settings.get("auto_theme", True)),
            "theme_color": str(self.store.settings.get("theme_color", "#DAE8F0")),
            "theme_opacity": int(self.store.settings.get("theme_opacity", 74)),
        }
        variables = {
            "privacy": tk.BooleanVar(value=self.store.settings.get("privacy_mode", False)),
            "hover": tk.BooleanVar(value=self.store.settings.get("privacy_hover", True)),
            "paused": tk.BooleanVar(value=self.store.settings.get("paused", False)),
            "autostart": tk.BooleanVar(value=autostart_enabled()),
            "tray": tk.BooleanVar(value=self.store.settings.get("minimize_to_tray", True)),
            "auto_theme": tk.BooleanVar(value=original_theme["auto_theme"]),
            "opacity": tk.IntVar(value=original_theme["theme_opacity"]),
        }

        theme_panel = tk.Frame(body, bg=CONTROL, padx=10, pady=9)
        theme_panel.pack(fill="x", pady=(0, 9))
        tk.Label(theme_panel, text="外观", bg=CONTROL, fg=TEXT, font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w")
        color_row = tk.Frame(theme_panel, bg=CONTROL)
        color_row.pack(fill="x", pady=(7, 4))
        tk.Label(color_row, text="自定义主题色", bg=CONTROL, fg=TEXT, font=("Microsoft YaHei UI", 8)).pack(side="left")
        color_value = tk.StringVar(value=original_theme["theme_color"].upper())

        def preview_theme() -> None:
            self.store.settings["auto_theme"] = variables["auto_theme"].get()
            self.store.settings["theme_color"] = color_value.get()
            color_button.configure(state="disabled" if variables["auto_theme"].get() else "normal")
            if variables["auto_theme"].get():
                self.last_underlay_color = None
            self.adapt_to_underlay()

        def choose_theme_color() -> None:
            _rgb, selected = colorchooser.askcolor(color=color_value.get(), title="选择组件主题色", parent=window)
            if not selected:
                return
            color_value.set(selected.upper())
            color_button.configure(
                bg=selected,
                activebackground=selected,
                fg="#FFFFFF" if sum(hex_to_rgb(selected)) < 360 else "#18232D",
            )
            preview_theme()

        color_button = tk.Button(
            color_row,
            textvariable=color_value,
            command=choose_theme_color,
            bg=color_value.get(),
            fg="#FFFFFF" if sum(hex_to_rgb(color_value.get())) < 360 else "#18232D",
            activebackground=color_value.get(),
            relief="flat",
            bd=0,
            padx=10,
            pady=3,
            font=("Segoe UI", 8, "bold"),
            cursor="hand2",
        )
        color_button.pack(side="right")
        auto_theme_check = tk.Checkbutton(
            theme_panel,
            text="根据组件下方背景自动改变主题色",
            variable=variables["auto_theme"],
            command=preview_theme,
            bg=CONTROL,
            fg=TEXT,
            activebackground=CONTROL,
            activeforeground=TEXT,
            selectcolor=PANEL,
            font=("Microsoft YaHei UI", 8),
            anchor="w",
            bd=0,
        )
        auto_theme_check.pack(fill="x", pady=(2, 7))
        opacity_row = tk.Frame(theme_panel, bg=CONTROL)
        opacity_row.pack(fill="x")
        opacity_text = tk.StringVar(value=f"透明度 {variables['opacity'].get()}%")
        tk.Label(opacity_row, textvariable=opacity_text, bg=CONTROL, fg=TEXT, font=("Microsoft YaHei UI", 8), width=12, anchor="w").pack(side="left")

        def preview_opacity(value) -> None:
            opacity = max(40, min(95, round(float(value))))
            opacity_text.set(f"透明度 {opacity}%")
            self.attributes("-alpha", opacity / 100)

        opacity_scale = tk.Scale(
            opacity_row,
            from_=40,
            to=95,
            orient="horizontal",
            variable=variables["opacity"],
            command=preview_opacity,
            showvalue=False,
            resolution=1,
            bg=CONTROL,
            fg=TEXT,
            activebackground=ACCENT,
            troughcolor=PANEL,
            highlightthickness=0,
            bd=0,
            length=190,
        )
        opacity_scale.pack(side="right", fill="x", expand=True)
        color_button.configure(state="disabled" if variables["auto_theme"].get() else "normal")
        rows = (
            ("隐私模式（金额显示为 ••••）", "privacy"),
            ("鼠标移入时显示具体金额", "hover"),
            ("暂停行情刷新", "paused"),
            ("Windows 开机自动启动", "autostart"),
            ("关闭时最小化到系统托盘", "tray"),
        )
        for label, key in rows:
            tk.Checkbutton(body, text=label, variable=variables[key], bg=PANEL, fg=TEXT, activebackground=PANEL, activeforeground=TEXT, selectcolor=CONTROL, font=("Microsoft YaHei UI", 9), anchor="w", bd=0).pack(fill="x", pady=3)
        backup_count = len(list(self.store.backup_dir.glob("data-*.json")))
        cache_time = "尚未缓存"
        calendar_file = market_calendar_cache_file()
        if calendar_file.exists():
            cache_time = datetime.fromtimestamp(calendar_file.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        tk.Label(body, text=f"日历缓存：{cache_time}  ·  持仓备份：{backup_count}/5", bg=PANEL, fg=MUTED, font=("Microsoft YaHei UI", 7)).pack(anchor="w", pady=(10, 7))
        tk.Label(body, text="快捷键：Ctrl+Shift+H 隐私模式  ·  Ctrl+Shift+空格 隐藏/恢复", bg=PANEL, fg=MUTED, font=("Microsoft YaHei UI", 7), wraplength=310, justify="left").pack(anchor="w")

        about_panel = tk.Frame(body, bg=CONTROL, padx=10, pady=8)
        about_panel.pack(fill="x", pady=(11, 0))
        tk.Label(about_panel, text="关于", bg=CONTROL, fg=TEXT, font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w")
        tk.Label(
            about_panel,
            text=f"开发者  {APP_AUTHOR}    ·    联系邮箱  {APP_CONTACT}",
            bg=CONTROL,
            fg=MUTED,
            font=("Microsoft YaHei UI", 8),
        ).pack(anchor="w", pady=(5, 0))

        def save_settings() -> None:
            previous_paused = bool(self.store.settings.get("paused"))
            self.store.settings.update({
                "privacy_mode": variables["privacy"].get(),
                "privacy_hover": variables["hover"].get(),
                "paused": variables["paused"].get(),
                "minimize_to_tray": variables["tray"].get(),
                "auto_theme": variables["auto_theme"].get(),
                "theme_color": color_value.get(),
                "theme_opacity": variables["opacity"].get(),
            })
            set_autostart(variables["autostart"].get())
            self.store.settings["autostart"] = autostart_enabled()
            self.privacy_reveal = False
            self.attributes("-alpha", self.store.settings["theme_opacity"] / 100)
            self.store.save()
            window.destroy()
            self.last_underlay_color = None
            self.adapt_to_underlay()
            self.refresh_values()
            if self.store.settings["paused"]:
                self.set_status("行情已暂停", MUTED)
            elif previous_paused:
                self.refresh_quotes(force=True)

        def cancel_settings() -> None:
            self.store.settings.update(original_theme)
            self.attributes("-alpha", original_theme["theme_opacity"] / 100)
            self.last_underlay_color = None
            self.adapt_to_underlay()
            window.destroy()

        actions = tk.Frame(body, bg=PANEL)
        actions.pack(fill="x", pady=(13, 0))
        tk.Button(actions, text="取消", command=cancel_settings, bg=CONTROL, fg=TEXT, relief="flat", bd=0, padx=14, pady=6).pack(side="right")
        tk.Button(actions, text="保存", command=save_settings, bg=ACCENT, fg="white", activebackground=ACCENT_HOVER, activeforeground="white", relief="flat", bd=0, padx=16, pady=6).pack(side="right", padx=(0, 7))
        window.protocol("WM_DELETE_WINDOW", cancel_settings)
        window.update_idletasks()
        x = self.winfo_x() + (self.winfo_width() - window.winfo_width()) // 2
        y = self.winfo_y() + self.px(30)
        window.geometry(f"+{x}+{y}")
        enable_liquid_glass(window)
        apply_rounded_region(window, self.px(12))

    def on_focus_out(self, _event=None) -> None:
        if self.store.settings.get("taskbar_mode"):
            self.after(10, self.maintain_taskbar_z_order)

    def maintain_taskbar_z_order(self) -> None:
        if self.taskbar_watchdog_id:
            try:
                self.after_cancel(self.taskbar_watchdog_id)
            except tk.TclError:
                pass
            self.taskbar_watchdog_id = None
        if not self.store.settings.get("taskbar_mode"):
            return
        if self.hidden_to_tray or not self.winfo_ismapped():
            self.taskbar_watchdog_id = self.after(250, self.maintain_taskbar_z_order)
            return
        # Explorer can raise its own topmost taskbar after a click. Only touch
        # z-order when the widget is actually covered; repeatedly raising an
        # already-visible topmost window causes other desktop windows to flash.
        if not window_visible_at_center(self):
            if not bool(self.attributes("-topmost")):
                self.attributes("-topmost", True)
            keep_window_above_taskbar(self)
        self.taskbar_watchdog_id = self.after(250, self.maintain_taskbar_z_order)

    def toggle_topmost(self) -> None:
        value = not self.store.settings["topmost"]
        self.store.settings["topmost"] = value
        self.attributes("-topmost", value)
        self.store.save()
        self.render_controls()
        set_taskbar_presence(self, not value)

    def toggle_lock(self) -> None:
        self.store.settings["locked"] = not self.store.settings["locked"]
        self.store.save()
        self.render_controls()

    def toggle_compact(self) -> None:
        if self.store.settings.get("taskbar_mode"):
            return
        collapsing = not self.store.settings["compact"]
        self.store.settings["compact"] = collapsing
        self.render_controls()

        # Keep the same native window alive. Re-running render() changes the
        # taskbar style by hiding/re-showing the window, which is the source of
        # the visible flash during every expand/collapse.
        expected_ids = {p.id for p in self.store.positions}
        if not collapsing:
            if set(self.row_widgets) != expected_ids:
                for child in self.list_frame.winfo_children():
                    child.destroy()
                self.row_widgets = {}
                self.render_list()
            self.list_header.pack(fill="x")
            self.list_container.pack(fill="x")

        target_height = self.px(COMPACT_HEIGHT if collapsing else FULL_HEIGHT)
        target_x, target_y = clamp_window_position(self, self.winfo_x(), self.winfo_y(), self.px(WINDOW_WIDTH), target_height, self.px(20))
        if collapsing:
            self.list_header.pack_forget()
            self.list_container.pack_forget()
        else:
            self.list_canvas.yview_moveto(0)
        # Acrylic can expose an uncomposited black strip while a transparent
        # window is live-resized. Commit layout and size in one WM_SIZE update
        # instead of stretching through intermediate heights.
        self.configure(bg=BG)
        target_geometry = f"{self.px(WINDOW_WIDTH)}x{target_height}+{target_x}+{target_y}"
        resize_layered_window(self, target_geometry, self.store.settings.get("theme_opacity", 74) / 100)
        self.store.settings["x"] = target_x
        self.store.settings["y"] = target_y
        self.after(140, self.store.save)
        # Let Tk submit layout + WM_SIZE together, then refresh the native
        # material after the first resized frame. Keeping DWM calls outside the
        # click handler makes the button react immediately.
        self.after(20, self.refresh_window_material)
        self.after(75, self.refresh_window_material)

    def refresh_window_material(self) -> None:
        if not self.winfo_exists():
            return
        enable_liquid_glass(self)
        apply_rounded_region(self, self.px(14))

    def toggle_display(self) -> None:
        self.store.settings["display"] = "percent" if self.store.settings["display"] == "amount" else "amount"
        self.store.save()
        self.refresh_values()

    def cycle_focus(self) -> None:
        ids = ["total"] + [p.id for p in self.store.positions]
        current = self.store.settings.get("focus_id", "total")
        try:
            next_index = (ids.index(current) + 1) % len(ids)
        except ValueError:
            next_index = 0
        self.store.settings["focus_id"] = ids[next_index]
        self.store.save()
        self.refresh_values()

    def add_position(self) -> None:
        dialog = PositionDialog(self)
        self.wait_window(dialog)
        if dialog.result:
            self.store.positions.append(dialog.result)
            self.store.settings["focus_id"] = dialog.result.id
            self.store.save()
            self.render()
            if self.insights_window and self.insights_window.winfo_exists():
                self.insights_window.refresh_position_menu()
            self.refresh_quotes(force=True)

    def show_insights(self, position: Position | None = None, tab: str = "calendar") -> None:
        if self.insights_window and self.insights_window.winfo_exists():
            if position:
                self.insights_window.current_position_id = position.id
                self.insights_window.refresh_position_menu()
            self.insights_window.select_tab(tab)
            self.insights_window.deiconify()
            self.insights_window.lift()
            return
        self.insights_window = InsightsWindow(self, position, tab)

    def edit_position(self, position: Position) -> None:
        dialog = PositionDialog(self, position)
        self.wait_window(dialog)
        if dialog.result:
            symbol_changed = position.symbol != dialog.result.symbol
            for field_name in Position.__dataclass_fields__:
                setattr(position, field_name, getattr(dialog.result, field_name))
            self.store.save()
            self.refresh_values()
            if self.insights_window and self.insights_window.winfo_exists() and self.insights_window.current_position_id == position.id:
                self.insights_window.refresh_position_menu()
                self.insights_window.load_chart()
            if symbol_changed or not dialog.result.price:
                self.refresh_quotes(force=True)

    def delete_position(self, position: Position) -> None:
        if not messagebox.askyesno("删除持仓", f"确定删除 {position.name}（{position.symbol}）吗？", parent=self):
            return
        self.store.positions = [p for p in self.store.positions if p.id != position.id]
        if self.store.settings.get("focus_id") == position.id:
            self.store.settings["focus_id"] = "total"
        self.store.save()
        self.render()
        if self.insights_window and self.insights_window.winfo_exists():
            self.insights_window.refresh_position_menu()
            if self.insights_window.active_tab == "chart":
                self.insights_window.load_chart()

    def set_focus(self, position: Position) -> None:
        self.store.settings["focus_id"] = position.id
        self.store.save()
        self.refresh_values()

    def refresh_quotes(self, force: bool = False) -> None:
        if self.refreshing or not self.store.positions:
            if not self.store.positions:
                self.set_status("添加持仓开始", MUTED)
            return
        if self.store.settings.get("paused") and not force:
            self.set_status("行情已暂停", MUTED)
            return
        now = time.time()
        if force:
            positions_to_refresh = list(self.store.positions)
        else:
            positions_to_refresh = [
                position for position in self.store.positions
                if market_status(position.symbol)[0] and position.retry_after <= now
            ]
        if not positions_to_refresh:
            self.refreshing = False
            self.refresh_btn.configure(state="normal")
            open_positions = [p for p in self.store.positions if market_status(p.symbol)[0]]
            if open_positions:
                retry_in = max(1, min(int(p.retry_after - now) for p in open_positions if p.retry_after > now))
                self.set_status(f"异常退避 {retry_in}s", WARNING)
                self.schedule_refresh(delay_ms=min(retry_in * 1000, 60_000))
            else:
                self.set_status(self.closed_markets_status(), MUTED)
                self.schedule_refresh(markets_closed=True)
            return
        self.refreshing = True
        self.refresh_started_at = now
        market_labels = []
        for position in positions_to_refresh:
            label = MARKET_CONFIG[market_key_for_symbol(position.symbol)]["label"]
            if label not in market_labels:
                market_labels.append(label)
        self.set_status(f"{'/'.join(market_labels)}更新中", WARNING)
        self.refresh_btn.configure(state="disabled")
        snapshots = [(p.id, p.symbol) for p in positions_to_refresh]

        def worker() -> None:
            currencies = set()
            try:
                def fetch_snapshot(snapshot: tuple[str, str]) -> tuple[str, dict | None, str]:
                    position_id, symbol = snapshot
                    try:
                        return position_id, QuoteService.fetch(symbol), ""
                    except Exception as exc:
                        return position_id, None, str(exc).strip() or type(exc).__name__

                with ThreadPoolExecutor(max_workers=min(8, len(snapshots))) as executor:
                    futures = [executor.submit(fetch_snapshot, snapshot) for snapshot in snapshots]
                    for future in as_completed(futures):
                        position_id, quote, error = future.result()
                        if quote:
                            currencies.add(str(quote["currency"]))
                            self.quote_queue.put(("quote", position_id, quote))
                        else:
                            self.quote_queue.put(("error", position_id, error))
                if time.time() - self.last_fx_refresh_at >= 60:
                    for currency in currencies:
                        try:
                            self.quote_queue.put(("fx", currency, QuoteService.fx_to_cny(currency)))
                        except Exception:
                            pass
                    self.last_fx_refresh_at = time.time()
            finally:
                # Never leave the UI permanently stuck in the refreshing state.
                self.quote_queue.put(("done", time.time()))

        threading.Thread(target=worker, daemon=True).start()

    def poll_quotes(self) -> None:
        values_changed = False
        try:
            while True:
                item = self.quote_queue.get_nowait()
                kind = item[0]
                try:
                    if kind == "quote":
                        _, position_id, quote = item
                        position = next((p for p in self.store.positions if p.id == position_id), None)
                        if position:
                            position.price = quote["price"]
                            position.previous_close = quote["previous_close"]
                            position.currency = quote["currency"]
                            position.precision = quote.get("precision", 2)
                            position.source = quote.get("source", "")
                            if not position.custom_name and quote.get("name"):
                                position.name = quote["name"]
                            position.updated_at = time.time()
                            position.error = ""
                            position.failure_count = 0
                            position.retry_after = 0.0
                            values_changed = True
                            self.record_intraday_point(position)
                            if self.insights_window and self.insights_window.winfo_exists():
                                self.insights_window.on_quote(position)
                    elif kind == "error":
                        _, position_id, error = item
                        position = next((p for p in self.store.positions if p.id == position_id), None)
                        if position:
                            position.error = error
                            position.failure_count += 1
                            delay = min(15 * (2 ** max(0, position.failure_count - 1)), 15 * 60)
                            position.retry_after = time.time() + delay
                            values_changed = True
                    elif kind == "fx":
                        _, currency, rate = item
                        rate = float(rate)
                        if math.isfinite(rate) and rate > 0:
                            self.fx_rates[currency] = rate
                            values_changed = True
                    elif kind == "calendar":
                        values_changed = True
                    elif kind == "ui":
                        item[1]()
                    elif kind == "done":
                        self.refreshing = False
                        self.refresh_btn.configure(state="normal")
                        self.last_refresh_at = item[1]
                        errors = sum(bool(p.error) for p in self.store.positions)
                        stamp = datetime.fromtimestamp(self.last_refresh_at).strftime("%H:%M:%S")
                        self.set_status(f"{errors}只异常 · {stamp}" if errors else f"已更新 {stamp}", WARNING if errors else LOSS)
                        self.record_daily_return()
                        self.store.save()
                        if self.insights_window and self.insights_window.winfo_exists():
                            self.insights_window.refresh_calendar()
                        elapsed_ms = int((time.time() - self.refresh_started_at) * 1000)
                        self.schedule_refresh(delay_ms=max(100, 3_000 - elapsed_ms))
                except Exception as exc:
                    # A stale secondary-window callback or malformed provider
                    # payload must never stop the permanent quote queue pump.
                    if kind == "done":
                        self.refreshing = False
                        self.refresh_btn.configure(state="normal")
                        self.schedule_refresh(delay_ms=3_000)
                    self.set_status(f"数据处理异常：{str(exc)[:24]}", WARNING)
        except queue.Empty:
            pass
        if values_changed:
            self.refresh_values()
        self.after(250, self.poll_quotes)

    def closed_markets_status(self) -> str:
        statuses = []
        seen_markets = set()
        for position in self.store.positions:
            market = market_key_for_symbol(position.symbol)
            if market in seen_markets:
                continue
            seen_markets.add(market)
            _, status = market_status(position.symbol)
            statuses.append(status)
        return "/".join(statuses) if statuses else "市场休市"

    def schedule_refresh(self, markets_closed: bool = False, delay_ms: int | None = None) -> None:
        if self.after_id:
            try:
                self.after_cancel(self.after_id)
            except tk.TclError:
                pass
        if self.store.settings.get("paused"):
            self.after_id = None
            return
        # Closed markets are rechecked locally once per minute; no quote or FX
        # request is made until at least one held market enters a live session.
        interval = delay_ms if delay_ms is not None else (60_000 if markets_closed else 3_000)
        self.after_id = self.after(interval, self.refresh_quotes)

    def set_status(self, text: str, color: str) -> None:
        self.status_text.configure(text=text)
        self.status_dot.configure(fg=color)

    def total_values(self) -> tuple[float, float, float]:
        cost = market = 0.0
        for p in self.store.positions:
            rate = self.fx_rates.get(p.currency, 1.0)
            cost += p.cost_value * rate
            market += p.market_value * rate
        return market - cost, market, cost

    def record_daily_return(self) -> None:
        profit = base = 0.0
        valid = False
        for position in self.store.positions:
            if not position.price or not position.previous_close:
                continue
            rate = self.fx_rates.get(position.currency, 1.0)
            profit += position.shares * (position.price - position.previous_close) * rate
            base += position.shares * position.previous_close * rate
            valid = True
        if not valid:
            return
        self.store.daily_returns[datetime.now().date().isoformat()] = {
            "profit": round(profit, 4),
            "base": round(base, 4),
            "updated_at": time.time(),
        }

    def render_controls(self) -> None:
        self.pin_btn.configure(fg=ACCENT if self.store.settings["topmost"] else MUTED, text="顶" if self.store.settings["topmost"] else "层")
        self.lock_btn.configure(fg=ACCENT if self.store.settings["locked"] else MUTED, text="锁" if self.store.settings["locked"] else "移")
        self.privacy_btn.configure(fg=ACCENT if self.store.settings.get("privacy_mode") else MUTED)
        self.compact_btn.configure(text="展" if self.store.settings.get("compact") else "折")
        drag_cursor = "fleur" if self.store.settings.get("taskbar_mode") or not self.store.settings.get("locked") else "arrow"
        for widget in self.drag_widgets:
            try:
                if widget.winfo_exists():
                    widget.configure(cursor=drag_cursor)
            except tk.TclError:
                pass

    def render_summary(self) -> None:
        self.render_controls()
        mode_text = "比例" if self.store.settings["display"] == "amount" else "金额"
        self.mode_btn.configure(text=mode_text)
        self.taskbar_mode_btn.configure(text=mode_text)
        focus_id = self.store.settings.get("focus_id", "total")
        position = next((p for p in self.store.positions if p.id == focus_id), None)
        if position:
            profit, market, cost = position.profit, position.market_value, position.cost_value
            percent = position.profit_percent
            currency = position.currency
            focus_name = position.name if len(position.name) <= 12 else position.name[:11] + "…"
            self.focus_btn.configure(text=f"{focus_name}⌄")
            self.taskbar_focus_btn.configure(text=f"{focus_name[:3] if self.taskbar_vertical else focus_name[:7]}⌄")
        else:
            profit, market, cost = self.total_values()
            percent = profit / cost * 100 if cost else 0
            currency = "CNY"
            self.focus_btn.configure(text="总收益⌄")
            self.taskbar_focus_btn.configure(text="总收⌄" if self.taskbar_vertical else "总收益⌄")
            if focus_id != "total":
                self.store.settings["focus_id"] = "total"
        color = PROFIT if profit > 0 else LOSS if profit < 0 else TEXT
        private = self.privacy_active()
        if private:
            value = f"{percent:+.2f}%" if cost else "0.00%"
        elif self.store.settings["display"] == "amount":
            value = f"{money_symbol(currency)}{compact_number(profit)}"
        else:
            value = f"{profit / cost * 100:+.2f}%" if cost else "0.00%"
        if profit > 0 and self.store.settings["display"] == "amount" and not private:
            value = "+" + value
        self.profit_label.configure(text=value, fg=color)
        if self.taskbar_vertical:
            if private or self.store.settings["display"] == "percent":
                taskbar_value = f"{percent:+.1f}%" if cost else "0.0%"
            else:
                taskbar_value = f"{money_symbol(currency)}{profit:+.0f}"
            self.taskbar_profit_label.configure(text=taskbar_value, fg=color, font=("Segoe UI", 8, "bold"), anchor="center")
            self.taskbar_mode_btn.configure(text="额" if self.store.settings["display"] == "percent" else "%")
        else:
            self.taskbar_profit_label.configure(text=value, fg=color, font=("Segoe UI", 13, "bold"), anchor="w")
        if position:
            current_price = f"{money_symbol(currency)}{format_price(position.price, position.precision)}" if position.price else "--"
            titles = ("现价", "成本", "收益率")
            values = (
                current_price,
                f"{money_symbol(currency)}{format_price(position.cost, position.precision)}",
                f"{percent:+.2f}%",
            )
        else:
            titles = ("市值", "成本", "收益率")
            values = (
                f"{money_symbol(currency)}{compact_number(market)}",
                f"{money_symbol(currency)}{compact_number(cost)}",
                f"{percent:+.2f}%",
            )
        metric_colors = (WARNING if position and position.error else ACCENT, WARNING, color)
        for index in range(3):
            self.metric_titles[index].configure(text=titles[index], fg=MUTED)
            metric_value = values[index] if not private or index == 2 else "••••"
            self.metric_values[index].configure(text=metric_value, fg=metric_colors[index])
        self.count_label.configure(text=str(len(self.store.positions)))

    def render_taskbar_holdings(self, width: int | None = None) -> None:
        if self.taskbar_vertical:
            return
        width = width or self.winfo_width()
        available = max(0, width - self.px(TASKBAR_WIDGET_WIDTH))
        visible_count = min(len(self.store.positions), available // self.px(TASKBAR_HOLDING_WIDTH))
        visible_positions = self.store.positions[:visible_count]
        visible_ids = [position.id for position in visible_positions]

        if list(self.taskbar_position_widgets) != visible_ids:
            obsolete_widgets: set[tk.Widget] = set()
            def collect_widgets(widget: tk.Widget) -> None:
                obsolete_widgets.add(widget)
                for child in widget.winfo_children():
                    collect_widgets(child)
            for child in self.taskbar_holdings_frame.winfo_children():
                collect_widgets(child)
            self.drag_widgets = [widget for widget in self.drag_widgets if widget not in obsolete_widgets]
            for child in self.taskbar_holdings_frame.winfo_children():
                child.destroy()
            self.taskbar_position_widgets = {}
            for position in visible_positions:
                tile = tk.Frame(
                    self.taskbar_holdings_frame,
                    bg=PANEL,
                    width=self.px(TASKBAR_HOLDING_WIDTH),
                    padx=7,
                    pady=2,
                    cursor="fleur",
                    highlightthickness=1,
                    highlightbackground=LINE,
                )
                tile.pack(side="left", fill="y")
                tile.pack_propagate(False)
                name = tk.Label(tile, bg=PANEL, fg=TEXT, font=("Microsoft YaHei UI", 8, "bold"), anchor="w", cursor="fleur")
                name.pack(fill="x")
                details = tk.Frame(tile, bg=PANEL, cursor="fleur")
                details.pack(fill="x")
                price = tk.Label(details, bg=PANEL, fg=TEXT, font=("Segoe UI", 7, "bold"), anchor="w", cursor="fleur")
                day = tk.Label(details, bg=PANEL, fg=MUTED, font=("Segoe UI", 7, "bold"), anchor="center", cursor="fleur")
                profit = tk.Label(details, bg=PANEL, fg=MUTED, font=("Segoe UI", 7, "bold"), anchor="e", cursor="fleur")
                price.pack(side="left")
                profit.pack(side="right")
                day.pack(side="right", padx=(2, 2))
                for widget in (tile, name, details, price, day, profit):
                    if widget not in self.drag_widgets:
                        self.drag_widgets.append(widget)
                    widget.bind("<ButtonPress-1>", self.start_drag)
                    widget.bind("<B1-Motion>", self.do_drag)
                    widget.bind("<ButtonRelease-1>", self.stop_drag)
                    widget.bind("<Button-3>", self.show_taskbar_menu)
                self.taskbar_position_widgets[position.id] = {
                    "name": name,
                    "price": price,
                    "day": day,
                    "profit": profit,
                }

        private = self.privacy_active()
        for position in visible_positions:
            widgets = self.taskbar_position_widgets[position.id]
            name = position.name if len(position.name) <= 7 else position.name[:6] + "…"
            current_price = f"{money_symbol(position.currency)}{format_price(position.price, position.precision)}" if position.price else "--"
            day_value = f"{position.day_percent:+.1f}%"
            if private or self.store.settings["display"] == "percent":
                profit_value = f"{position.profit_percent:+.1f}%"
            else:
                prefix = "+" if position.profit > 0 else ""
                profit_value = f"{prefix}{money_symbol(position.currency)}{compact_number(position.profit)}"
            day_color = PROFIT if position.day_percent > 0 else LOSS if position.day_percent < 0 else MUTED
            profit_color = PROFIT if position.profit > 0 else LOSS if position.profit < 0 else MUTED
            widgets["name"].configure(text=name)
            widgets["price"].configure(text=current_price)
            widgets["day"].configure(text=day_value, fg=day_color)
            widgets["profit"].configure(text=profit_value, fg=profit_color)

    def position_status_text(self, position: Position) -> tuple[str, str, str]:
        is_open, state = market_status(position.symbol)
        state = state.replace(MARKET_CONFIG[market_key_for_symbol(position.symbol)]["label"], "")
        price_kind = "实时价" if is_open else "午间价" if state == "午休" else "收盘价"
        updated = datetime.fromtimestamp(position.updated_at).strftime("%H:%M") if position.updated_at else "--:--"
        if position.error:
            retry = max(0, int(position.retry_after - time.time()))
            source = position.source or "行情源"
            return "行情源异常", f"{source} · {retry}s后重试", WARNING
        source = position.source or "待获取"
        return (
            f"涨跌 {position.day_percent:+.2f}%",
            f"{state}/{price_kind} · {source} · {updated}",
            PROFIT if position.day_percent > 0 else LOSS if position.day_percent < 0 else MUTED,
        )

    def render(self) -> None:
        compact = self.store.settings["compact"]
        taskbar_mode = self.store.settings.get("taskbar_mode", False)
        self.render_summary()

        for child in self.list_frame.winfo_children():
            child.destroy()
        self.row_widgets = {}
        for widget in (self.header, self.separator, self.hero, self.list_header, self.list_container, self.taskbar_frame):
            widget.pack_forget()
        if taskbar_mode:
            self.taskbar_frame.pack(fill="both", expand=True)
            self.attributes("-topmost", True)
            set_taskbar_presence(self, False)
            self.position_on_taskbar()
            self.after(60, self.maintain_taskbar_z_order)
            self.after(25, lambda: apply_rounded_region(self, self.px(10)))
            return

        if self.taskbar_watchdog_id:
            try:
                self.after_cancel(self.taskbar_watchdog_id)
            except tk.TclError:
                pass
            self.taskbar_watchdog_id = None
        self.header.pack(fill="x")
        self.separator.pack(fill="x", padx=10)
        self.hero.pack(fill="x", padx=8)
        self.attributes("-topmost", self.store.settings["topmost"])
        set_taskbar_presence(self, not self.store.settings["topmost"])
        # Build holding rows even in compact mode so the first expansion only
        # reveals existing widgets instead of constructing them on the click.
        self.render_list()
        if not compact:
            self.list_header.pack(fill="x")
            self.list_container.pack(fill="x")
            self.list_canvas.yview_moveto(0)
            height = self.px(FULL_HEIGHT)
        else:
            self.list_header.pack_forget()
            self.list_container.pack_forget()
            height = self.px(COMPACT_HEIGHT)
        x, y = clamp_window_position(self, self.winfo_x(), self.winfo_y(), self.px(WINDOW_WIDTH), height, self.px(20))
        self.store.settings["x"], self.store.settings["y"] = x, y
        self.geometry(f"{self.px(WINDOW_WIDTH)}x{height}+{x}+{y}")
        self.after(25, lambda: apply_rounded_region(self, self.px(14)))

    def position_on_taskbar(self) -> None:
        info = get_taskbar_info(self, self.store.settings.get("taskbar_device", ""))
        if not info:
            screen_height = self.winfo_screenheight()
            offset = int(self.store.settings.get("taskbar_offset") or self.winfo_screenwidth() * 0.38)
            saved_width = max(TASKBAR_WIDGET_WIDTH, int(self.store.settings.get("taskbar_width", TASKBAR_WIDGET_WIDTH)))
            width = self.px(min(saved_width, TASKBAR_WIDGET_WIDTH + len(self.store.positions) * TASKBAR_HOLDING_WIDTH))
            height = self.px(TASKBAR_WIDGET_HEIGHT)
            self.geometry(f"{width}x{height}+{offset}+{screen_height - height}")
            self.render_taskbar_holdings(width)
            return
        self.store.settings["taskbar_device"] = info.device
        self.apply_dpi(info.dpi)
        self.configure_taskbar_orientation(info.edge in ("left", "right"))
        left, top, right, bottom = info.rect
        taskbar_width, taskbar_height = right - left, bottom - top
        offset = self.store.settings.get("taskbar_offset")
        if info.edge in ("top", "bottom"):
            saved_width = max(TASKBAR_WIDGET_WIDTH, int(self.store.settings.get("taskbar_width", TASKBAR_WIDGET_WIDTH)))
            content_width = TASKBAR_WIDGET_WIDTH + len(self.store.positions) * TASKBAR_HOLDING_WIDTH
            width = min(self.px(min(saved_width, content_width)), taskbar_width)
            height = min(self.px(TASKBAR_WIDGET_HEIGHT), taskbar_height)
            max_offset = max(0, taskbar_width - width)
            offset = int(taskbar_width * 0.38) if offset is None else int(offset)
            offset = max(0, min(offset, max_offset))
            x = left + offset
            if info.auto_hidden:
                y = top - height if info.edge == "bottom" else bottom
            else:
                y = top + max(0, (taskbar_height - height) // 2)
        else:
            width, height = min(self.px(TASKBAR_WIDGET_HEIGHT), taskbar_width), min(self.px(TASKBAR_WIDGET_WIDTH), taskbar_height)
            max_offset = max(0, taskbar_height - height)
            offset = int(taskbar_height * 0.38) if offset is None else int(offset)
            offset = max(0, min(offset, max_offset))
            y = top + offset
            if info.auto_hidden:
                x = right if info.edge == "left" else left - width
            else:
                x = left + max(0, (taskbar_width - width) // 2)
        self.store.settings["taskbar_offset"] = offset
        self.geometry(f"{width}x{height}+{x}+{y}")
        if info.edge in ("top", "bottom"):
            self.taskbar_summary.configure(width=self.px(TASKBAR_SUMMARY_WIDTH))
            self.taskbar_resize_handle.configure(width=self.px(TASKBAR_RESIZE_HANDLE_WIDTH))
            self.render_taskbar_holdings(width)
        else:
            self.taskbar_summary.configure(width=width)

    def configure_taskbar_orientation(self, vertical: bool) -> None:
        if self.taskbar_vertical == vertical:
            return
        self.taskbar_vertical = vertical
        self.taskbar_focus_btn.pack_forget()
        self.taskbar_mode_btn.pack_forget()
        self.taskbar_profit_label.pack_forget()
        self.taskbar_holdings_frame.pack_forget()
        self.taskbar_resize_handle.pack_forget()
        self.taskbar_summary.pack_forget()
        if vertical:
            self.taskbar_summary.configure(width=self.px(TASKBAR_WIDGET_HEIGHT))
            self.taskbar_summary.pack(fill="both", expand=True)
            self.taskbar_focus_btn.pack(side="top", fill="x")
            self.taskbar_mode_btn.pack(side="top", fill="x")
            self.taskbar_profit_label.pack(side="top", fill="both", expand=True, pady=(4, 0))
        else:
            self.taskbar_summary.configure(width=self.px(TASKBAR_SUMMARY_WIDTH))
            self.taskbar_summary.pack(side="left", fill="y")
            self.taskbar_focus_btn.pack(side="left")
            self.taskbar_mode_btn.pack(side="right")
            self.taskbar_profit_label.pack(fill="x")
            self.taskbar_resize_handle.pack(side="right", fill="y")
            self.taskbar_holdings_frame.pack(side="left", fill="both", expand=True)
        self.render_summary()

    def refresh_values(self) -> None:
        """Update text/colors in place so a quote tick never rebuilds the page."""
        self.render_summary()
        if self.store.settings.get("taskbar_mode"):
            self.render_taskbar_holdings()
            return
        expected_ids = {p.id for p in self.store.positions}
        if set(self.row_widgets) != expected_ids:
            self.render()
            return
        self.refresh_row_selection()
        for position in self.store.positions:
            widgets = self.row_widgets[position.id]
            row_name = position.name if len(position.name) <= 10 else position.name[:9] + "…"
            profit_color = PROFIT if position.profit > 0 else LOSS if position.profit < 0 else TEXT
            change_text, detail_text, status_color = self.position_status_text(position)
            price_value = "••••" if self.privacy_active() else (f"{money_symbol(position.currency)}{format_price(position.price, position.precision)}" if position.price else "--")
            profit_sign = "+" if position.profit > 0 else "-" if position.profit < 0 else ""
            profit_value = "••••" if self.privacy_active() else f"{profit_sign}{money_symbol(position.currency)}{compact_number(abs(position.profit))}"
            widgets["title"].configure(text=row_name)
            widgets["change"].configure(text=change_text, fg=status_color)
            widgets["detail"].configure(text=detail_text, fg=WARNING if position.error else MUTED)
            widgets["price"].configure(text=f"现价 {price_value}", fg=WARNING if position.error else TEXT)
            widgets["profit"].configure(text=f"收益 {profit_value}", fg=profit_color)

    def refresh_row_selection(self) -> None:
        """Recolor existing rows without rebuilding widgets or interrupting clicks."""
        focus_id = self.store.settings.get("focus_id")
        for position in self.store.positions:
            widgets = self.row_widgets.get(position.id)
            if not widgets:
                continue
            row_bg = PANEL_HOVER if position.id == focus_id else PANEL
            for widget in widgets.get("backgrounds", ()):
                try:
                    widget.configure(bg=row_bg)
                except tk.TclError:
                    pass

    def render_list(self) -> None:
        if not self.store.positions:
            empty = tk.Frame(self.list_frame, bg=PANEL, height=61, cursor="hand2")
            empty.pack(fill="x", padx=(8, 3), pady=(0, 4))
            empty.pack_propagate(False)
            tk.Label(empty, text="还没有持仓", bg=PANEL, fg=TEXT, font=("Microsoft YaHei UI", 9, "bold")).pack(pady=(11, 0))
            tk.Label(empty, text="点“添加”开始记录", bg=PANEL, fg=MUTED, font=("Microsoft YaHei UI", 7)).pack()
            for widget in (empty,) + tuple(empty.winfo_children()):
                widget.bind("<Button-1>", lambda _e: self.add_position())
            return
        focus_id = self.store.settings.get("focus_id")
        for index, position in enumerate(self.store.positions):
            row_bg = PANEL_HOVER if position.id == focus_id else PANEL
            row = tk.Frame(self.list_frame, bg=row_bg, padx=9, pady=6, cursor="hand2")
            row.pack(fill="x", padx=(8, 3), pady=(0, 4))
            edit_btn = tk.Button(
                row,
                text="编辑",
                command=lambda p=position: self.edit_position(p),
                bg=CONTROL,
                fg=ACCENT,
                activebackground=CONTROL_HOVER,
                activeforeground=ACCENT_HOVER,
                relief="flat",
                bd=0,
                padx=4,
                pady=1,
                font=("Microsoft YaHei UI", 7, "bold"),
                cursor="hand2",
            )
            edit_btn.pack(side="right", padx=(7, 0))
            chart_btn = tk.Button(
                row,
                text="K线",
                command=lambda p=position: self.show_insights(p, "chart"),
                bg=CONTROL,
                fg=TEXT,
                activebackground=CONTROL_HOVER,
                activeforeground=ACCENT,
                relief="flat",
                bd=0,
                padx=4,
                pady=1,
                font=("Microsoft YaHei UI", 7, "bold"),
                cursor="hand2",
            )
            chart_btn.pack(side="right", padx=(5, 0))
            actions = tk.Frame(row, bg=row_bg)
            actions.pack(side="right")
            left = tk.Frame(row, bg=row_bg)
            left.pack(side="left", fill="both", expand=True)
            row_name = position.name if len(position.name) <= 10 else position.name[:9] + "…"
            title = tk.Label(left, text=row_name, bg=row_bg, fg=TEXT, font=("Microsoft YaHei UI", 9, "bold"), anchor="w")
            title.pack(anchor="w")
            profit_color = PROFIT if position.profit > 0 else LOSS if position.profit < 0 else TEXT
            change_text, detail_text, status_color = self.position_status_text(position)
            change = tk.Label(
                left,
                text=change_text,
                bg=row_bg,
                fg=status_color,
                font=("Microsoft YaHei UI", 7),
                anchor="w",
            )
            change.pack(anchor="w", pady=(1, 0))
            detail = tk.Label(left, text=detail_text, bg=row_bg, fg=WARNING if position.error else MUTED, font=("Microsoft YaHei UI", 6), anchor="w")
            detail.pack(anchor="w")
            price_value = "••••" if self.privacy_active() else (f"{money_symbol(position.currency)}{format_price(position.price, position.precision)}" if position.price else "--")
            price = tk.Label(actions, text=f"现价 {price_value}", bg=row_bg, fg=WARNING if position.error else TEXT, font=("Microsoft YaHei UI", 8, "bold"), anchor="e")
            price.pack(anchor="e")
            profit_sign = "+" if position.profit > 0 else "-" if position.profit < 0 else ""
            profit_value = "••••" if self.privacy_active() else f"{profit_sign}{money_symbol(position.currency)}{compact_number(abs(position.profit))}"
            profit = tk.Label(actions, text=f"收益 {profit_value}", bg=row_bg, fg=profit_color, font=("Microsoft YaHei UI", 7), anchor="e")
            profit.pack(anchor="e", pady=(1, 0))
            self.row_widgets[position.id] = {
                "title": title,
                "change": change,
                "detail": detail,
                "price": price,
                "profit": profit,
                "backgrounds": (row, left, title, change, detail, actions, price, profit),
            }
            for widget in (row, left, title, change, detail, actions, price, profit):
                widget.bind("<Button-1>", lambda _e, p=position: self.set_focus(p))
                widget.bind("<Double-Button-1>", lambda _e, p=position: self.edit_position(p))
                widget.bind("<Button-3>", lambda _e, p=position: self.position_menu(p))

    def position_menu(self, position: Position) -> None:
        menu = tk.Menu(self, tearoff=0, bg=PANEL, fg=TEXT, activebackground=PANEL_HOVER, activeforeground=TEXT, bd=0, font=("Microsoft YaHei UI", 9))
        menu.add_command(label="查看K线", command=lambda: self.show_insights(position, "chart"))
        menu.add_command(label="编辑持仓", command=lambda: self.edit_position(position))
        menu.add_command(label="删除持仓", command=lambda: self.delete_position(position))
        try:
            menu.tk_popup(self.winfo_pointerx(), self.winfo_pointery())
        finally:
            menu.grab_release()

    def close_app(self) -> None:
        self.close_taskbar_popup()
        if self.taskbar_watchdog_id:
            try:
                self.after_cancel(self.taskbar_watchdog_id)
            except tk.TclError:
                pass
            self.taskbar_watchdog_id = None
        if self.store.settings.get("taskbar_mode"):
            self.save_taskbar_offset()
        else:
            self.store.settings["x"] = self.winfo_x()
            self.store.settings["y"] = self.winfo_y()
        self.store.save()
        self.save_intraday_cache()
        if self.tray_icon:
            try:
                self.tray_icon.stop()
            except Exception:
                pass
            self.tray_icon = None
        self.destroy()

    def request_close(self) -> None:
        if self.store.settings.get("minimize_to_tray", True) and self.tray_icon:
            self.hide_to_tray()
        else:
            self.close_app()


if __name__ == "__main__":
    if acquire_single_instance():
        StockWidget().mainloop()
