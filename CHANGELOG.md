# Changelog

## [Unreleased]

## [1.2.0] - 2026-12-28

### Added
- **See what goes away:** the window marks the spaces that will be removed in your text (very long texts are cleaned without the marks).

### Changed
- **The window has a new look:** what to remove is chosen from one row of buttons, the text areas are clean cards, and dark or light colours follow your Windows setting. Still one file, still no packages needed.

## [1.1.0] - 2026-12-28

### Added
- **DeleteSpace.exe:** a single Windows program that needs no Python. Double-click it for the window, or drop a text file on it.
- **A window:** started without arguments (or with a double-click), DeleteSpace opens a window. Paste text or open a file, pick what to remove and copy or save the result. In English and Turkish.

## [1.0.0] - 2026-12-23

### Added
- `--trim`, `--collapse` and `--tabs` modes, and `--invisible` for no-break and zero-width spaces.
- Several files at once and `*.txt` style wildcards, also on Windows.
- `-` for standard input/output, so the tool works in pipes.
- `--in-place` with `.bak` copies (`--no-backup` to skip them), `--dry-run`, `--quiet` and `--version`.
- `pyproject.toml`: install with pipx to get a `deletespace` command.
- Tests on Windows, Linux and macOS, ruff lint.

### Fixed
- Files saved as Turkish Windows "ANSI" (cp1254) no longer crash; the encoding is detected and kept. A UTF-8 byte order mark is kept too.
- The tool started with a TypeError on Python 3.9 although the README listed 3.9 as supported.

### Changed
- Files are processed line by line and written through a temporary file, so big files use little memory and an error never leaves a half-written file.
