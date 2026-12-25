"""The command overview in README and in ``jd help`` must not drift."""

import io
import unittest
from pathlib import Path

from rich.console import Console

from jdsh import arguments, rendering

README = Path(__file__).resolve().parents[1] / "README.md"


def _rows(panel):
    """Panel body lines with borders and column padding removed."""
    lines = panel.splitlines()
    top = next(i for i, line in enumerate(lines) if line.startswith("╭"))
    bottom = next(i for i, line in enumerate(lines) if line.startswith("╰"))
    rows = (" ".join(line.strip("│").split()) for line in lines[top + 1:bottom])
    return [row for row in rows if row]


def _help_output(width):
    output = io.StringIO()
    # Plain output regardless of FORCE_COLOR, TTY_COMPATIBLE or the platform.
    rendering.print_help(console=Console(
        file=output, width=width, color_system=None,
        force_terminal=False, legacy_windows=False))
    return output.getvalue()


def _help_rows():
    # Wide enough that no row wraps.
    return _rows(_help_output(240))


class CommandOverviewTests(unittest.TestCase):
    def test_help_lists_every_command(self):
        _, commands = arguments._build_parser_with_commands()
        rows = _help_rows()
        for name, parser in commands.items():
            if parser.prog != "jd " + name:  # alias
                continue
            with self.subTest(command=name):
                self.assertTrue(any(
                    row.split()[0] == name
                    or row.startswith((name + " / ", "enable / " + name + " "))
                    for row in rows))

    def test_help_is_not_truncated_on_a_narrow_terminal(self):
        for width in (80, 60):
            with self.subTest(width=width):
                self.assertNotIn("\u2026", _help_output(width))
        words = {word for row in _rows(_help_output(80)) for word in row.split()}
        _, commands = arguments._build_parser_with_commands()
        for name in commands:
            with self.subTest(command=name):
                self.assertTrue({name, "(" + name + ")"} & words)

    def test_readme_overview_matches_help(self):
        section = README.read_text(encoding="utf-8").split("### Commands Overview", 1)[1]
        self.assertEqual(_rows(section), _help_rows())


if __name__ == "__main__":
    unittest.main()
