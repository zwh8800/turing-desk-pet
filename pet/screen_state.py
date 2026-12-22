"""读取 macOS 当前图形会话：锁屏或主屏休眠时，副屏不应点亮。"""

from __future__ import annotations

import ctypes

_core_graphics = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
_core_foundation = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")

_core_graphics.CGSessionCopyCurrentDictionary.argtypes = []
_core_graphics.CGSessionCopyCurrentDictionary.restype = ctypes.c_void_p
_core_graphics.CGMainDisplayID.argtypes = []
_core_graphics.CGMainDisplayID.restype = ctypes.c_uint32
_core_graphics.CGDisplayIsAsleep.argtypes = [ctypes.c_uint32]
_core_graphics.CGDisplayIsAsleep.restype = ctypes.c_bool

_core_foundation.CFStringCreateWithCString.argtypes = [
    ctypes.c_void_p,
    ctypes.c_char_p,
    ctypes.c_uint32,
]
_core_foundation.CFStringCreateWithCString.restype = ctypes.c_void_p
_core_foundation.CFDictionaryGetValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
_core_foundation.CFDictionaryGetValue.restype = ctypes.c_void_p
_core_foundation.CFGetTypeID.argtypes = [ctypes.c_void_p]
_core_foundation.CFGetTypeID.restype = ctypes.c_ulong
_core_foundation.CFBooleanGetTypeID.argtypes = []
_core_foundation.CFBooleanGetTypeID.restype = ctypes.c_ulong
_core_foundation.CFBooleanGetValue.argtypes = [ctypes.c_void_p]
_core_foundation.CFBooleanGetValue.restype = ctypes.c_bool
_core_foundation.CFRelease.argtypes = [ctypes.c_void_p]
_core_foundation.CFRelease.restype = None

_UTF8 = 0x08000100
_SCREEN_LOCKED_KEY = _core_foundation.CFStringCreateWithCString(
    None, b"CGSSessionScreenIsLocked", _UTF8
)


def _session_is_locked() -> bool:
    session = _core_graphics.CGSessionCopyCurrentDictionary()
    if not session:
        # 读不到图形会话时无法确认主屏状态，按锁屏处理。
        return True
    try:
        value = _core_foundation.CFDictionaryGetValue(session, _SCREEN_LOCKED_KEY)
        if not value:
            # 解锁时这个未文档化的键可能不存在。
            return False
        if _core_foundation.CFGetTypeID(value) != _core_foundation.CFBooleanGetTypeID():
            return True
        return bool(_core_foundation.CFBooleanGetValue(value))
    finally:
        _core_foundation.CFRelease(session)


def _main_display_is_asleep() -> bool:
    return bool(_core_graphics.CGDisplayIsAsleep(_core_graphics.CGMainDisplayID()))


def read_screen_state() -> tuple[bool, bool]:
    return _session_is_locked(), _main_display_is_asleep()


def screen_is_usable() -> bool:
    """只有未锁屏且主屏点亮时，才允许点亮副屏。"""

    return not _session_is_locked() and not _main_display_is_asleep()
