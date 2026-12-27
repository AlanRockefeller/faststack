#!/usr/bin/env python3
"""Build GitHub Release title and notes for a FastStack tag.

WhatsNew.md has the highlights of each version and ChangeLog.md everything that
changed. The release page gets the highlights for the tag's base version and a
link to the full changelog; a version without highlights gets its whole
ChangeLog.md section instead. FastStack 1.7.0 and older show the first ten
lines of this text as their update notice, so the highlights come first.

Tags look like ``v1.6.8-build2`` (see build-release.sh): the ``-buildN``
counter is a rebuild of the *same* application version, so it never changes
which changelog section is used, and rebuilds after the first are labelled as
such so nobody reads them as a new version.

Used by .github/workflows/build-executables.yml; importable (and tested) as
tools.release_notes.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Reuse the shipping normalization so the release notes and the in-app update
# check can never disagree about which version a tag represents.
from faststack.updater import (  # noqa: E402
    CHANGELOG_FILE,
    WHATS_NEW_FILE,
    changelog_url_for_tag,
    normalize_version,
)

DOWNLOADS = """\
## Which file to download

| Computer | File |
| --- | --- |
| Windows, installer (recommended) | `FastStack-windows-x64-setup.exe` |
| Windows, portable: unzip and run, nothing is installed | `FastStack-windows-x64.zip` |
| Mac with Apple silicon (M1 or newer) | `FastStack-macos-arm64.zip` |
| Mac with an Intel processor | `FastStack-macos-x64.zip` |
| Linux, glibc 2.39 or newer | `FastStack-linux-x64.tar.gz` |

The Windows installer needs no administrator rights and upgrades an installed
FastStack in place. Both Windows files use the same settings."""

BUILD_NUMBER_RE = re.compile(r"[-_.+]?build[-_.]?(\d+)", re.IGNORECASE)
SECTION_RE = re.compile(r"^##\s+(?!#)")


def build_number(tag: str) -> int | None:
    """Return the ``-buildN`` counter in a tag, or None when there is none."""
    match = BUILD_NUMBER_RE.search(str(tag or ""))
    if not match:
        return None
    try:
        return int(match.group(1))
    except ValueError:  # pragma: no cover - regex only matches digits
        return None


def extract_changelog_section(changelog_text: str, version: str) -> str:
    """Return the body of the ``## <version>`` section, or "" when absent.

    Matching is anchored on the version token so ``1.6.8`` never matches
    ``1.6.80``. Everything up to the next top-level ``##`` heading is kept,
    including ``###`` subsections.
    """
    if not version:
        return ""

    heading_re = re.compile(rf"^##\s+v?{re.escape(version)}(?![\w.])")
    lines = changelog_text.splitlines()
    collected: list[str] = []
    in_section = False

    for line in lines:
        if in_section:
            if SECTION_RE.match(line):
                break
            collected.append(line)
            continue
        if heading_re.match(line):
            in_section = True

    return "\n".join(collected).strip()


def release_title(tag: str) -> str:
    """Title for the GitHub Release of this tag."""
    version = normalize_version(tag) or str(tag or "").strip()
    number = build_number(tag)
    if number is not None and number > 1:
        return f"FastStack {version} (build {number})"
    return f"FastStack {version}"


def render_release_notes(
    changelog_text: str, tag: str, whats_new_text: str = ""
) -> str:
    """Compose the release body for a tag from its highlights or the changelog."""
    version = normalize_version(tag) or str(tag or "").strip()
    section = extract_changelog_section(
        whats_new_text, version
    ) or extract_changelog_section(changelog_text, version)
    number = build_number(tag)

    parts: list[str] = []
    if number is not None and number > 1:
        # A rebuild ships the same application version. Say so plainly: the
        # in-app updater deliberately does not offer these to existing users.
        parts.append(
            f"Packaging rebuild of FastStack {version} (build {number}). "
            f"The application version is unchanged, so FastStack will not "
            f"offer this as an update to anyone already running {version}."
        )

    if section:
        parts.append(f"## What's new in {version}\n\n{section}")
    else:
        parts.append(
            f"FastStack {version}. ChangeLog.md has no section for this "
            f"version yet; see the full changelog for details."
        )

    parts.append(DOWNLOADS)
    parts.append(f"---\n\nFull changelog: {changelog_url_for_tag(tag)}")
    return "\n\n".join(parts).strip() + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True, help="release tag, e.g. v1.6.8-build2")
    parser.add_argument(
        "--changelog",
        default=str(REPO_ROOT / CHANGELOG_FILE),
        help="path to ChangeLog.md",
    )
    parser.add_argument(
        "--whats-new",
        default=str(REPO_ROOT / WHATS_NEW_FILE),
        help="path to WhatsNew.md",
    )
    parser.add_argument(
        "--notes-output",
        default="",
        help="write the release body here instead of stdout",
    )
    parser.add_argument(
        "--print-title",
        action="store_true",
        help="print the release title instead of the body",
    )
    args = parser.parse_args(argv)

    if args.print_title:
        print(release_title(args.tag))
        return 0

    texts = []
    for path in (args.changelog, args.whats_new):
        try:
            texts.append(Path(path).read_text(encoding="utf-8"))
        except OSError as e:
            # A missing file must not fail a release; fall back to a minimal
            # but honest body.
            print(f"warning: could not read {path}: {e}", file=sys.stderr)
            texts.append("")
    changelog_text, whats_new_text = texts

    notes = render_release_notes(changelog_text, args.tag, whats_new_text)
    if args.notes_output:
        Path(args.notes_output).write_text(notes, encoding="utf-8")
    else:
        sys.stdout.write(notes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
