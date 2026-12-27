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
import codecs
import glob
import io
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

__version__ = "1.1.0"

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
        "title": "DeleteSpace", "before": "Your text", "after": "Result",
        "spaces": "All spaces", "trim": "Start and end of lines", "collapse": "Repeated spaces", "tabs": "Tabs",
        "all": "Everything, line breaks too", "invisible": "Invisible characters too (text copied from Word or the web)",
        "open": "Open file…", "save": "Save result…", "copy": "Copy result", "empty": "Paste or type some text on the left.",
        "removed": "{n} characters removed", "one": "1 character removed", "none": "Nothing to remove", "copied": "Copied.",
        "saved": "Saved: {name}", "big": "This file is larger than 5 MB. Use the command line for it.",
        "failed": "Could not open or save the file: {why}", "files": "Text files", "every": "All files",
    },
    "tr": {
        "title": "DeleteSpace", "before": "Metnin", "after": "Sonuç",
        "spaces": "Bütün boşluklar", "trim": "Satır başı ve sonu", "collapse": "Art arda boşluklar", "tabs": "Sekmeler",
        "all": "Hepsi, satır sonları da", "invisible": "Görünmez karakterler de (Word'den ya da siteden kopyalanan metin)",
        "open": "Dosya aç…", "save": "Sonucu kaydet…", "copy": "Sonucu kopyala", "empty": "Sol tarafa metin yapıştır ya da yaz.",
        "removed": "{n} karakter silindi", "one": "1 karakter silindi", "none": "Silinecek bir şey yok", "copied": "Kopyalandı.",
        "saved": "Kaydedildi: {name}", "big": "Bu dosya 5 MB'tan büyük. Onun için komut satırını kullan.",
        "failed": "Dosya açılamadı ya da kaydedilemedi: {why}", "files": "Metin dosyaları", "every": "Bütün dosyalar",
    },
}
WINDOW_LIMIT = 5 << 20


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


class Window:
    """Paste text on the left, read the cleaned text on the right. A file is only written with Save."""

    def __init__(self, root, language: str) -> None:
        import tkinter as tk
        from tkinter import ttk

        self.root, self.text = root, WINDOW_TEXT[language]
        self.source: Path | None = None
        self.encoding, self.newline = "utf-8", os.linesep
        root.title(self.text["title"])
        root.minsize(640, 420)
        frame = ttk.Frame(root, padding=14)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure((0, 1), weight=1, uniform="panes")
        frame.rowconfigure(3, weight=1)

        self.mode = tk.StringVar(value="spaces")
        self.invisible = tk.BooleanVar(value=False)
        modes = ttk.Frame(frame)
        modes.grid(row=0, column=0, columnspan=2, sticky="w")
        for name in ("spaces", "trim", "collapse", "tabs", "all"):
            ttk.Radiobutton(modes, text=self.text[name], value=name, variable=self.mode,
                            command=self.refresh).pack(side="left", padx=(0, 14))
        ttk.Checkbutton(frame, text=self.text["invisible"], variable=self.invisible,
                        command=self.refresh).grid(row=1, column=0, columnspan=2, sticky="w", pady=(6, 12))

        self.before = self._pane(tk, ttk, frame, 0, self.text["before"])
        self.after = self._pane(tk, ttk, frame, 1, self.text["after"])
        self.after.configure(state="disabled")
        self.before.bind("<<Modified>>", self._typed)

        buttons = ttk.Frame(frame)
        buttons.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        ttk.Button(buttons, text=self.text["open"], command=self.open).pack(side="left")
        self.save_button = ttk.Button(buttons, text=self.text["save"], command=self.save)
        self.save_button.pack(side="right")
        self.copy_button = ttk.Button(buttons, text=self.text["copy"], command=self.copy)
        self.copy_button.pack(side="right", padx=8)
        self.status = ttk.Label(buttons)
        self.status.pack(side="left", padx=12)
        self.refresh()
        self.before.focus_set()

    def _pane(self, tk, ttk, frame, column: int, title: str):
        pad = (0, 6) if column == 0 else (6, 0)
        ttk.Label(frame, text=title).grid(row=2, column=column, sticky="w", padx=pad)
        box = ttk.Frame(frame)
        box.grid(row=3, column=column, sticky="nsew", padx=pad, pady=(4, 0))
        font = ("Consolas", 11) if sys.platform == "win32" else "TkFixedFont"
        text = tk.Text(box, width=10, height=8, wrap="word", undo=True, font=font, padx=8, pady=6)
        bar = ttk.Scrollbar(box, command=text.yview)
        text.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        text.pack(side="left", fill="both", expand=True)
        return text

    def _typed(self, _event=None) -> None:
        if self.before.edit_modified():
            self.before.edit_modified(False)
            self.refresh()

    def result(self) -> str:
        return self.after.get("1.0", "end-1c")

    def refresh(self) -> None:
        source = self.before.get("1.0", "end-1c")
        cleaned, removed = clean_text(source, self.mode.get(), self.invisible.get())
        self.after.configure(state="normal")
        self.after.replace("1.0", "end", cleaned)
        self.after.configure(state="disabled")
        for button in (self.copy_button, self.save_button):
            button.state(["!disabled" if cleaned else "disabled"])
        key = "empty" if not source else "none" if removed == 0 else "one" if removed == 1 else "removed"
        self.status.configure(text=self.text[key].format(n=removed))

    def load(self, path: Path) -> None:
        if path.stat().st_size > WINDOW_LIMIT:
            self.status.configure(text=self.text["big"])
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
        self.status.configure(text=self.text["saved"].format(name=path.name))

    def _types(self) -> list[tuple[str, str]]:
        return [(self.text["files"], "*.txt *.csv *.md *.log *.json"), (self.text["every"], "*.*")]

    def _try(self, action, name: str) -> None:
        if not name:
            return
        try:
            action(Path(name))
        except (OSError, UnicodeError) as e:
            self.status.configure(text=self.text["failed"].format(why=getattr(e, "strerror", None) or e))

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
        self.status.configure(text=self.text["copied"])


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
    root.geometry("860x560")
    window = Window(root, window_language())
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
