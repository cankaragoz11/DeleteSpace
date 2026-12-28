"""Remove spaces from a text file.

Examples:
    python deletespace.py notes.txt                 -> writes notes_nospace.txt
    python deletespace.py notes.txt -o clean.txt    -> writes clean.txt
    python deletespace.py notes.txt --all           -> also removes tabs and line breaks
    python deletespace.py notes.txt --trim          -> only spaces at the start and end of lines
    python deletespace.py notes.txt --collapse      -> runs of spaces become one space
    python deletespace.py notes.txt --invisible     -> also handles non-breaking and zero-width spaces
    python deletespace.py *.txt --in-place          -> cleans every .txt file, keeps .bak copies
    python deletespace.py notes.txt --dry-run       -> only shows how much would be removed
    type notes.txt | python deletespace.py -        -> reads standard input, writes standard output
    python deletespace.py                           -> opens a window to paste text into (or double-click the file)
"""

from __future__ import annotations

import argparse
import base64
import codecs
import glob
import io
import os
import re
import shutil
import struct
import sys
import tempfile
import zlib
from pathlib import Path

__version__ = "1.2.0"

# Encodings tried when --encoding is not given. Files saved by old Notepad
# versions on a Turkish Windows are cp1254 ("ANSI"), not UTF-8.
FALLBACK_ENCODING = "cp1254"
CHUNK = 1 << 16


MODES = ("spaces", "all", "trim", "collapse", "tabs")

# Text copied from Word or web pages often hides these. Space-like ones are
# turned into normal spaces, zero-width ones are dropped.
INVISIBLE = str.maketrans({
    "\u00a0": " ",   # no-break space
    "\u2007": " ",   # figure space
    "\u202f": " ",   # narrow no-break space
    "\u200b": None,  # zero-width space
    "\u200c": None,  # zero-width non-joiner
    "\u200d": None,  # zero-width joiner
    "\u2060": None,  # word joiner
    "\ufeff": None,  # zero-width no-break space (a BOM in the middle of text)
})
_LINE_END = re.compile(r"(\r\n|\r|\n)$")
_RUNS = re.compile(r"[ \t]+")


def clean_line(line: str, mode: str = "spaces", invisible: bool = False) -> str:
    """Clean one line. Its line ending is kept, except in "all" mode."""
    if invisible:
        line = line.translate(INVISIBLE)
    if mode == "all":
        return re.sub(r"\s+", "", line)
    match = _LINE_END.search(line)
    ending = match.group(0) if match else ""
    body = line[: len(line) - len(ending)]
    if mode == "spaces":
        body = body.replace(" ", "")
    elif mode == "tabs":
        body = body.replace("\t", "")
    elif mode == "trim":
        body = body.strip(" \t")
    elif mode == "collapse":
        body = _RUNS.sub(" ", body)
    else:
        raise ValueError(f"unknown mode: {mode}")
    return body + ending


def detect_encoding(path: Path) -> str:
    """Guess a file's encoding without loading it all into memory.

    A byte order mark wins. Otherwise the whole file is checked as UTF-8 in
    chunks; if that fails it is read as Turkish Windows (cp1254).
    """
    with open(path, "rb") as f:
        head = f.read(4)
        if head.startswith(codecs.BOM_UTF8):
            return "utf-8-sig"
        if head.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            return "utf-16"
        f.seek(0)
        decoder = codecs.getincrementaldecoder("utf-8")()
        try:
            for chunk in iter(lambda: f.read(CHUNK), b""):
                decoder.decode(chunk)
            decoder.decode(b"", final=True)
        except UnicodeDecodeError:
            return FALLBACK_ENCODING
    return "utf-8"


def clean_lines(lines, mode: str, invisible: bool, write=None) -> int:
    """Clean an iterable of lines, passing each result to write (if given).

    Returns the number of characters removed.
    """
    removed = 0
    for line in lines:
        cleaned = clean_line(line, mode, invisible)
        removed += len(line) - len(cleaned)
        if write is not None:
            write(cleaned)
    return removed


def count_file(source: Path, encoding: str, mode: str = "spaces", invisible: bool = False) -> int:
    """Count what would be removed without writing anything."""
    with open(source, encoding=encoding, newline="") as src:
        return clean_lines(src, mode, invisible)


def clean_file(source: Path, target: Path, encoding: str, mode: str = "spaces", invisible: bool = False,
               backup: Path | None = None, skip_unchanged: bool = False) -> int:
    """Clean source line by line into target. Returns the number of characters removed.

    The result is written to a temporary file next to the target first, so a
    failure never leaves a half-written file behind. The output keeps the
    input's encoding (including a UTF-8 byte order mark) and line endings.
    With backup, the original target is copied there before it is replaced.
    With skip_unchanged, the target is left alone when nothing was removed.
    """
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    try:
        # mkstemp creates the file readable by the owner only; use normal permissions.
        umask = os.umask(0)
        os.umask(umask)
        os.chmod(tmp, 0o666 & ~umask)
        # newline="" keeps the file's original line endings untouched.
        # The output is opened first so it owns (and always closes) the descriptor.
        with open(fd, "w", encoding=encoding, newline="") as dst, \
                open(source, encoding=encoding, newline="") as src:
            removed = clean_lines(src, mode, invisible, dst.write)
        if skip_unchanged and removed == 0:
            Path(tmp).unlink()
            return 0
        if backup is not None and target.exists():
            shutil.copy2(target, backup)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return removed


def expand_inputs(inputs: list[str]) -> list[str]:
    """Expand wildcards such as *.txt ourselves: the Windows command prompt does not."""
    result: list[str] = []
    for item in inputs:
        if item != "-" and not Path(item).exists() and re.search(r"[*?[]", item):
            result.extend(sorted(glob.glob(item)) or [item])
        else:
            result.append(item)
    return result


def chars(n: int) -> str:
    return f"{n} character" if n == 1 else f"{n} characters"


def default_output(source: Path) -> Path:
    return source.with_name(f"{source.stem}_nospace{source.suffix}")


def _stdio(stream, encoding: str):
    return io.TextIOWrapper(stream.buffer, encoding=encoding, newline="", write_through=True)


# ---------- the window ----------

WINDOW_TEXT = {
    "en": {
        "title": "DeleteSpace", "before": "Your text", "after": "Result", "hint": "Paste or type here",
        "spaces": "All spaces", "trim": "Start and end of lines", "collapse": "Repeated spaces", "tabs": "Tabs",
        "all": "Everything, line breaks too", "invisible": "Invisible characters too (text copied from Word or the web)",
        "open": "Open file…", "save": "Save result…", "copy": "Copy result", "empty": "Paste or type some text on the left.",
        "removed": "{n} characters removed", "one": "1 character removed", "none": "Nothing to remove", "copied": "Copied.",
        "saved": "Saved: {name}", "big": "This file is larger than 5 MB. Use the command line for it.",
        "failed": "Could not open or save the file: {why}", "files": "Text files", "every": "All files",
    },
    "tr": {
        "title": "DeleteSpace", "before": "Metnin", "after": "Sonuç", "hint": "Buraya yapıştır ya da yaz",
        "spaces": "Bütün boşluklar", "trim": "Satır başı ve sonu", "collapse": "Art arda boşluklar", "tabs": "Sekmeler",
        "all": "Hepsi, satır sonları da", "invisible": "Görünmez karakterler de (Word'den ya da siteden kopyalanan metin)",
        "open": "Dosya aç…", "save": "Sonucu kaydet…", "copy": "Sonucu kopyala", "empty": "Sol tarafa metin yapıştır ya da yaz.",
        "removed": "{n} karakter silindi", "one": "1 karakter silindi", "none": "Silinecek bir şey yok", "copied": "Kopyalandı.",
        "saved": "Kaydedildi: {name}", "big": "Bu dosya 5 MB'tan büyük. Onun için komut satırını kullan.",
        "failed": "Dosya açılamadı ya da kaydedilemedi: {why}", "files": "Metin dosyaları", "every": "Bütün dosyalar",
    },
}
WINDOW_LIMIT = 5 << 20
MARK_LIMIT, MARK_LINE = 50_000, 4_000  # longer texts or lines are cleaned the same way, but not marked: that would be slow

# The picture in the title bar (assets/icon.ico, 48 pixels)
ICON = (
    "iVBORw0KGgoAAAANSUhEUgAAADAAAAAwCAMAAABg3Am1AAAAYFBMVEUeLmsDXGAfOl5qYFH7sjnQlkIfOl0gOl2Rnq+ut8R4iJwAAP82RVk/Pz+Fbk3Z"
    "3eO6ws2/jEVtfpUgOlz9/f0AAAAbNVkePVwgOVstRWUiPWLn6u3M0tnEytM6UW8SLlON247DAAAAIHRSTlMOBHL///+oxv///wH/BP///////v8A/jAn"
    "//7//////2fEwwQAAAFqSURBVHjavZbrcoQgDIUD3nXtts0SFdv6/m9ZEIrXZWGn7fmhTuSbAJoTQFi1IDxq2sY+2WFMP3Zdf6quBzvEAUwAz9GjgsM2"
    "A0cpfYB6yxcAWC6R0CtCmQMYgIlc4mORzPU6QF14yHhNcL1YxWCoSI+G0AQmBQATRSiAspjXgBECBfQxQK+Azk1x1mHim2i3ZKAJBy2c1sMnskHaA4Tl"
    "OOtarpJQfTXRcqA9UN1+VLsc07sLVjuABvfq9uFSTJ9L1KR4ANAK+PplwGxlOECXJLlQOECUvSSZShMMvKVJkmabXfIBmKUaUMRfAaSIqCmpHVWLTiMW"
    "Hb2t8R/uH/6lI7D7ve8UUO2Cr4eKG6rRVuO6RG3djtWhRNW+zOU+yK0JGGcY6GACzlDozGXObCbcyCDSKiHKjJsou8fZ7mMaCsJzLUs3RQqZUN4w03YZ"
    "BLbdpxv7fOdF1NFBnzxY390RHA4n6t4Kr9zp6Btgf66SiN4BBQAAAABJRU5ErkJggg=="
)

# The colours of the program's icon: navy and amber
COLOURS = {
    "dark": {
        "back": "#121a27", "panel": "#1a2433", "line": "#2c394d", "text": "#eef2f8", "dim": "#a3b0c2", "button": "#243145",
        "hover": "#2d3c54", "press": "#1e2a3c", "accent": "#ffaa3c", "accent_hover": "#ffbd66", "accent_press": "#e8952a",
        "ink": "#1b1406", "off": "#1c2636", "off_text": "#66758a", "ring": "#ffd08c", "thumb": "#40506a", "select": "#35537d",
        "mark": "#8a5a14", "good": "#ffbd66", "bad": "#ff8f8f",
    },
    "light": {
        "back": "#eef1f6", "panel": "#ffffff", "line": "#d2d9e4", "text": "#16202f", "dim": "#56647a", "button": "#ffffff",
        "hover": "#e5eaf2", "press": "#d6deea", "accent": "#203a5c", "accent_hover": "#2c4d78", "accent_press": "#182d49",
        "ink": "#ffffff", "off": "#e3e7ee", "off_text": "#8b97a8", "ring": "#e08a14", "thumb": "#bcc6d4", "select": "#c4d8f3",
        "mark": "#ffcf8a", "good": "#203a5c", "bad": "#b3261e",
    },
}


def window_language() -> str:
    """Turkish on a Turkish Windows (or a Turkish locale elsewhere), otherwise English."""
    if sys.platform == "win32":
        import ctypes
        return "tr" if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x1F else "en"
    return "tr" if (os.environ.get("LC_ALL") or os.environ.get("LANG") or "").startswith("tr") else "en"


def clean_text(text: str, mode: str = "spaces", invisible: bool = False) -> tuple[str, int]:
    """Clean a piece of text. Returns the result and the number of characters removed."""
    parts: list[str] = []
    removed = clean_lines(text.splitlines(keepends=True) if mode == "all" else io.StringIO(text, newline=""),
                          mode, invisible, parts.append)
    return "".join(parts), removed


def removed_ranges(source: str, cleaned: str, mode: str = "spaces") -> list[tuple[int, int]]:
    """Which parts of the text were taken out, as (start, end) positions."""
    ranges: list[tuple[int, int]] = []
    kept = 0
    for i, char in enumerate(source):
        wanted = cleaned[kept] if kept < len(cleaned) else ""
        if mode == "tabs" and char == "\t":
            same = False  # a space after it is the one that stays
        else:
            same = char == wanted or (wanted == " " and char.isspace() and char not in "\r\n")
        if same:
            kept += 1
        elif ranges and ranges[-1][1] == i:
            ranges[-1] = (ranges[-1][0], i + 1)
        else:
            ranges.append((i, i + 1))
    return ranges


def rounded_png(size: int, radius: float, fill: str, border: str | None = None, width: float = 0) -> bytes:
    """A square PNG with smooth round corners; tkinter itself only draws jagged ones. Stretched by its middle."""
    colours = [bytes.fromhex(c[1:]) if c else b"\0\0\0" for c in (fill, border)]

    def inside(x: float, y: float, inset: float) -> bool:
        r = max(radius - inset, 0)
        dx = max(inset + r - x, x - (size - inset - r), 0)
        dy = max(inset + r - y, y - (size - inset - r), 0)
        return dx * dx + dy * dy <= r * r and inset <= x <= size - inset and inset <= y <= size - inset

    steps = [(i + 0.5) / 4 for i in range(4)]
    raw = bytearray()
    for y in range(size):
        raw.append(0)
        for x in range(size):
            points = [(x + a, y + b) for a in steps for b in steps]
            outer = sum(inside(px, py, 0) for px, py in points)
            inner = sum(inside(px, py, width) for px, py in points) if border else outer
            mix = inner / outer if outer else 0
            raw += bytes(round(a * mix + b * (1 - mix)) for a, b in zip(colours[0], colours[1]))
            raw.append(round(outer * 255 / 16))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b""))


def dark_mode() -> bool:
    """The light or dark choice made in the Windows settings; light elsewhere."""
    if sys.platform != "win32":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False


class Skin:
    """Colours, fonts and rounded shapes for the standard ttk widgets, sharp at every screen scale."""

    def __init__(self, root, dark: bool) -> None:
        import tkinter as tk
        from tkinter import font, ttk

        self.tk, self.root, self.dark = tk, root, dark
        self.c = c = COLOURS["dark" if dark else "light"]
        self.scale = max(root.winfo_fpixels("1i") / 96, 1)
        self.images: list = []  # tkinter forgets pictures nobody holds on to
        families = set(font.families(root))

        def pick(standard: str, *wanted: str) -> str:
            return next((f for f in wanted if f in families), font.Font(root, name=standard, exists=True).actual("family"))
        self.ui = pick("TkDefaultFont", "Segoe UI Variable Text", "Segoe UI")
        self.mono = pick("TkFixedFont", "Cascadia Mono", "Consolas")
        root.configure(background=c["back"])
        self.images.append(tk.PhotoImage(master=root, data=ICON))
        root.iconphoto(True, self.images[0])
        s = self.style = ttk.Style(root)
        s.theme_use("clam")
        s.configure(".", background=c["back"], foreground=c["text"], font=(self.ui, 10), borderwidth=0,
                    focuscolor=c["back"])
        s.configure("Dim.TLabel", foreground=c["dim"])
        s.configure("Head.TLabel", font=(self.ui, 10, "bold"))

        self.face("Panel", 12, (c["panel"], c["line"]))
        s.layout("Panel.TFrame", [("Panel.face", {"sticky": "nswe"})])
        for name in ("Panel.TLabel", "PanelDim.TLabel", "PanelTitle.TLabel"):
            s.configure(name, background=c["panel"])
        s.configure("Inner.TFrame", background=c["panel"])
        s.configure("PanelDim.TLabel", foreground=c["dim"])
        s.configure("PanelTitle.TLabel", font=(self.ui, 15, "bold"))

        self.button("TButton", (c["button"], c["line"]), (c["hover"], c["line"]), (c["press"], c["line"]), c["text"])
        self.button("Accent.TButton", (c["accent"], None), (c["accent_hover"], None), (c["accent_press"], None),
                    c["ink"], "bold")

        # The bar at the edge of a list: only a thumb, no arrows
        self.face("Thin.Vertical.Scrollbar.trough", 1, (c["panel"], None))
        self.face("Thin.Vertical.Scrollbar.thumb", 3, (c["thumb"], None), active=(c["dim"], None), size=6)
        s.layout("Thin.Vertical.TScrollbar", [("Thin.Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
            ("Thin.Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})])
        self._title_bar()

    def px(self, n: float) -> int:
        return round(n * self.scale)

    def image(self, radius: float, look: tuple, size: int = 0, line: float = 1):
        r = self.px(radius)
        png = rounded_png(self.px(size) if size else 2 * r + 4, r, look[0], look[1], max(self.px(line), 1))
        self.images.append(self.tk.PhotoImage(master=self.root, data=base64.b64encode(png)))
        return self.images[-1]

    def pill(self, track: bytes, knob: bytes, on: bool):
        """A switch: the round track pulled wide, with the knob at one end and a gap for the text after it."""
        photo = self.tk.PhotoImage
        ends, dot = (photo(master=self.root, data=base64.b64encode(p)) for p in (track, knob))
        size, small, wide = ends.width(), dot.width(), self.px(36)
        whole = photo(master=self.root, width=wide + self.px(10), height=size)
        call, half = self.root.tk.call, size // 2
        call(whole, "copy", ends, "-from", 0, 0, half, size, "-to", 0, 0)
        call(whole, "copy", ends, "-from", half, 0, half + 1, size, "-to", half, 0, wide - half, size)
        call(whole, "copy", ends, "-from", size - half, 0, size, size, "-to", wide - half, 0)
        gap = (size - small) // 2
        call(whole, "copy", dot, "-to", wide - small - gap if on else gap, gap)
        self.images.append(whole)
        return whole

    def face(self, name: str, radius: float, look: tuple, size: int = 0, **states) -> None:
        """A stretchable background for a widget; states such as active=(fill, border) change its look."""
        element = name if "." in name else name + ".face"
        order = [k for k in ("disabled", "pressed", "selected", "focus", "active") if k in states]
        extra = [(k, self.image(radius, states[k], size, 2 if k == "focus" else 1)) for k in order]
        self.style.element_create(element, "image", self.image(radius, look, size), *extra,
                                  border=self.px(radius) + 1 if not size else self.px(size) // 2, sticky="nswe")

    def button(self, style: str, normal: tuple, hover: tuple, press: tuple, ink: str, weight: str = "normal") -> None:
        c, name = self.c, style.replace(".", "")
        self.face(name, 8, normal, active=hover, pressed=press, disabled=(c["off"], None), focus=(normal[0], c["ring"]))
        self.style.layout(style, [(name + ".face", {"sticky": "nswe", "children": [
            ("Button.padding", {"sticky": "nswe", "children": [("Button.label", {"sticky": "nswe"})]})]})])
        self.style.configure(style, foreground=ink, padding=(self.px(14), self.px(7)), anchor="center",
                             font=(self.ui, 10, weight))
        self.style.map(style, foreground=[("disabled", c["off_text"])], background=[])

    def bar(self, box, widget) -> None:
        """A thin scrollbar on top of the widget's right edge, there only when there is something to scroll."""
        from tkinter import ttk
        bar = ttk.Scrollbar(box, orient="vertical", style="Thin.Vertical.TScrollbar", command=widget.yview)

        def moved(first: str, last: str) -> None:
            bar.set(first, last)
            if float(first) <= 0 and float(last) >= 1:
                bar.place_forget()
            else:
                bar.place(relx=1, rely=0, relheight=1, anchor="ne", width=self.px(6))
        widget.configure(yscrollcommand=moved)

    def _title_bar(self) -> None:
        if sys.platform != "win32" or not self.dark:
            return
        import ctypes
        self.root.update_idletasks()
        window = ctypes.windll.user32.GetParent(self.root.winfo_id())
        ctypes.windll.dwmapi.DwmSetWindowAttribute(window, 20, ctypes.byref(ctypes.c_int(1)), 4)  # dark title bar


class Window:
    """Paste text on the left, read the cleaned text on the right. A file is only written with Save."""

    def __init__(self, root, language: str, dark: bool | None = None) -> None:
        import tkinter as tk
        from tkinter import ttk

        self.root, self.text = root, WINDOW_TEXT[language]
        self.source: Path | None = None
        self.encoding, self.newline = "utf-8", os.linesep
        self.skin = skin = Skin(root, dark_mode() if dark is None else dark)
        px, c = skin.px, skin.c
        root.title(self.text["title"])
        frame = ttk.Frame(root, padding=(px(20), px(18), px(20), px(18)))
        frame.pack(fill="both", expand=True)
        frame.columnconfigure((0, 1), weight=1, uniform="panes")
        frame.rowconfigure(2, weight=1)

        # What to remove: one of five, drawn as buttons that stay pressed
        skin.face("Mode", 8, (c["panel"], None), active=(c["hover"], None), focus=(c["panel"], c["ring"]))
        skin.face("ModeOn", 8, (c["accent"], None), focus=(c["accent"], c["ring"]))
        for style, face in (("Mode.TRadiobutton", "Mode.face"), ("ModeOn.TRadiobutton", "ModeOn.face")):
            skin.style.layout(style, [(face, {"sticky": "nswe", "children": [
                ("Radiobutton.padding", {"sticky": "nswe", "children": [("Radiobutton.label", {"sticky": "nswe"})]})]})])
            skin.style.configure(style, padding=(px(13), px(6)), foreground=c["dim"], background=c["panel"])
            skin.style.map(style, foreground=[("selected", c["ink"]), ("active", c["text"])], background=[])
        self.mode = tk.StringVar(value="spaces")
        self.invisible = tk.BooleanVar(value=False)
        bar = ttk.Frame(frame, style="Panel.TFrame", padding=px(5))
        bar.grid(row=0, column=0, columnspan=2, sticky="w")
        self.modes = {}
        for name in ("spaces", "trim", "collapse", "tabs", "all"):
            self.modes[name] = ttk.Radiobutton(bar, text=self.text[name], value=name, variable=self.mode, command=self.refresh)
            self.modes[name].pack(side="left", padx=(0, 0 if name == "all" else px(2)))

        self._switch(ttk, frame).grid(row=1, column=0, columnspan=2, sticky="w", pady=(px(12), px(14)))
        self.before = self._pane(tk, ttk, frame, 0, self.text["before"])
        self.after = self._pane(tk, ttk, frame, 1, self.text["after"])
        self.after.configure(state="disabled")
        self.before.tag_configure("gone", background=c["mark"])
        self.before.tag_raise("sel")
        self.before.bind("<<Modified>>", self._typed)
        self.hint = ttk.Label(self.before, text=self.text["hint"], style="PanelDim.TLabel", cursor="xterm",
                              font=(skin.mono, 11))
        self.hint.bind("<Button-1>", lambda _e: self.before.focus_set())

        buttons = ttk.Frame(frame)
        buttons.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(px(16), 0))
        ttk.Button(buttons, text=self.text["open"], command=self.open).pack(side="left")
        self.copy_button = ttk.Button(buttons, text=self.text["copy"], command=self.copy, style="Accent.TButton")
        self.copy_button.pack(side="right")
        self.save_button = ttk.Button(buttons, text=self.text["save"], command=self.save)
        self.save_button.pack(side="right", padx=px(8))
        self.status = ttk.Label(buttons)
        self.status.pack(side="left", padx=px(14))
        self.refresh()
        choices = sum(button.winfo_reqwidth() for button in self.modes.values()) + 4 * px(2) + 2 * px(5)
        root.minsize(max(px(740), choices + px(40)), px(440))  # never so narrow that a choice is cut off
        self.before.focus_set()

    def _switch(self, ttk, frame):
        """The check box as an on/off switch."""
        skin, c = self.skin, self.skin.c
        pictures = []
        for on in (False, True):
            track = rounded_png(skin.px(20), skin.px(10), c["accent"] if on else c["thumb"])
            knob = rounded_png(skin.px(14), skin.px(7), c["ink"] if on else c["panel"])
            pictures.append(skin.pill(track, knob, on))
        skin.style.element_create("Switch.indicator", "image", pictures[0], ("selected", pictures[1]), sticky="")
        skin.style.layout("Switch.TCheckbutton", [("Checkbutton.padding", {"sticky": "nswe", "children": [
            ("Switch.indicator", {"side": "left", "sticky": ""}),
            ("Checkbutton.focus", {"side": "left", "sticky": "w", "children": [("Checkbutton.label", {"sticky": "nswe"})]})]})])
        skin.style.configure("Switch.TCheckbutton", padding=(skin.px(2), skin.px(2)), foreground=c["text"], focuscolor=c["ring"])
        skin.style.map("Switch.TCheckbutton", background=[])
        return ttk.Checkbutton(frame, text=self.text["invisible"], variable=self.invisible, command=self.refresh,
                               style="Switch.TCheckbutton")

    def _pane(self, tk, ttk, frame, column: int, title: str):
        skin, c = self.skin, self.skin.c
        px = skin.px
        box = ttk.Frame(frame, style="Panel.TFrame", padding=(px(4), px(12), px(4), px(8)))
        box.grid(row=2, column=column, sticky="nsew", padx=(0, px(7)) if column == 0 else (px(7), 0))
        ttk.Label(box, text=title, style="PanelDim.TLabel").pack(anchor="w", padx=px(12), pady=(0, px(4)))
        inner = ttk.Frame(box, style="Inner.TFrame")
        inner.pack(fill="both", expand=True)
        text = tk.Text(inner, width=10, height=8, wrap="word", undo=True, font=(skin.mono, 11),
                       padx=px(12), pady=px(4), spacing3=px(3), background=c["panel"], foreground=c["text"],
                       insertbackground=c["text"], insertwidth=px(2),
                       selectbackground=c["select"], selectforeground=c["text"], borderwidth=0, highlightthickness=0)
        text.pack(fill="both", expand=True)
        skin.bar(inner, text)
        return text

    def _typed(self, _event=None) -> None:
        if self.before.edit_modified():
            self.before.edit_modified(False)
            self.refresh()

    def _mark(self, source: str, cleaned: str, mode: str) -> None:
        """Show in the left text what is taken out."""
        self.before.tag_remove("gone", "1.0", "end")
        if len(source) > MARK_LIMIT or max(map(len, source.split("\n"))) > MARK_LINE:
            return
        wide = self.skin.tk.TkVersion < 9  # Tk 8 gives an emoji two columns
        places: list[str] = []
        line, seen, column = 1, 0, 0
        for start, end in removed_ranges(source, cleaned, mode):
            for place in (start, end):
                passed = source[seen:place]
                if "\n" in passed:
                    line += passed.count("\n")
                    passed, column = passed[passed.rindex("\n") + 1:], 0
                column += len(passed) + (sum(char > "\uffff" for char in passed) if wide else 0)
                seen = place
                places.append(f"{line}.{column}")
        if places:
            self.before.tag_add("gone", *places)

    def say(self, message: str, tone: str = "dim") -> None:
        self.status.configure(text=message, foreground=self.skin.c[tone])

    def result(self) -> str:
        return self.after.get("1.0", "end-1c")

    def refresh(self) -> None:
        source = self.before.get("1.0", "end-1c")
        cleaned, removed = clean_text(source, self.mode.get(), self.invisible.get())
        self.after.configure(state="normal")
        self.after.replace("1.0", "end", cleaned)
        self.after.configure(state="disabled")
        self._mark(source, cleaned, self.mode.get())
        if source:
            self.hint.place_forget()
        else:
            self.hint.place(x=self.skin.px(3), y=0)  # beside the cursor, not on it
        for name, button in self.modes.items():
            button.configure(style="ModeOn.TRadiobutton" if name == self.mode.get() else "Mode.TRadiobutton")
        for button in (self.copy_button, self.save_button):
            button.state(["!disabled" if cleaned else "disabled"])
        key = "empty" if not source else "none" if removed == 0 else "one" if removed == 1 else "removed"
        self.say(self.text[key].format(n=removed), "text" if removed else "dim")

    def load(self, path: Path) -> None:
        if path.stat().st_size > WINDOW_LIMIT:
            self.say(self.text["big"], "bad")
            return
        encoding = detect_encoding(path)
        with open(path, encoding=encoding, newline="") as f:
            text = f.read()
        self.source, self.encoding = path, encoding
        self.newline = "\r\n" if "\r\n" in text else "\n"
        self.before.replace("1.0", "end", text.replace("\r\n", "\n"))
        self.refresh()

    def write(self, path: Path) -> None:
        with open(path, "w", encoding=self.encoding, newline=self.newline) as f:
            f.write(self.result())
        self.say(self.text["saved"].format(name=path.name), "good")

    def _types(self) -> list[tuple[str, str]]:
        return [(self.text["files"], "*.txt *.csv *.md *.log *.json"), (self.text["every"], "*.*")]

    def _try(self, action, name: str) -> None:
        if not name:
            return
        try:
            action(Path(name))
        except (OSError, UnicodeError) as e:
            self.say(self.text["failed"].format(why=getattr(e, "strerror", None) or e), "bad")

    def open(self) -> None:
        from tkinter import filedialog
        self._try(self.load, filedialog.askopenfilename(parent=self.root, filetypes=self._types()))

    def save(self) -> None:
        from tkinter import filedialog
        name = default_output(self.source or Path("text.txt")).name
        self._try(self.write, filedialog.asksaveasfilename(parent=self.root, initialfile=name, defaultextension=".txt",
                                                           filetypes=self._types()))

    def copy(self) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(self.result())
        self.say(self.text["copied"], "good")


def open_window(file: str = "") -> int:
    try:
        import tkinter as tk
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # sharp text on scaled screens
        root = tk.Tk()
    except Exception as e:  # no tkinter, or no screen to show it on
        print(f"The window could not be opened ({e}). Give a file name instead, for example: deletespace notes.txt",
              file=sys.stderr)
        return 2
    if getattr(sys, "frozen", False):
        root.iconbitmap(default=sys.executable)  # DeleteSpace.exe carries its own icon
    root.withdraw()  # shown when it is complete, so it does not flash up unstyled
    window = Window(root, window_language())
    root.geometry(f"{window.skin.px(940)}x{window.skin.px(600)}")
    root.deiconify()
    window._try(window.load, file)
    root.mainloop()
    return 0


def main(argv: list[str] | None = None) -> int:
    given = sys.argv[1:] if argv is None else argv
    if not given:
        return open_window()
    if sys.stdout is None:  # DeleteSpace.exe has no console: a file dropped on it opens in the window
        return open_window(given[0])
    parser = argparse.ArgumentParser(
        description="Remove spaces from text files. The original is not changed unless you use --in-place.",
        epilog="Started without any arguments, it opens a window you can paste text into.")
    parser.add_argument("inputs", nargs="+", metavar="FILE",
                        help="text files to clean; wildcards like *.txt work, - reads from standard input")
    out = parser.add_mutually_exclusive_group()
    out.add_argument("-o", "--output",
                     help="where to save the result, - for standard output (default: <input>_nospace<ext>; one input only)")
    out.add_argument("-i", "--in-place", action="store_true",
                     help="overwrite the input files; a copy is kept as <file>.bak")
    out.add_argument("-n", "--dry-run", action="store_true", help="only count what would be removed, change nothing")
    parser.add_argument("--no-backup", action="store_true", help="with --in-place, do not keep a .bak copy")
    what = parser.add_mutually_exclusive_group()
    what.add_argument("--all", dest="mode", action="store_const", const="all",
                      help="remove tabs and line breaks too, not only spaces")
    what.add_argument("--trim", dest="mode", action="store_const", const="trim",
                      help="only remove spaces and tabs at the start and end of each line")
    what.add_argument("--collapse", dest="mode", action="store_const", const="collapse",
                      help="turn every run of spaces and tabs into a single space")
    what.add_argument("--tabs", dest="mode", action="store_const", const="tabs", help="only remove tabs")
    parser.set_defaults(mode="spaces")
    parser.add_argument("--invisible", action="store_true",
                        help="also handle non-breaking spaces and zero-width characters "
                             "(common in text copied from Word or the web)")
    parser.add_argument("--encoding", help="the files' encoding, e.g. utf-8 or cp1254 (default: detected per file)")
    parser.add_argument("-q", "--quiet", action="store_true", help="only print errors")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args(argv)

    inputs = expand_inputs(args.inputs)
    if args.output and len(inputs) > 1:
        parser.error("-o/--output works with a single input file; use --in-place for several")
    if args.no_backup and not args.in_place:
        parser.error("--no-backup only makes sense with --in-place")
    if args.encoding:
        try:
            codecs.lookup(args.encoding)
        except LookupError:
            print(f"Unknown encoding: {args.encoding}", file=sys.stderr)
            return 1

    def report(message: str, to_stderr: bool = False) -> None:
        if not args.quiet:
            print(message, file=sys.stderr if to_stderr else sys.stdout)

    failed = False
    for item in inputs:
        if item == "-":
            if args.in_place:
                print("--in-place cannot be used with standard input (-)", file=sys.stderr)
                failed = True
                continue
            src = _stdio(sys.stdin, args.encoding or "utf-8-sig")
            if args.dry_run:
                report(f"stdin: would remove {chars(clean_lines(src, args.mode, args.invisible))}")
            elif args.output and args.output != "-":
                with open(args.output, "w", encoding=args.encoding or "utf-8", newline="") as dst:
                    removed = clean_lines(src, args.mode, args.invisible, dst.write)
                report(f"Removed {chars(removed)}. Saved to: {args.output}")
            else:
                dst = _stdio(sys.stdout, args.encoding or "utf-8")
                clean_lines(src, args.mode, args.invisible, dst.write)
                dst.flush()
                dst.detach()
            src.detach()
            continue

        source = Path(item)
        if not source.is_file():
            print(f"File not found: {source}", file=sys.stderr)
            failed = True
            continue
        encoding = args.encoding or detect_encoding(source)
        try:
            if args.dry_run:
                report(f"{source}: would remove {chars(count_file(source, encoding, args.mode, args.invisible))}")
            elif args.in_place:
                backup = None if args.no_backup else source.with_name(source.name + ".bak")
                removed = clean_file(source, source, encoding, args.mode, args.invisible, backup, skip_unchanged=True)
                if removed == 0:
                    report(f"{source}: nothing to remove, left unchanged")
                else:
                    report(f"{source}: removed {chars(removed)}" + (f" (backup: {backup.name})" if backup else ""))
            elif args.output == "-":
                with open(source, encoding=encoding, newline="") as src:
                    dst = _stdio(sys.stdout, encoding)
                    clean_lines(src, args.mode, args.invisible, dst.write)
                    dst.flush()
                    dst.detach()
            else:
                output = Path(args.output) if args.output else default_output(source)
                removed = clean_file(source, output, encoding, args.mode, args.invisible)
                report(f"Removed {chars(removed)}. Saved to: {output}")
        except UnicodeError:
            print(f"{source} is not valid {encoding}. Try another --encoding, e.g. --encoding cp1254.", file=sys.stderr)
            failed = True
        except OSError as e:
            print(f"{source}: {e.strerror or e}", file=sys.stderr)
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
