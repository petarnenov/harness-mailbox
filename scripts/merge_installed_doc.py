#!/usr/bin/env python3
"""Merge a local edit of an installed template document with a new template.

Host-run helper of the mailbox setup (prepare-team.sh). It prints nothing: the
caller chooses every line shown to the user.

Usage:
  merge_installed_doc.py --app <checkout> --template <workspace-relative path>
                         --installed <file> --output <file>

Exit codes: 0 clean merge, 3 result written with conflicts or without a usable
base (the new template wins), 1 failure.

Python 3.8 compatible, standard library only.
"""
import difflib
import os
import shutil
import subprocess
import sys
import tempfile

EXIT_CLEAN = 0
EXIT_FAILED = 1
EXIT_CONFLICTS_OR_NO_BASE = 3

HISTORY_LIMIT = 200
GIT_TIMEOUT_SECONDS = 60
MERGE_CONFLICT_MAX_STATUS = 127
OPTION_NAMES = ("--app", "--template", "--installed", "--output")


def parse_options(argv):
    """Return the four required options as a dict, or None when malformed."""
    if len(argv) != 2 * len(OPTION_NAMES):
        return None
    options = {}
    for name, value in zip(argv[0::2], argv[1::2]):
        if name not in OPTION_NAMES or name in options or not value:
            return None
        options[name] = value
    return options


def template_pathspec(template):
    """Return the workspace-relative path when it stays inside workspace/."""
    parts = template.split("/")
    if template.startswith("/") or "" in parts or ".." in parts or "." in parts:
        raise ValueError("template path outside workspace")
    return "workspace/" + template


def run_git(args):
    """Run git with captured output; return stdout bytes or None on any failure."""
    git = shutil.which("git")
    if git is None:
        return None
    try:
        completed = subprocess.run(
            [git] + args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=GIT_TIMEOUT_SECONDS,
            env=dict(os.environ, GIT_TERMINAL_PROMPT="0"),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout


def published_versions(app, pathspec):
    """Return distinct published versions of the file, newest first."""
    listing = run_git(["-C", app, "log", "--format=%H", "-n", str(HISTORY_LIMIT), "--", pathspec])
    if not listing:
        return []
    versions = []
    for sha in listing.decode("ascii", "replace").split():
        content = run_git(["-C", app, "show", sha + ":" + pathspec])
        if content is not None and content not in versions:
            versions.append(content)
    return versions


def differing_lines(left, right):
    """Count the lines that differ between two byte strings."""
    diff = difflib.unified_diff(
        left.decode("utf-8", "replace").splitlines(),
        right.decode("utf-8", "replace").splitlines(),
        n=0,
        lineterm="",
    )
    return sum(
        1 for line in diff
        if line[:1] in ("+", "-") and not line.startswith(("+++", "---"))
    )


def choose_base(versions, installed):
    """Pick the exact match, else the version with the fewest differing lines.

    Versions come newest first, so a tie keeps the newest one.
    """
    if installed in versions:
        return installed
    best, best_distance = None, None
    for version in versions:
        distance = differing_lines(version, installed)
        if best_distance is None or distance < best_distance:
            best, best_distance = version, distance
    return best


def merge_file(ours, base, theirs, prefer_theirs=False):
    """Run git merge-file on private temp files; return (status, merged) or None."""
    with tempfile.TemporaryDirectory(prefix="merge-doc.") as workdir:
        paths = []
        for name, content in (("ours", ours), ("base", base), ("theirs", theirs)):
            path = os.path.join(workdir, name)
            with open(path, "wb") as handle:
                handle.write(content)
            paths.append(path)
        git = shutil.which("git")
        if git is None:
            return None
        command = [git, "merge-file", "-p"] + (["--theirs"] if prefer_theirs else []) + paths
        try:
            completed = subprocess.run(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=GIT_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if completed.returncode < 0 or completed.returncode > MERGE_CONFLICT_MAX_STATUS:
            return None
        return completed.returncode, completed.stdout


def three_way_merge(ours, base, theirs):
    """Return (merged, clean); conflicting hunks take the new template.

    Returns None when git cannot merge, which the caller treats as no usable base.
    """
    first = merge_file(ours, base, theirs)
    if first is None:
        return None
    status, merged = first
    if status == 0:
        return merged, True
    resolved = merge_file(ours, base, theirs, prefer_theirs=True)
    if resolved is None:
        return None
    return resolved[1], False


def merge_installed_doc(app, template, installed_path):
    """Return (merged bytes, exit code) for the installed document."""
    pathspec = template_pathspec(template)
    with open(os.path.join(app, pathspec), "rb") as handle:
        theirs = handle.read()
    with open(installed_path, "rb") as handle:
        ours = handle.read()
    base = choose_base(published_versions(app, pathspec), ours)
    merged = None if base is None else three_way_merge(ours, base, theirs)
    if merged is None:
        return theirs, EXIT_CONFLICTS_OR_NO_BASE
    content, clean = merged
    return content, EXIT_CLEAN if clean else EXIT_CONFLICTS_OR_NO_BASE


def main(argv=None):
    options = parse_options(sys.argv[1:] if argv is None else list(argv))
    if options is None:
        return EXIT_FAILED
    try:
        content, status = merge_installed_doc(
            options["--app"], options["--template"], options["--installed"]
        )
        with open(options["--output"], "wb") as handle:
            handle.write(content)
    except (OSError, ValueError, RuntimeError):
        return EXIT_FAILED
    return status


if __name__ == "__main__":
    sys.exit(main())
