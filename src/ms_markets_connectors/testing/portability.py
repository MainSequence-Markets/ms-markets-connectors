"""Static install guard for provider source and portable workflow templates."""

import re
from collections.abc import Iterable
from pathlib import Path

_LITERAL = re.compile(
    r"(?i)(?<![a-f0-9])(?:[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}|[a-f0-9]{32})(?![a-f0-9])"
    r"|0x[a-f0-9]{40}\b"
    r"|https?://[^\s/'\"]*\.main-sequence\.app\b"
)


def assert_portable_sources(paths: Iterable[Path]) -> None:
    """Check selected text inputs, excluding fixtures, locks and deployment overlays.

    Give at least one source file. Report only file and line numbers so that
    accidentally embedded identifiers are not copied into CI logs.
    """
    sources = list(paths)
    if not sources:
        raise AssertionError("No portable source files selected")
    failures = [
        f"{path}:{line_number}"
        for path in sources
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if _LITERAL.search(line)
    ]
    if failures:
        raise AssertionError("Installation-specific literals in " + ", ".join(failures))


if __name__ == "__main__":
    import sys

    assert_portable_sources(Path(arg) for arg in sys.argv[1:])
