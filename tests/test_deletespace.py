import io
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import deletespace as ds  # noqa: E402


def run(*args: str) -> int:
    return ds.main(list(args))


# ---------- clean_line ----------

@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("spaces", "ab\t\tc\r\n"),
        ("all", "abc"),
        ("trim", "a b\t\tc\r\n"),
        ("collapse", " a b c \r\n"),
        ("tabs", "  a bc  \r\n"),
    ],
)
def test_modes(mode, expected):
    assert ds.clean_line("  a b\t\tc  \r\n", mode) == expected


@pytest.mark.parametrize("ending", ["\n", "\r\n", "\r", ""])
def test_line_endings_are_kept(ending):
    assert ds.clean_line("a b" + ending) == "ab" + ending


def test_invisible_spaces():
    text = "a\u00a0b\u200bc\u202fd\ufeffe"
    assert ds.clean_line(text) == text  # untouched without --invisible
    assert ds.clean_line(text, invisible=True) == "abcde"
    assert ds.clean_line("a\u00a0\u00a0b", "collapse", invisible=True) == "a b"


def test_unknown_mode():
    with pytest.raises(ValueError):
        ds.clean_line("a", "nope")


# ---------- encodings ----------

def test_utf8(tmp_path):
    src = tmp_path / "a.txt"
    src.write_bytes("ı ş\n".encode())
    assert run(str(src)) == 0
    assert (tmp_path / "a_nospace.txt").read_bytes() == "ış\n".encode()


def test_utf8_bom_is_kept(tmp_path):
    src = tmp_path / "bom.txt"
    src.write_bytes(b"\xef\xbb\xbfa b\r\n")
    assert ds.detect_encoding(src) == "utf-8-sig"
    assert run(str(src)) == 0
    assert (tmp_path / "bom_nospace.txt").read_bytes() == b"\xef\xbb\xbfab\r\n"


def test_turkish_ansi(tmp_path):
    src = tmp_path / "tr.txt"
    src.write_bytes("ışık güzel\r\nçok iyi\r\n".encode("cp1254"))
    assert ds.detect_encoding(src) == "cp1254"
    assert run(str(src)) == 0
    assert (tmp_path / "tr_nospace.txt").read_bytes() == "ışıkgüzel\r\nçokiyi\r\n".encode("cp1254")


def test_utf16(tmp_path):
    src = tmp_path / "u16.txt"
    src.write_bytes("a b\n".encode("utf-16"))
    assert ds.detect_encoding(src) == "utf-16"
    assert run(str(src)) == 0
    assert (tmp_path / "u16_nospace.txt").read_bytes().decode("utf-16") == "ab\n"


def test_wrong_encoding_gives_a_message(tmp_path, capsys):
    src = tmp_path / "tr.txt"
    src.write_bytes("ışık".encode("cp1254"))
    assert run(str(src), "--encoding", "utf-8") == 1
    assert "--encoding cp1254" in capsys.readouterr().err
    assert not list(tmp_path.glob("*.tmp")) and not list(tmp_path.glob(".*.tmp"))


def test_unknown_encoding(tmp_path, capsys):
    src = tmp_path / "a.txt"
    src.write_text("a b")
    assert run(str(src), "--encoding", "nope") == 1
    assert "Unknown encoding" in capsys.readouterr().err


# ---------- files ----------

def test_output_option_and_original_untouched(tmp_path):
    src = tmp_path / "a.txt"
    src.write_bytes(b"a b\n")
    out = tmp_path / "clean.txt"
    assert run(str(src), "-o", str(out)) == 0
    assert out.read_bytes() == b"ab\n"
    assert src.read_bytes() == b"a b\n"


def test_output_can_be_the_input(tmp_path):
    src = tmp_path / "a.txt"
    src.write_bytes(b"a b\n")
    assert run(str(src), "-o", str(src)) == 0
    assert src.read_bytes() == b"ab\n"


def test_empty_and_whitespace_only_files(tmp_path):
    empty = tmp_path / "empty.txt"
    empty.write_bytes(b"")
    blank = tmp_path / "blank.txt"
    blank.write_bytes(b"   \n \n")
    assert run(str(empty), str(blank), "--in-place") == 0
    assert empty.read_bytes() == b""
    assert blank.read_bytes() == b"\n\n"


def test_all_removes_line_breaks(tmp_path):
    src = tmp_path / "a.txt"
    src.write_bytes(b"a b\r\nc\td\n")
    assert run(str(src), "--all") == 0
    assert (tmp_path / "a_nospace.txt").read_bytes() == b"abcd"


def test_modes_exclude_each_other(tmp_path):
    src = tmp_path / "a.txt"
    src.write_text("a")
    with pytest.raises(SystemExit):
        run(str(src), "--trim", "--collapse")


def test_missing_file_does_not_stop_others(tmp_path, capsys):
    src = tmp_path / "a.txt"
    src.write_bytes(b"a b\n")
    assert run(str(tmp_path / "missing.txt"), str(src)) == 1
    assert "File not found" in capsys.readouterr().err
    assert (tmp_path / "a_nospace.txt").read_bytes() == b"ab\n"


def test_wildcards(tmp_path, monkeypatch):
    for name in ("a.txt", "b.txt", "c.md"):
        (tmp_path / name).write_bytes(b"x y\n")
    monkeypatch.chdir(tmp_path)
    assert run("*.txt", "--in-place", "--no-backup") == 0
    assert (tmp_path / "a.txt").read_bytes() == b"xy\n"
    assert (tmp_path / "b.txt").read_bytes() == b"xy\n"
    assert (tmp_path / "c.md").read_bytes() == b"x y\n"


def test_output_with_several_files_is_refused(tmp_path):
    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    a.write_text("a")
    b.write_text("b")
    with pytest.raises(SystemExit):
        run(str(a), str(b), "-o", str(tmp_path / "out.txt"))


# ---------- in place / dry run ----------

def test_in_place_keeps_a_backup(tmp_path):
    src = tmp_path / "a.txt"
    src.write_bytes(b"a b\n")
    assert run(str(src), "-i") == 0
    assert src.read_bytes() == b"ab\n"
    assert (tmp_path / "a.txt.bak").read_bytes() == b"a b\n"


def test_in_place_without_backup(tmp_path):
    src = tmp_path / "a.txt"
    src.write_bytes(b"a b\n")
    assert run(str(src), "-i", "--no-backup") == 0
    assert not (tmp_path / "a.txt.bak").exists()


def test_in_place_leaves_clean_files_alone(tmp_path, capsys):
    src = tmp_path / "a.txt"
    src.write_bytes(b"ab\n")
    before = src.stat().st_mtime_ns
    assert run(str(src), "-i") == 0
    assert src.stat().st_mtime_ns == before
    assert not (tmp_path / "a.txt.bak").exists()
    assert "left unchanged" in capsys.readouterr().out


def test_no_backup_needs_in_place(tmp_path):
    src = tmp_path / "a.txt"
    src.write_text("a")
    with pytest.raises(SystemExit):
        run(str(src), "--no-backup")


def test_dry_run_changes_nothing(tmp_path, capsys):
    src = tmp_path / "a.txt"
    src.write_bytes(b"a b  c\n")
    assert run(str(src), "--dry-run") == 0
    assert "would remove 3 characters" in capsys.readouterr().out
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.txt"]


def test_quiet(tmp_path, capsys):
    src = tmp_path / "a.txt"
    src.write_bytes(b"a b\n")
    assert run(str(src), "-q") == 0
    assert capsys.readouterr().out == ""


# ---------- standard input / output ----------

class FakeStdio:
    def __init__(self, data: bytes = b""):
        self.buffer = io.BytesIO(data)


def test_stdin_to_stdout(monkeypatch):
    fake_in, fake_out = FakeStdio(b"a b\r\nc d\n"), FakeStdio()
    monkeypatch.setattr(sys, "stdin", fake_in)
    monkeypatch.setattr(sys, "stdout", fake_out)
    assert run("-") == 0
    assert fake_out.buffer.getvalue() == b"ab\r\ncd\n"


def test_stdin_to_file(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "stdin", FakeStdio(b"a  b\n"))
    out = tmp_path / "out.txt"
    assert run("-", "--collapse", "-o", str(out), "-q") == 0
    assert out.read_bytes() == b"a b\n"


def test_file_to_stdout(monkeypatch, tmp_path):
    src = tmp_path / "tr.txt"
    src.write_bytes("ş ı\n".encode("cp1254"))
    fake_out = FakeStdio()
    monkeypatch.setattr(sys, "stdout", fake_out)
    assert run(str(src), "-o", "-") == 0
    assert fake_out.buffer.getvalue() == "şı\n".encode("cp1254")


def test_stdin_cannot_be_edited_in_place(monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", FakeStdio(b"a b"))
    assert run("-", "-i") == 1
    assert "--in-place" in capsys.readouterr().err


# ---------- the window ----------

@pytest.mark.parametrize(
    ("mode", "expected", "removed"),
    [("spaces", "ab\nc\td\n", 3), ("all", "abcd", 6), ("trim", "a b\nc\td\n", 2), ("tabs", "a b \n cd\n", 1)],
)
def test_clean_text(mode, expected, removed):
    assert ds.clean_text("a b \n c\td\n", mode) == (expected, removed)


def test_both_languages_have_every_text():
    assert ds.WINDOW_TEXT["en"].keys() == ds.WINDOW_TEXT["tr"].keys()


@pytest.fixture
def window(request):
    tk = pytest.importorskip("tkinter")
    for attempt in range(5):  # creating Tk many times in one process fails now and then on Windows
        try:
            root = tk.Tk()
            break
        except tk.TclError:
            if attempt == 4:
                pytest.skip("no screen")
            time.sleep(0.2)
    root.withdraw()
    yield ds.Window(root, getattr(request, "param", "en"))
    root.destroy()


def test_window_cleans_while_typing(window):
    assert "disabled" in window.copy_button.state()
    window.before.insert("1.0", "a  b c")
    window.root.update()
    assert window.result() == "abc"
    assert window.status.cget("text") == "3 characters removed"
    window.mode.set("collapse")
    window.refresh()
    assert window.result() == "a b c"
    assert window.status.cget("text") == "1 character removed"
    assert "disabled" not in window.copy_button.state()


def test_window_keeps_encoding_and_line_endings(window, tmp_path):
    source, target = tmp_path / "not.txt", tmp_path / "out.txt"
    source.write_bytes("ş ı\r\nğ x\r\n".encode("cp1254"))
    window.load(source)
    window.write(target)
    assert target.read_bytes() == "şı\r\nğx\r\n".encode("cp1254")
    assert source.read_bytes() == "ş ı\r\nğ x\r\n".encode("cp1254")


def test_window_reports_a_file_it_cannot_write(window, tmp_path):
    window.before.insert("1.0", "a b")
    window.refresh()
    window._try(window.write, str(tmp_path / "missing" / "x.txt"))
    assert window.status.cget("text").startswith("Could not open or save")


def test_no_arguments_opens_the_window(monkeypatch):
    monkeypatch.setattr(ds, "open_window", lambda: 7)
    assert ds.main([]) == 7


def test_the_program_without_a_console_opens_the_file_in_the_window(monkeypatch):
    opened = []
    monkeypatch.setattr(ds, "open_window", lambda file="": opened.append(file) or 0)
    assert ds.main([]) == 0
    with monkeypatch.context() as m:
        m.setattr(ds.sys, "stdout", None)
        assert ds.main(["notes.txt", "other.txt"]) == 0
    assert opened == ["", "notes.txt"]


@pytest.mark.parametrize("mode", ds.MODES)
def test_marks_cover_exactly_what_is_removed(mode):
    source = "  a  b\tc \t\n\n d\u00a0e\u200bf  \r\ng"
    cleaned, removed = ds.clean_text(source, mode, invisible=True)
    ranges = ds.removed_ranges(source, cleaned, mode)
    assert sum(end - start for start, end in ranges) == removed
    kept = "".join(source[a:b] for a, b in zip([0] + [e for _, e in ranges], [s for s, _ in ranges] + [len(source)]))
    assert "".join(kept.split()) == "".join(cleaned.split())


def test_a_removed_tab_is_marked_and_not_the_space_beside_it():
    for source, tab in (("a\t b", 1), ("a \tb", 2)):
        cleaned, _ = ds.clean_text(source, "tabs")
        assert ds.removed_ranges(source, cleaned, "tabs") == [(tab, tab + 1)]


def test_window_marks_what_goes_away_after_an_emoji(window):
    window.before.insert("1.0", "a\n\U0001f600 a")
    window.root.update()
    first, last = window.before.tag_ranges("gone")
    assert window.before.get(first, last) == " "


@pytest.mark.parametrize("dark", [True, False])
def test_colours_can_be_read(dark):
    def light(colour):
        parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        parts = [p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts]
        return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]

    def contrast(a, b):
        a, b = sorted((light(a), light(b)))
        return (b + 0.05) / (a + 0.05)
    c = ds.COLOURS["dark" if dark else "light"]
    for text, behind in (("text", "back"), ("text", "panel"), ("text", "button"), ("dim", "back"), ("dim", "panel"),
                         ("ink", "accent"),
                         ("text", "mark"), ("text", "select"), ("good", "back"), ("bad", "back")):
        assert contrast(c[text], c[behind]) >= 4.5, (text, behind)


@pytest.mark.parametrize("window", ["en", "tr"], indirect=True)
def test_no_choice_is_cut_off_in_the_smallest_window(window):
    window.root.update()
    bar = window.modes["all"].master
    assert window.root.minsize()[0] >= bar.winfo_reqwidth() + window.skin.px(40)
