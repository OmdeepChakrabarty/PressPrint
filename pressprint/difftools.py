"""Unified-diff parsing used by git history ingestion, GitHub PRs and pasted diffs."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_HUNK_RE = re.compile(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


@dataclass
class Hunk:
    """One hunk of a unified diff, keeping only added lines."""

    old_start: int
    new_start: int
    header: str
    added_lines: list[str] = field(default_factory=list)
    removed_lines: list[str] = field(default_factory=list)

    @property
    def added_text(self) -> str:
        return "\n".join(self.added_lines)

    @property
    def added_bytes(self) -> int:
        return len(self.added_text.encode("utf-8"))


@dataclass
class FileDiff:
    path: str
    hunks: list[Hunk] = field(default_factory=list)
    is_new: bool = False
    is_deleted: bool = False

    @property
    def added_text(self) -> str:
        return "\n".join(h.added_text for h in self.hunks if h.added_lines)

    @property
    def added_bytes(self) -> int:
        return len(self.added_text.encode("utf-8"))

    @property
    def added_line_count(self) -> int:
        return sum(len(h.added_lines) for h in self.hunks)


@dataclass
class Diff:
    files: list[FileDiff] = field(default_factory=list)

    @property
    def added_text(self) -> str:
        return "\n".join(f.added_text for f in self.files if f.added_text)

    @property
    def added_bytes(self) -> int:
        return len(self.added_text.encode("utf-8"))

    def files_touched(self) -> int:
        return len(self.files)


def _clean_path(raw: str) -> str:
    raw = raw.strip()
    if "\t" in raw:
        raw = raw.split("\t", 1)[0]
    if raw.startswith(("a/", "b/")):
        raw = raw[2:]
    if raw == "/dev/null":
        return ""
    return raw


def parse_unified_diff(text: str) -> Diff:
    """Parse a unified diff (git ``show``/``diff`` or GitHub API output).

    Handles added, modified, deleted and renamed files. Binary hunks are
    ignored implicitly because they carry no ``+`` lines.
    """
    diff = Diff()
    current: FileDiff | None = None
    current_hunk: Hunk | None = None
    in_hunk = False
    expect_old_header = False
    expect_new_header = False

    for raw_line in text.splitlines():
        line = raw_line

        if line.startswith("diff --git "):
            parts = line.split(" ")
            path = _clean_path(parts[-1]) if len(parts) >= 4 else ""
            current = FileDiff(path=path)
            diff.files.append(current)
            current_hunk = None
            in_hunk = False
            continue

        if line.startswith("--- "):
            expect_old_header = False
            if current is None:
                current = FileDiff(path=_clean_path(line[4:]))
                diff.files.append(current)
            elif not current.path:
                current.path = _clean_path(line[4:])
            if _clean_path(line[4:]) == "":
                current.is_new = True
            expect_new_header = True
            continue

        if line.startswith("+++ ") and expect_new_header:
            expect_new_header = False
            new_path = _clean_path(line[4:])
            if new_path == "":
                if current is not None:
                    current.is_deleted = True
            elif current is not None and (not current.path or current.path == ""):
                current.path = new_path
            elif current is not None and current.path != new_path and new_path:
                # Rename or prefix normalisation.
                current.path = new_path
            continue

        if line.startswith("new file mode"):
            if current is not None:
                current.is_new = True
            continue
        if line.startswith("deleted file mode"):
            if current is not None:
                current.is_deleted = True
            continue

        match = _HUNK_RE.match(line)
        if match:
            if current is None:
                current = FileDiff(path="")
                diff.files.append(current)
            old_start_match = re.match(r"^@@ -(\d+)", line)
            current_hunk = Hunk(
                old_start=int(old_start_match.group(1)) if old_start_match else 0,
                new_start=int(match.group(2)),
                header=line,
            )
            current.hunks.append(current_hunk)
            in_hunk = True
            continue

        if not in_hunk or current_hunk is None:
            continue

        if line.startswith("+"):
            current_hunk.added_lines.append(line[1:])
        elif line.startswith("-"):
            current_hunk.removed_lines.append(line[1:])
        elif line.startswith("\\"):
            continue
        elif line.startswith(" ") or line == "":
            continue
        else:
            # Metadata or next file section ended the hunk.
            in_hunk = False

    # Drop files with no usable path or no added text.
    diff.files = [f for f in diff.files if f.path]
    for f in diff.files:
        f.hunks = [h for h in f.hunks if h.added_lines]
    return diff
