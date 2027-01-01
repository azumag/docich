"""Read one X window into a PNG without starting a process.

Measured on the production VM (2027-01-01, load 13): the median ffmpeg capture of
a 299x224 window took 205-348 ms, this one 3-7 ms. XCB is used instead
of Xlib because it reports errors as return values; Xlib ends the process.
"""
from __future__ import annotations

import ctypes
import os
import select
import struct
import tempfile
import time
import zlib
from functools import lru_cache
from pathlib import Path

Z_PIXMAP = 2
ALL_PLANES = 0xFFFFFFFF


class _Cookie(ctypes.Structure):
    _fields_ = [("sequence", ctypes.c_uint)]


@lru_cache(maxsize=1)
def _libraries():
    pointer = ctypes.c_void_p
    xcb = ctypes.CDLL("libxcb.so.1")
    xcb.xcb_connect.restype = pointer
    xcb.xcb_connect.argtypes = [ctypes.c_char_p, pointer]
    for name in ("xcb_connection_has_error", "xcb_disconnect", "xcb_flush",
                 "xcb_get_file_descriptor", "xcb_get_image_data_length", "xcb_get_image_data"):
        getattr(xcb, name).argtypes = [pointer]
    xcb.xcb_get_image_data.restype = pointer
    xcb.xcb_get_image.restype = _Cookie
    xcb.xcb_get_image.argtypes = [
        pointer, ctypes.c_uint8, ctypes.c_uint32, ctypes.c_int16, ctypes.c_int16,
        ctypes.c_uint16, ctypes.c_uint16, ctypes.c_uint32]
    xcb.xcb_poll_for_reply.argtypes = [
        pointer, ctypes.c_uint, ctypes.POINTER(pointer), ctypes.POINTER(pointer)]
    libc = ctypes.CDLL(None)
    libc.free.argtypes = [pointer]
    return xcb, libc


def read_window(display: str, window_id: int, width: int, height: int,
                timeout: float) -> bytes | None:
    """The window's BGRX pixels, or None when they cannot be read in time."""
    try:
        xcb, libc = _libraries()
    except (OSError, AttributeError):
        return None
    connection = xcb.xcb_connect(display.encode(), None)
    try:
        if xcb.xcb_connection_has_error(connection):
            return None
        cookie = xcb.xcb_get_image(connection, Z_PIXMAP, window_id, 0, 0, width, height, ALL_PLANES)
        xcb.xcb_flush(connection)
        reply, error = ctypes.c_void_p(), ctypes.c_void_p()
        deadline = time.monotonic() + timeout
        while not xcb.xcb_poll_for_reply(connection, cookie.sequence,
                                         ctypes.byref(reply), ctypes.byref(error)):
            left = deadline - time.monotonic()
            if left <= 0 or xcb.xcb_connection_has_error(connection):
                return None
            try:
                select.select([xcb.xcb_get_file_descriptor(connection)], [], [], left)
            except (OSError, ValueError):       # a closed or out-of-range descriptor
                return None
        if not reply.value:
            libc.free(error)
            return None
        try:
            size = xcb.xcb_get_image_data_length(reply)
            if size != width * height * 4:
                return None
            return ctypes.string_at(xcb.xcb_get_image_data(reply), size)
        finally:
            libc.free(reply)
    finally:
        xcb.xcb_disconnect(connection)


def encode_png(bgrx: bytes, width: int, height: int) -> bytes:
    """An 8-bit RGB PNG with filter 0 rows, the format ``read_png`` decodes fastest."""
    rgb = bytearray(width * height * 3)
    rgb[0::3], rgb[1::3], rgb[2::3] = bgrx[2::4], bgrx[1::4], bgrx[0::4]
    stride = width * 3
    rows = b"".join(b"\0" + rgb[y * stride:(y + 1) * stride] for y in range(height))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 1)) + chunk(b"IEND", b""))


def capture(display: str, window_id, width: int, height: int, out_path: Path,
            *, timeout: float = 1.0) -> bool:
    """Replace ``out_path`` with the window's picture; False means use ffmpeg."""
    pixels = read_window(display, int(window_id), width, height, timeout)
    if pixels is None:
        return False
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=str(out_path.parent), prefix=f".{out_path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(encode_png(pixels, width, height))
        os.replace(name, out_path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise
    return True
