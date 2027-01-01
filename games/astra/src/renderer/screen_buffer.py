"""
Virtual Screen Buffer and optimized TrueColor ANSI escape generator for Astra 3D.
"""

import unicodedata
from typing import List, Tuple, Optional


ASCII_TRANSLATION = {
    '°': '*', '·': '.', '—': '-', '•': '*',
    '↖': '\\', '↗': '/', '↘': '\\', '↙': '/',
    '≈': '~', '─': '-', '│': '|',
    '┌': '+', '┐': '+', '└': '+', '┘': '+',
    '═': '=', '║': '|', '╔': '+', '╗': '+',
    '█': '#', '▲': '^', '►': '>', '▼': 'v', '◄': '<',
    '★': '*', '♣': '&', '⚓': 'o', '⚡': '*', '💬': '"', '📐': '#',
}

# The virtual buffer is a fixed grid of terminal cells.  Emoji and other
# full-width glyphs therefore cannot be stored verbatim even in TrueColor mode:
# the terminal advances two columns for them while the grid advances only one,
# and every later HUD cell on that row shifts right (or spills past the right
# edge).  The broadcast HUD uses the three icons below; keep their meanings
# with single-cell substitutes instead of adding a wcwidth dependency, which
# would violate the engine's zero-dependency terminal contract.
WIDTH_ONE_TRANSLATION = {
    '📻': 'R',
    '🏎': 'V',
    '💬': '!',
}
_ZERO_WIDTH_CATEGORIES = {'Mn', 'Me', 'Cf'}


def _is_zero_width(ch: str) -> bool:
    return unicodedata.combining(ch) != 0 or unicodedata.category(ch) in _ZERO_WIDTH_CATEGORIES


def _is_wide_cell(ch: str) -> bool:
    # East Asian width covers BMP full-width symbols such as ⚡.  Non-BMP
    # pictographs are width-dependent in Unicode data (for example 🏎 is
    # classified narrow despite being rendered as an emoji in terminals), so
    # the supplementary-plane fallback treats unmapped pictographs as unsafe
    # for a one-cell grid as well.
    return unicodedata.east_asian_width(ch) in {'W', 'F'} or ord(ch) >= 0x1F000


class Pixel:
    __slots__ = ('char', 'fg', 'bg')

    def __init__(self, char: str = ' ', fg: Optional[Tuple[int, int, int]] = None, bg: Optional[Tuple[int, int, int]] = None):
        self.char = char
        self.fg = fg
        self.bg = bg


class ScreenBuffer:
    _CACHE_LIMIT = 4096

    def __init__(self, width: int = 80, height: int = 32, use_color: bool = True, use_background: bool = True):
        self.width = width
        self.height = height
        self.use_color = use_color
        self.use_background = use_background
        self.pixels: List[List[Pixel]] = [
            [Pixel(' ', None, None) for _ in range(width)] for _ in range(height)
        ]
        # Memoized ANSI escape strings keyed by RGB tuple; escapes are immutable
        # per color so the cache never needs invalidation (size-capped only)
        self._fg_cache = {}
        self._bg_cache = {}

        # Presented-state mirror for dirty-region diffing: what the terminal
        # is believed to display right now. None until first delta render.
        self._p_char: Optional[List[List[str]]] = None
        self._p_fg: Optional[List[List[Optional[Tuple[int, int, int]]]]] = None
        self._p_bg: Optional[List[List[Optional[Tuple[int, int, int]]]]] = None
        self._needs_clear = True

    def invalidate(self):
        """Forces the next delta render to repaint the entire screen."""
        self._p_char = None
        self._needs_clear = True

    def resize(self, width: int, height: int):
        self.width = width
        self.height = height
        self.pixels = [
            [Pixel(' ', None, None) for _ in range(width)] for _ in range(height)
        ]
        self.invalidate()

    def clear(self, bg: Optional[Tuple[int, int, int]] = None):
        for row in self.pixels:
            for p in row:
                p.char = ' '
                p.fg = None
                p.bg = bg

    def _glyph(self, ch: str) -> str:
        """Return a glyph that occupies exactly one terminal cell."""
        if len(ch) != 1:
            return '?' if ch else ' '
        if _is_wide_cell(ch):
            if not self.use_color and ch in ASCII_TRANSLATION:
                # Monochrome output already had reviewed ASCII substitutes for
                # symbols such as ⚓ and 💬.  Keep those exact substitutions;
                # the width-one display names below are for the colored HUD,
                # where the raw glyph used to escape the fixed grid.
                return ASCII_TRANSLATION[ch]
            narrow = WIDTH_ONE_TRANSLATION.get(ch, ASCII_TRANSLATION.get(ch, '?'))
            if _is_wide_cell(narrow) or _is_zero_width(narrow) or len(narrow) != 1:
                return '?'
            return narrow
        if _is_zero_width(ch):
            # A combining mark or format control cannot stand alone in the fixed
            # grid.  draw_string skips them before cursor advancement; direct
            # single-pixel writes use a blank rather than emitting a control
            # codepoint into the terminal stream.
            return ' '
        if self.use_color or ch.isascii():
            return ch
        return ASCII_TRANSLATION.get(ch, '?')

    def set_pixel(
        self,
        x: int,
        y: int,
        char: str,
        fg: Optional[Tuple[int, int, int]] = None,
        bg: Optional[Tuple[int, int, int]] = None
    ):
        if 0 <= x < self.width and 0 <= y < self.height:
            p = self.pixels[y][x]
            p.char = self._glyph(char)
            if fg is not None:
                p.fg = fg
            if bg is not None:
                p.bg = bg

    def draw_string(
        self,
        x: int,
        y: int,
        text: str,
        fg: Optional[Tuple[int, int, int]] = (255, 255, 255),
        bg: Optional[Tuple[int, int, int]] = None
    ):
        pen_x = x
        for ch in text:
            # Combining marks and variation selectors modify the previous glyph
            # and advance no terminal column.  Dropping them here keeps the
            # fixed grid aligned with what the terminal displays; the wide base
            # glyphs themselves are narrowed by _glyph().
            if _is_zero_width(ch):
                continue
            if 0 <= pen_x < self.width and 0 <= y < self.height:
                p = self.pixels[y][pen_x]
                p.char = self._glyph(ch)
                if fg is not None:
                    p.fg = fg
                if bg is not None:
                    p.bg = bg
            pen_x += 1

    def draw_box(
        self,
        x: int,
        y: int,
        w: int,
        h: int,
        fg: Tuple[int, int, int] = (100, 200, 255),
        bg: Optional[Tuple[int, int, int]] = (10, 15, 25),
        title: Optional[str] = None
    ):
        if w < 2 or h < 2:
            return

        # Top border
        self.set_pixel(x, y, '┌', fg, bg)
        for cx in range(x + 1, x + w - 1):
            self.set_pixel(cx, y, '─', fg, bg)
        self.set_pixel(x + w - 1, y, '┐', fg, bg)

        # Title
        if title:
            t_str = f" {title} "
            self.draw_string(x + 2, y, t_str[:w - 4], (255, 255, 100), bg)

        # Sides and fill
        for cy in range(y + 1, y + h - 1):
            self.set_pixel(x, cy, '│', fg, bg)
            for cx in range(x + 1, x + w - 1):
                self.set_pixel(cx, cy, ' ', fg, bg)
            self.set_pixel(x + w - 1, cy, '│', fg, bg)

        # Bottom border
        self.set_pixel(x, y + h - 1, '└', fg, bg)
        for cx in range(x + 1, x + w - 1):
            self.set_pixel(cx, y + h - 1, '─', fg, bg)
        self.set_pixel(x + w - 1, y + h - 1, '┘', fg, bg)

    def render_to_ansi(self) -> str:
        """
        Builds a single ANSI frame string with stateful color caching to minimize escape codes.
        """
        out = ["\033[H"]  # Move cursor to home (row 1, col 1)

        if not self.use_color:
            for row in self.pixels:
                out.append("".join(p.char for p in row))
                out.append("\r\n")
            return "".join(out)

        last_fg: Optional[Tuple[int, int, int]] = None
        last_bg: Optional[Tuple[int, int, int]] = None
        paint_bg = self.use_background
        fg_cache = self._fg_cache
        bg_cache = self._bg_cache
        cache_limit = self._CACHE_LIMIT
        append = out.append

        for y, row in enumerate(self.pixels):
            for p in row:
                fg = p.fg
                # Update foreground color if changed
                if fg != last_fg:
                    if fg is None:
                        append("\033[39m")
                    else:
                        esc = fg_cache.get(fg)
                        if esc is None:
                            esc = f"\033[38;2;{fg[0]};{fg[1]};{fg[2]}m"
                            if len(fg_cache) < cache_limit:
                                fg_cache[fg] = esc
                        append(esc)
                    last_fg = fg

                # Update background color if changed (skipped entirely in no-fill mode)
                if paint_bg:
                    bg = p.bg
                    if bg != last_bg:
                        if bg is None:
                            append("\033[49m")
                        else:
                            esc = bg_cache.get(bg)
                            if esc is None:
                                esc = f"\033[48;2;{bg[0]};{bg[1]};{bg[2]}m"
                                if len(bg_cache) < cache_limit:
                                    bg_cache[bg] = esc
                            append(esc)
                        last_bg = bg

                append(p.char)

            # Reset style at line end
            if y < self.height - 1:
                append("\r\n")

        append("\033[0m")
        return "".join(out)

    def _ensure_presented(self):
        """(Re)allocates the presented-state mirror with miss sentinels."""
        w, h = self.width, self.height
        self._p_char = [['\x00'] * w for _ in range(h)]
        self._p_fg = [[None] * w for _ in range(h)]
        self._p_bg = [[None] * w for _ in range(h)]

    def render_frame_delta(self) -> str:
        """
        Builds an ANSI fragment that repaints ONLY cells differing from the
        last presented frame. Returns '' when nothing changed (caller should
        skip the flush entirely).

        Emission strategy: runs of consecutive dirty cells are painted with a
        single absolute cursor move up front, so the terminal's wrap state is
        never relied upon and unchanged regions cost zero bytes.
        """
        if self._needs_clear or self._p_char is None:
            self._ensure_presented()
            prefix = "\033[2J\033[H"
            self._needs_clear = False
        else:
            prefix = ""

        p_char, p_fg, p_bg = self._p_char, self._p_fg, self._p_bg
        paint_bg = self.use_background
        use_color = self.use_color
        fg_cache, bg_cache = self._fg_cache, self._bg_cache
        cache_limit = self._CACHE_LIMIT

        out: List[str] = []
        append = out.append
        if prefix:
            append(prefix)

        last_fg = None
        last_bg = None
        cursor_row = -1
        cursor_col = -1
        any_dirty = False

        for y in range(self.height):
            row_px = self.pixels[y]
            row_pc, row_pf, row_pb = p_char[y], p_fg[y], p_bg[y]
            x = 0
            while x < self.width:
                px = row_px[x]
                ch = px.char
                fg = px.fg if use_color else None
                bg = px.bg if paint_bg else None

                # Skip clean cell; cursor position goes stale across skips
                if ch == row_pc[x] and fg == row_pf[x] and bg == row_pb[x]:
                    x += 1
                    continue

                # Start of a dirty run: position once, then paint consecutively
                if cursor_row != y or cursor_col != x:
                    append(f"\033[{y + 1};{x + 1}H")
                    cursor_row = y
                    cursor_col = x

                any_dirty = True
                while x < self.width:
                    px = row_px[x]
                    ch = px.char
                    fg = px.fg if use_color else None
                    bg = px.bg if paint_bg else None

                    if ch == row_pc[x] and fg == row_pf[x] and bg == row_pb[x]:
                        break  # run ends at the next clean cell

                    if use_color and fg != last_fg:
                        if fg is None:
                            append("\033[39m")
                        else:
                            esc = fg_cache.get(fg)
                            if esc is None:
                                esc = f"\033[38;2;{fg[0]};{fg[1]};{fg[2]}m"
                                if len(fg_cache) < cache_limit:
                                    fg_cache[fg] = esc
                            append(esc)
                        last_fg = fg
                    if use_color and paint_bg and bg != last_bg:
                        if bg is None:
                            append("\033[49m")
                        else:
                            esc = bg_cache.get(bg)
                            if esc is None:
                                esc = f"\033[48;2;{bg[0]};{bg[1]};{bg[2]}m"
                                if len(bg_cache) < cache_limit:
                                    bg_cache[bg] = esc
                            append(esc)
                        last_bg = bg

                    append(ch)
                    row_pc[x] = ch
                    row_pf[x] = fg
                    row_pb[x] = bg
                    cursor_col = x + 1
                    x += 1

        if not any_dirty and not prefix:
            return ""
        return "".join(out)
