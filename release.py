#  *******************************************************************************
#  Copyright (c) 2026 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

"""The release of otterdog: ``python release.py pr|tag X.Y.Z [--remote <name>]``.

Each pull request adds its entry under ``## [Unreleased]`` of CHANGELOG.md, so a release only gives that section a
version (docs/developing_otterdog/release_process.md). ``make release-pr`` and ``make release-tag`` run it.

* ``pr`` checks that X.Y.Z is higher than every released version, that no entry was added to the section of the last
  release after its tag, and that the ``[Unreleased]`` section of ``main`` has entries, all in subsections, and no
  empty subsection. It commits CHANGELOG.md with that section renamed to ``## [X.Y.Z] - DD/MM/YYYY`` (today) below a
  new empty ``## [Unreleased]``, in a temporary worktree of ``main``, so the checkout is left as it is. After a
  confirmation, it pushes the commit to the branch ``release/vX.Y.Z`` and opens its pull request with ``gh``, or
  prints the link to open it: ``main`` only changes through pull requests.
* ``tag``, once that pull request is squash-merged, finds the commit of ``main`` that adds ``## [X.Y.Z]`` to
  CHANGELOG.md, checks that it is the first versioned section there (the notes of the GitHub release) and that no
  later commit of ``main`` changed it, and after a confirmation pushes the signed tag ``vX.Y.Z`` on that commit, which
  starts the Publish workflow. The commits merged after it are not part of the release. A tag can be neither moved
  nor deleted (ruleset ``tags-protection``).

A pull request opened before a release and merged after it can put its entry under the released version without any
conflict: git applies it next to the same lines, which the release moved under ``## [X.Y.Z]``. Both checks of the
section catch it.

The remote is the one of eclipse-csi/otterdog among the remotes of the checkout, unless ``--remote`` names it. The
commit and the tag are signed with the key of the committer, and the commit is signed off.

Only the standard library is needed: tests/test_release.py imports this file.
"""

from __future__ import annotations

import argparse
import datetime
import logging
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

ROOT = Path(__file__).resolve().parent
CHANGELOG = "CHANGELOG.md"
REPOSITORY = "eclipse-csi/otterdog"
MAIN = "main"
UNRELEASED = "## [Unreleased]"

log = logging.getLogger("release")

_VERSION = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
_TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
# ffurrer2/extract-release-notes (publish.yml) takes the first section whose heading starts with a version
_VERSIONED_HEADING = re.compile(r"^#+ \[[vV]?(\d[^\]]*)\]", re.MULTILINE)
_ENTRY = re.compile(r"^\s*[-*+] ")
_GITHUB_URL = re.compile(r"github\.com[:/](?P<slug>[^/\s]+/[^/\s]+?)(?:\.git)?/?$")


class ReleaseError(Exception):
    """A check or a git command failed."""


@dataclass(frozen=True)
class Repository:
    """The checkout the commands run in, and its remote of eclipse-csi/otterdog."""

    path: Path
    remote: str
    slug: str | None = None


def parse_version(value: str) -> tuple[int, int, int]:
    """Return the numbers of a version ``X.Y.Z``."""
    match = _VERSION.match(value)
    if match is None:
        raise ReleaseError(f"invalid version '{value}', expected X.Y.Z, e.g. 1.10.0")
    return int(match[1]), int(match[2]), int(match[3])


def normalize_version(value: str) -> str:
    """Return the version ``X.Y.Z`` built from its numbers, so that git only gets digits and dots from it."""
    return ".".join(map(str, parse_version(value)))


def first_version(changelog: str) -> str | None:
    """Return the version of the first versioned section, the one the GitHub release shows."""
    match = _VERSIONED_HEADING.search(changelog)
    return match[1] if match else None


def section(changelog: str, version: str) -> str | None:
    """Return the section of ``version``, from its heading to the next section."""
    lines = changelog.splitlines(keepends=True)
    heading = re.compile(rf"^#+ \[{re.escape(version)}\]")
    start = next((index for index, line in enumerate(lines) if heading.match(line)), None)
    if start is None:
        return None
    end = next((index for index in range(start + 1, len(lines)) if lines[index].startswith("## ")), len(lines))
    return "".join(lines[start:end])


def has_section(changelog: str, version: str) -> bool:
    """Tell whether the changelog has a section for ``version``."""
    return section(changelog, version) is not None


def entries(text: str) -> list[str]:
    """Return the entries of a section, without their indentation."""
    return [line.strip() for line in text.splitlines() if _ENTRY.match(line)]


def release_changelog(changelog: str, version: str, date: datetime.date) -> str:
    """Rename the section ``[Unreleased]`` to ``[version] - DD/MM/YYYY`` and open a new empty one above it."""
    lines = changelog.splitlines(keepends=True)
    starts = [index for index, line in enumerate(lines) if line.strip() == UNRELEASED]
    if len(starts) != 1:
        raise ReleaseError(f"{CHANGELOG} must have one '{UNRELEASED}' section, it has {len(starts)}")
    start = starts[0]
    if has_section(changelog, version):
        raise ReleaseError(f"{CHANGELOG} already has a section for {version}")
    if any(_VERSIONED_HEADING.match(line) for line in lines[:start]):
        raise ReleaseError(f"'{UNRELEASED}' must come before the released versions in {CHANGELOG}")

    end = next((index for index in range(start + 1, len(lines)) if lines[index].startswith("## ")), len(lines))
    subsection: str | None = None
    entries = 0
    for line in [*lines[start + 1 : end], "### "]:
        if line.startswith("### "):
            if subsection is not None and entries == 0:
                raise ReleaseError(f"the subsection '{subsection}' of '{UNRELEASED}' is empty")
            subsection, entries = line.strip(), 0
        elif line.strip():
            if subsection is None:
                raise ReleaseError(f"'{UNRELEASED}' has entries outside of a subsection: {line.strip()}")
            entries += 1
    if not any(line.startswith("### ") for line in lines[start + 1 : end]):
        raise ReleaseError(f"'{UNRELEASED}' has no entry: there is nothing to release")

    heading = f"## [{version}] - {date:%d/%m/%Y}\n"
    return "".join([*lines[:start], f"{UNRELEASED}\n", "\n", heading, *lines[start + 1 :]])


def _executable(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise ReleaseError(f"'{name}' was not found")
    return path


def git(repository_path: Path, *args: str, capture: bool = True) -> str:
    """Run git in ``repository_path`` and return its output; raise ``ReleaseError`` when it fails.

    Without ``capture``, the output goes to the terminal, e.g. for the pinentry of the signature or a push.
    """
    command = [_executable("git"), *args]
    result = subprocess.run(command, cwd=repository_path, check=False, capture_output=capture, text=True)  # noqa: S603
    if result.returncode != 0:
        details = f": {result.stderr.strip()}" if capture and result.stderr else ""
        raise ReleaseError(f"'git {' '.join(args)}' failed{details}")
    return result.stdout if capture else ""


def _succeeds(repository_path: Path, *args: str) -> bool:
    command = [_executable("git"), *args]
    return subprocess.run(command, cwd=repository_path, check=False, capture_output=True).returncode == 0  # noqa: S603


def github_slug(url: str) -> str | None:
    """Return ``owner/name`` of a GitHub remote URL (https or ssh)."""
    match = _GITHUB_URL.search(url.strip())
    return match["slug"] if match else None


def find_repository(path: Path, remote: str | None = None) -> Repository:
    """Return the checkout with ``remote``, or with its only remote of eclipse-csi/otterdog."""
    names = git(path, "remote").split()
    if remote is not None:
        # the name given to git comes from its own list: a value such as --upload-pack=... would be an option
        name = next((candidate for candidate in names if candidate == remote), None)
        if name is None:
            raise ReleaseError(f"no remote named '{remote}', the remotes are: {', '.join(names) or 'none'}")
        return Repository(path, name, github_slug(git(path, "remote", "get-url", name)))
    remotes = [
        name for name in names if (github_slug(git(path, "remote", "get-url", name)) or "").lower() == REPOSITORY
    ]
    if len(remotes) != 1:
        found = f"several: {', '.join(remotes)}" if remotes else "none"
        raise ReleaseError(f"expected one remote of {REPOSITORY}, found {found}: choose it with --remote (REMOTE=)")
    return Repository(path, remotes[0], REPOSITORY)


def _fetch(repository: Repository) -> str:
    """Fetch ``main`` of the remote and return its commit; its tags are read with ``ls-remote``."""
    tracking = f"refs/remotes/{repository.remote}/{MAIN}"
    git(repository.path, "fetch", "--no-tags", repository.remote, f"+refs/heads/{MAIN}:{tracking}")
    return git(repository.path, "rev-parse", tracking).strip()


def _remote_tags(repository: Repository) -> dict[str, str]:
    """Return the tags of the remote, with the object each one points to."""
    output = git(repository.path, "ls-remote", "--tags", "--refs", repository.remote)
    tags = {}
    for line in output.splitlines():
        object_id, _, ref = line.partition("\t")
        if ref:
            tags[ref.removeprefix("refs/tags/")] = object_id
    return tags


def _check_new_version(repository: Repository, version: str) -> tuple[str, str] | None:
    """Refuse ``version`` unless it is higher than every release; return the tag of the last one and its object."""
    tag = f"v{version}"
    if _succeeds(repository.path, "rev-parse", "--quiet", "--verify", f"refs/tags/{tag}"):
        raise ReleaseError(f"the tag {tag} already exists (if it was only created locally: git tag -d {tag})")
    # the releases are the tags of the remote: local tags can come from a fork or from a test
    tags = _remote_tags(repository)
    if tag in tags:
        raise ReleaseError(f"the tag {tag} already exists on {repository.remote}")
    released = {(int(match[1]), int(match[2]), int(match[3])): match[0] for match in map(_TAG.match, tags) if match}
    if not released:
        return None
    latest = max(released)
    if parse_version(version) <= latest:
        raise ReleaseError(f"{version} is not higher than the last release, {'.'.join(map(str, latest))}")
    return released[latest], tags[released[latest]]


def _changelog_at(repository_path: Path, commit: str) -> str | None:
    if not _succeeds(repository_path, "cat-file", "-e", f"{commit}:{CHANGELOG}"):
        return None
    return git(repository_path, "show", f"{commit}:{CHANGELOG}")


def _check_last_release(repository: Repository, tag: str, object_id: str, changelog: str) -> None:
    """Refuse when entries were added to the section of the last release after its tag.

    Only added entries count: a released section can be reformatted or have a link fixed later.
    """
    version = tag.removeprefix("v")
    git(repository.path, "fetch", "--no-tags", repository.remote, f"refs/tags/{tag}")
    released = section(_changelog_at(repository.path, object_id) or "", version)
    current = section(changelog, version)
    if released is None or current is None or len(entries(current)) <= len(entries(released)):
        return
    added = (Counter(entries(current)) - Counter(entries(released))).elements()
    raise ReleaseError(
        f"entries were added to the section {version} of {CHANGELOG} after its tag {tag}, probably by a pull request "
        f"opened before that release: move them under '{UNRELEASED}' first: {' | '.join(added)}"
    )


def _section_changes(repository: Repository, version: str, start: str, head: str) -> list[str]:
    """Return the commits of ``start..head`` that change the section of ``version``, as ``<hash> <subject>``."""
    changes = []
    for commit in git(repository.path, "rev-list", "--reverse", f"{start}..{head}", "--", CHANGELOG).split():
        after = section(_changelog_at(repository.path, commit) or "", version)
        if after != section(_changelog_at(repository.path, f"{commit}^") or "", version):
            changes.append(git(repository.path, "log", "-1", "--format=%h %s", commit).strip())
    return changes


def open_pull_request(repository: Repository, branch: str, version: str) -> None:
    """Open the pull request of the release with gh, or print the link to open it."""
    if repository.slug is None:
        log.info("Open the pull request of the branch %s of %s against %s.", branch, repository.remote, MAIN)
        return
    link = f"https://github.com/{repository.slug}/compare/{MAIN}...{branch}?expand=1"
    gh = shutil.which("gh")
    if gh is not None:
        body = (
            f"Release commit of {version}, made by `make release-pr`: the `[Unreleased]` section of {CHANGELOG} "
            f"becomes `[{version}]`, below a new empty `[Unreleased]`.\n\n"
            f"Merge it with **Squash and merge**, then run `make release-tag VERSION={version}` to tag the commit it "
            f"adds to `{MAIN}` (docs/developing_otterdog/release_process.md)."
        )
        command = [gh, "pr", "create", "--repo", repository.slug, "--base", MAIN, "--head", branch]
        command += ["--title", f"docs: changelog {version}", "--body", body]
        if subprocess.run(command, check=False).returncode == 0:  # noqa: S603
            return
        log.warning("gh could not open the pull request.")
    log.info("Open the pull request: %s", link)


def prepare_pull_request(
    repository: Repository,
    version: str,
    date: datetime.date,
    *,
    confirm: Callable[[str], bool],
    open_pr: Callable[[Repository, str, str], None] = open_pull_request,
    sign: bool = True,
) -> bool:
    """Push the release commit of ``version`` to ``release/vX.Y.Z`` and open its pull request.

    Returns:
        False when the push was not confirmed: nothing was pushed then.
    """
    version = normalize_version(version)
    base = _fetch(repository)
    last_release = _check_new_version(repository, version)
    branch = f"release/v{version}"
    if git(repository.path, "ls-remote", "--heads", repository.remote, f"refs/heads/{branch}").strip():
        raise ReleaseError(f"the branch {branch} already exists on {repository.remote}: is its pull request open?")
    changelog = _changelog_at(repository.path, base)
    if changelog is None:
        raise ReleaseError(f"{repository.remote}/{MAIN} has no {CHANGELOG}")
    if last_release is not None:
        _check_last_release(repository, *last_release, changelog)
    released = release_changelog(changelog, version, date)

    with tempfile.TemporaryDirectory(prefix="otterdog-release-") as directory:
        worktree = Path(directory) / "worktree"
        git(repository.path, "worktree", "add", "--detach", str(worktree), base)
        try:
            (worktree / CHANGELOG).write_text(released, encoding="utf-8")
            signature = "--gpg-sign" if sign else "--no-gpg-sign"
            message = f"docs: changelog {version}"
            git(worktree, "commit", signature, "--signoff", "--message", message, "--", CHANGELOG, capture=False)
            git(worktree, "--no-pager", "show", "--stat", "--patch", "HEAD", capture=False)
            if not confirm(f"Push this commit to {repository.remote} {branch} and open its pull request?"):
                log.info("Cancelled: nothing was pushed.")
                return False
            # push.followTags would also push the local annotated tags of this history, and a v* tag publishes
            git(worktree, "push", "--no-follow-tags", repository.remote, f"HEAD:refs/heads/{branch}", capture=False)
        finally:
            git(repository.path, "worktree", "remove", "--force", str(worktree))

    open_pr(repository, branch, version)
    log.info("Once the pull request is squash-merged, run: make release-tag VERSION=%s", version)
    return True


def release_commit(repository: Repository, version: str, head: str) -> str:
    """Return the last commit of ``head`` that adds the section of ``version`` to the changelog."""
    candidates = git(repository.path, "log", "--format=%H", "-S", f"[{version}]", head, "--", CHANGELOG).split()
    for commit in candidates:
        after = _changelog_at(repository.path, commit)
        before = _changelog_at(repository.path, f"{commit}^")
        if after is not None and has_section(after, version) and not (before and has_section(before, version)):
            return commit
    raise ReleaseError(
        f"no commit of {repository.remote}/{MAIN} adds the section {version} to {CHANGELOG}: "
        f"merge the pull request of 'make release-pr VERSION={version}' first"
    )


def tag_release(
    repository: Repository,
    version: str,
    *,
    confirm: Callable[[str], bool],
    sign: bool = True,
) -> bool:
    """Push the tag ``vX.Y.Z`` on the commit of ``main`` that releases ``version``.

    Returns:
        False when the push was not confirmed: nothing was pushed then.
    """
    version = normalize_version(version)
    head = _fetch(repository)
    _check_new_version(repository, version)
    commit = release_commit(repository, version, head)
    changelog = _changelog_at(repository.path, commit) or ""
    if first_version(changelog) != version:
        raise ReleaseError(
            f"the first versioned section of {CHANGELOG} at {commit[:12]} is {first_version(changelog)}, not {version}"
        )
    # the tag publishes the section of the commit: a later change of it would be missing from the release notes
    if section(_changelog_at(repository.path, head) or "", version) != section(changelog, version):
        changes = "; ".join(_section_changes(repository, version, commit, head))
        raise ReleaseError(
            f"the section {version} of {CHANGELOG} on {MAIN} is not the one of {commit[:12]}, which the tag would "
            f"publish: it was changed by {changes or 'a later commit'}. Move an entry merged after the release under "
            f"'{UNRELEASED}' with a pull request; the release pull request is merged with squash "
            "(docs/developing_otterdog/release_process.md)"
        )
    git(repository.path, "--no-pager", "log", "-1", "--format=%h %s (%an, %ad)", commit, capture=False)
    later = int(git(repository.path, "rev-list", "--count", f"{commit}..{head}").strip())
    if later:
        log.warning("%d later commit(s) of %s are not part of the release.", later, MAIN)
    tag = f"v{version}"
    if not confirm(f"Push the tag {tag} on this commit to {repository.remote}, which publishes the release?"):
        log.info("Cancelled: nothing was pushed.")
        return False
    git(
        repository.path,
        "tag",
        "--sign" if sign else "--annotate",
        "--message",
        f"Release version {version}",
        tag,
        commit,
    )
    try:
        git(repository.path, "push", "--no-follow-tags", repository.remote, f"refs/tags/{tag}", capture=False)
    except ReleaseError:
        git(repository.path, "tag", "--delete", tag)
        raise
    if repository.slug is not None:
        log.info(
            "The Publish workflow publishes it: https://github.com/%s/actions/workflows/publish.yml", repository.slug
        )
    return True


def ask(question: str) -> bool:
    """Ask a yes/no question on the terminal; anything but yes is a no."""
    try:
        answer = input(f"{question} [y/N] ")
    except EOFError:
        return False
    return answer.strip().lower() in ("y", "yes")


def main(argv: Sequence[str] | None = None) -> int:
    """``pr`` or ``tag`` (module docstring)."""
    parser = argparse.ArgumentParser(prog="release.py", description=(__doc__ or "").splitlines()[0])
    parser.add_argument("command", choices=("pr", "tag"))
    parser.add_argument("version", help="the version to release, X.Y.Z")
    parser.add_argument("--remote", help=f"the remote of {REPOSITORY} (default: found from the remote URLs)")
    options = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        version = normalize_version(options.version)
        repository = find_repository(ROOT, options.remote)
        if options.command == "pr":
            prepare_pull_request(repository, version, datetime.date.today(), confirm=ask)
        else:
            tag_release(repository, version, confirm=ask)
    except ReleaseError as exc:
        raise SystemExit(f"error: {exc}") from None
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
