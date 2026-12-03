#  *******************************************************************************
#  Copyright (c) 2026 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

import datetime
import re
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

import release

_DATE = datetime.date(2026, 12, 2)
_GIT = shutil.which("git") or "git"

_RELEASED = """# Change Log

## [1.0.0] - 01/01/2026

### Added

 - feat: the first feature.
"""

_UNRELEASED = """# Change Log

Notable changes.

## [Unreleased]

### Added

 - feat: a feature ([#2](https://github.com/eclipse-csi/otterdog/pull/2)).

### Fixed

 - fix: a bug.

## [1.0.0] - 01/01/2026

### Added

 - feat: the first feature.
"""


def _git(path: Path, *args: str) -> str:
    result = subprocess.run([_GIT, *args], cwd=path, check=True, capture_output=True, text=True)  # noqa: S603
    return result.stdout.strip()


def _commit(path: Path, files: dict[str, str], message: str) -> str:
    for name, content in files.items():
        (path / name).write_text(content)
    _git(path, "add", *files)
    _git(path, "commit", "--message", message)
    return _git(path, "rev-parse", "HEAD")


def _add_unreleased_entry(changelog: str) -> str:
    return changelog.replace("## [Unreleased]\n", "## [Unreleased]\n\n### Fixed\n\n - fix: later (#5).\n", 1)


def _move_contributed_entry_back(changelog: str) -> str:
    changelog = changelog.replace(" - feat: contributed (#4).\n", "")
    return changelog.replace("## [Unreleased]\n", "## [Unreleased]\n\n### Added\n\n - feat: contributed (#4).\n", 1)


@dataclass
class Repositories:
    origin: Path  # stands for GitHub
    maintainer: Path  # merges the pull requests
    checkout: Path  # where the release commands run

    @property
    def repository(self) -> release.Repository:
        return release.Repository(self.checkout, "origin")

    def has_branch(self, branch: str) -> bool:
        return bool(_git(self.origin, "branch", "--list", branch))

    def has_tag(self, path: Path, tag: str) -> bool:
        return bool(_git(path, "tag", "--list", tag))

    def merge(self, branch: str, message: str = "docs: changelog (#3)") -> str:
        """Squash and merge ``branch`` into main, as GitHub does, and return the new commit of main."""
        _git(self.maintainer, "fetch", "origin")
        _git(self.maintainer, "merge", "--squash", f"origin/{branch}")
        _git(self.maintainer, "commit", "--message", message)
        _git(self.maintainer, "push", "origin", "main")
        return _git(self.maintainer, "rev-parse", "HEAD")

    def change_changelog(self, edit: Callable[[str], str], message: str) -> str:
        """Commit an edit of CHANGELOG.md to main and return its commit."""
        commit = _commit(
            self.maintainer, {"CHANGELOG.md": edit((self.maintainer / "CHANGELOG.md").read_text())}, message
        )
        _git(self.maintainer, "push", "origin", "main")
        return commit

    def contribute(self) -> None:
        """Push the branch ``feature`` of a pull request that adds an entry under [Unreleased] of main."""
        _git(self.maintainer, "switch", "--create", "feature")
        changelog = (
            (self.maintainer / "CHANGELOG.md")
            .read_text()
            .replace("/pull/2)).\n", "/pull/2)).\n - feat: contributed (#4).\n")
        )
        _commit(self.maintainer, {"CHANGELOG.md": changelog}, "feat: contributed")
        _git(self.maintainer, "push", "origin", "feature")
        _git(self.maintainer, "switch", "main")


@pytest.fixture
def repositories(tmp_path, monkeypatch) -> Repositories:
    config = tmp_path / "gitconfig"
    config.write_text(
        "[user]\n\tname = Release Test\n\temail = release@example.org\n"
        "[init]\n\tdefaultBranch = main\n"
        "[commit]\n\tgpgsign = false\n"
        "[tag]\n\tgpgsign = false\n"
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.delenv(name, raising=False)

    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--bare", str(origin))
    maintainer = tmp_path / "maintainer"
    _git(tmp_path, "clone", str(origin), str(maintainer))
    _commit(maintainer, {"CHANGELOG.md": _RELEASED}, "docs: changelog 1.0.0")
    _git(maintainer, "tag", "--annotate", "--message", "Release version 1.0.0", "v1.0.0")
    _commit(maintainer, {"CHANGELOG.md": _UNRELEASED}, "feat: a feature (#2)")
    _git(maintainer, "push", "--tags", "origin", "main")
    checkout = tmp_path / "checkout"
    _git(tmp_path, "clone", str(origin), str(checkout))
    return Repositories(origin, maintainer, checkout)


def _yes(question: str) -> bool:
    return True


def _no(question: str) -> bool:
    return False


# CHANGELOG.md


def test_release_changelog():
    assert release.release_changelog(_UNRELEASED, "1.1.0", _DATE) == _UNRELEASED.replace(
        "## [Unreleased]\n", "## [Unreleased]\n\n## [1.1.0] - 02/12/2026\n"
    )


@pytest.mark.parametrize(
    ("changelog", "message"),
    [
        (_RELEASED, "must have one '## \\[Unreleased\\]' section, it has 0"),
        (_UNRELEASED + "\n## [Unreleased]\n", "it has 2"),
        ("# Change Log\n\n## [Unreleased]\n\n## [1.0.0] - 01/01/2026\n", "has no entry"),
        ("## [Unreleased]\n\n### Added\n\n### Fixed\n\n - fix: a bug.\n", "subsection '### Added' .* is empty"),
        ("## [Unreleased]\n\n### Added\n\n - feat: a feature.\n\n### Fixed\n", "subsection '### Fixed' .* is empty"),
        ("## [Unreleased]\n\n - feat: a feature.\n", "entries outside of a subsection"),
        ("## [1.0.0] - 01/01/2026\n\n## [Unreleased]\n\n### Added\n\n - a\n", "must come before the released"),
        (_UNRELEASED.replace("1.0.0", "1.1.0"), "already has a section for 1.1.0"),
    ],
)
def test_release_changelog_refuses(changelog, message):
    with pytest.raises(release.ReleaseError, match=message):
        release.release_changelog(changelog, "1.1.0", _DATE)


@pytest.mark.parametrize(
    ("changelog", "version"),
    [
        (_UNRELEASED, "1.0.0"),
        (release.release_changelog(_UNRELEASED, "1.1.0", _DATE), "1.1.0"),
        ("# Change Log\n\n## [Unreleased]\n", None),
    ],
)
def test_first_version(changelog, version):
    assert release.first_version(changelog) == version


def test_section():
    assert (
        release.section(_UNRELEASED, "1.0.0") == "## [1.0.0] - 01/01/2026\n\n### Added\n\n - feat: the first feature.\n"
    )
    unreleased = release.section(_UNRELEASED, "Unreleased")
    assert unreleased is not None
    assert unreleased.startswith("## [Unreleased]\n")
    assert unreleased.endswith(" - fix: a bug.\n\n")
    assert release.entries(unreleased) == [
        "- feat: a feature ([#2](https://github.com/eclipse-csi/otterdog/pull/2)).",
        "- fix: a bug.",
    ]
    assert release.section(_UNRELEASED, "1.0") is None


@pytest.mark.parametrize("version", ["v1.2.3", "1.2", "1.2.3.dev1", "1.2.3-rc1", "01.2.3", "1.2.03", "-1.2.3", ""])
def test_parse_version_refuses(version):
    with pytest.raises(release.ReleaseError, match=re.escape("expected X.Y.Z")):
        release.parse_version(version)


def test_normalize_version():
    assert release.normalize_version("1.10.0") == "1.10.0"
    assert release.parse_version("1.10.0") > release.parse_version("1.9.0")


@pytest.mark.parametrize(
    ("url", "slug"),
    [
        ("https://github.com/eclipse-csi/otterdog", "eclipse-csi/otterdog"),
        ("https://github.com/eclipse-csi/otterdog.git", "eclipse-csi/otterdog"),
        ("git@github.com:eclipse-csi/otterdog.git", "eclipse-csi/otterdog"),
        ("ssh://git@github.com/eclipse-csi/otterdog/", "eclipse-csi/otterdog"),
        ("../origin.git", None),
    ],
)
def test_github_slug(url, slug):
    assert release.github_slug(url) == slug


# remote


def test_find_repository(repositories):
    checkout = repositories.checkout
    _git(checkout, "remote", "add", "fork", "git@github.com:someone/otterdog.git")
    with pytest.raises(release.ReleaseError, match="found none"):
        release.find_repository(checkout)

    _git(checkout, "remote", "add", "upstream", "https://github.com/Eclipse-CSI/otterdog.git")
    assert release.find_repository(checkout) == release.Repository(checkout, "upstream", "eclipse-csi/otterdog")
    assert release.find_repository(checkout, "origin") == release.Repository(checkout, "origin", None)

    _git(checkout, "remote", "add", "other", "git@github.com:eclipse-csi/otterdog.git")
    with pytest.raises(release.ReleaseError, match="found several") as error:
        release.find_repository(checkout)
    assert "other" in str(error.value)
    assert "upstream" in str(error.value)


@pytest.mark.parametrize("remote", ["unknown", "--upload-pack=touch pwned", "-v"])
def test_find_repository_takes_only_a_remote_of_the_checkout(repositories, remote):
    checkout = repositories.checkout

    with pytest.raises(release.ReleaseError, match=re.escape(f"no remote named '{remote}', the remotes are: origin")):
        release.find_repository(checkout, remote)

    assert not (checkout / "pwned").exists()


# release pull request


def test_pr_pushes_the_release_commit_to_its_branch(repositories):
    head = _git(repositories.checkout, "rev-parse", "HEAD")
    opened = []

    done = release.prepare_pull_request(
        repositories.repository,
        "1.1.0",
        _DATE,
        confirm=_yes,
        open_pr=lambda *args: opened.append(args),
        sign=False,
    )

    assert done
    assert opened == [(repositories.repository, "release/v1.1.0", "1.1.0")]
    origin = repositories.origin
    assert _git(origin, "show", "release/v1.1.0:CHANGELOG.md") + "\n" == release.release_changelog(
        _UNRELEASED, "1.1.0", _DATE
    )
    assert _git(origin, "rev-parse", "release/v1.1.0^") == _git(origin, "rev-parse", "main")
    assert _git(origin, "log", "-1", "--format=%B", "release/v1.1.0") == (
        "docs: changelog 1.1.0\n\nSigned-off-by: Release Test <release@example.org>"
    )
    assert _git(origin, "diff", "--name-only", "main", "release/v1.1.0") == "CHANGELOG.md"
    # the checkout is left as it is
    assert _git(repositories.checkout, "rev-parse", "HEAD") == head
    assert _git(repositories.checkout, "status", "--porcelain") == ""
    assert len(_git(repositories.checkout, "worktree", "list").splitlines()) == 1


def test_pr_not_confirmed_pushes_nothing(repositories):
    opened = []

    done = release.prepare_pull_request(
        repositories.repository,
        "1.1.0",
        _DATE,
        confirm=_no,
        open_pr=lambda *args: opened.append(args),
        sign=False,
    )

    assert not done
    assert opened == []
    assert not repositories.has_branch("release/v1.1.0")
    assert len(_git(repositories.checkout, "worktree", "list").splitlines()) == 1


@pytest.mark.parametrize(
    ("version", "message"),
    [
        ("1.0.0", "the tag v1.0.0 already exists"),
        ("0.9.0", "0.9.0 is not higher than the last release, 1.0.0"),
        ("1.1", "expected X.Y.Z"),
    ],
)
def test_pr_refuses_a_version(repositories, version, message):
    repository = repositories.repository

    with pytest.raises(release.ReleaseError, match=message):
        release.prepare_pull_request(repository, version, _DATE, confirm=_yes, sign=False)

    assert _git(repositories.origin, "branch", "--list", "release/*") == ""


def test_pr_pushes_no_other_tag(repositories):
    # with push.followTags, git also pushes the local annotated tags of the pushed history, and a v* tag publishes
    _git(repositories.checkout, "config", "push.followTags", "true")
    _git(repositories.checkout, "tag", "--annotate", "--message", "a try", "v1.0.1-try")

    _open_release_pull_request(repositories)

    assert repositories.has_branch("release/v1.1.0")
    assert _git(repositories.origin, "tag", "--list") == "v1.0.0"


def test_pr_refuses_entries_added_to_the_last_release(repositories):
    # a pull request opened before the release and merged after it: git puts its entry under the released version
    repositories.contribute()
    _open_release_pull_request(repositories)
    merged = repositories.merge("release/v1.1.0")
    _git(repositories.maintainer, "tag", "--annotate", "--message", "Release version 1.1.0", "v1.1.0", merged)
    _git(repositories.maintainer, "push", "origin", "v1.1.0")
    repositories.merge("feature", "feat: contributed (#4)")
    repositories.change_changelog(_add_unreleased_entry, "fix: later (#5)")
    changelog = _git(repositories.origin, "show", "main:CHANGELOG.md")
    assert changelog.index("## [1.1.0]") < changelog.index("feat: contributed") < changelog.index("## [1.0.0]")
    repository = repositories.repository

    with pytest.raises(
        release.ReleaseError, match=r"added to the section 1\.1\.0 .* after its tag v1\.1\.0.*contributed"
    ):
        release.prepare_pull_request(repository, "1.2.0", _DATE, confirm=_yes, sign=False)

    assert not repositories.has_branch("release/v1.2.0")
    repositories.change_changelog(_move_contributed_entry_back, "docs: move the entry of #4 to the next release (#6)")
    assert release.prepare_pull_request(
        repository, "1.2.0", _DATE, confirm=_yes, open_pr=lambda *args: None, sign=False
    )


def test_pr_accepts_an_edited_entry_of_the_last_release(repositories):
    _open_release_pull_request(repositories)
    repositories.merge("release/v1.1.0")
    release.tag_release(repositories.repository, "1.1.0", confirm=_yes, sign=False)

    def edit(changelog: str) -> str:
        changelog = changelog.replace(
            " - fix: a bug.", "- fix: a bug ([#7](https://github.com/eclipse-csi/otterdog/pull/7))."
        )
        return _add_unreleased_entry(changelog)

    repositories.change_changelog(edit, "docs: link the fix of 1.1.0 (#6)")

    assert release.prepare_pull_request(
        repositories.repository, "1.2.0", _DATE, confirm=_yes, open_pr=lambda *args: None, sign=False
    )


def test_pr_ignores_the_local_tags_that_are_not_on_the_remote(repositories):
    # e.g. a tag of a fork, fetched from another remote
    _git(repositories.checkout, "tag", "v99.0.0")

    assert release.prepare_pull_request(
        repositories.repository, "1.1.0", _DATE, confirm=_yes, open_pr=lambda *args: None, sign=False
    )

    assert repositories.has_branch("release/v1.1.0")


def test_tag_refuses_a_version_released_on_the_remote_only(repositories):
    # released after the checkout was cloned: the checkout does not have the tag
    _git(repositories.maintainer, "tag", "--annotate", "--message", "Release version 1.0.1", "v1.0.1", "HEAD")
    _git(repositories.maintainer, "push", "origin", "v1.0.1")
    repository = repositories.repository

    with pytest.raises(release.ReleaseError, match=re.escape("the tag v1.0.1 already exists on origin")):
        release.tag_release(repository, "1.0.1", confirm=_yes, sign=False)

    assert not repositories.has_tag(repositories.checkout, "v1.0.1")


def test_pr_refuses_an_empty_unreleased_section(repositories):
    _commit(repositories.maintainer, {"CHANGELOG.md": "# Change Log\n\n## [Unreleased]\n\n" + _RELEASED[14:]}, "x")
    _git(repositories.maintainer, "push", "origin", "main")
    repository = repositories.repository

    with pytest.raises(release.ReleaseError, match="nothing to release"):
        release.prepare_pull_request(repository, "1.1.0", _DATE, confirm=_yes, sign=False)

    assert not repositories.has_branch("release/v1.1.0")
    assert len(_git(repositories.checkout, "worktree", "list").splitlines()) == 1


def test_pr_refuses_an_existing_release_branch(repositories):
    _git(repositories.maintainer, "push", "origin", "main:refs/heads/release/v1.1.0")
    repository = repositories.repository

    with pytest.raises(release.ReleaseError, match=re.escape("the branch release/v1.1.0 already exists")):
        release.prepare_pull_request(repository, "1.1.0", _DATE, confirm=_yes, sign=False)


def test_pr_uses_the_main_branch_of_the_remote(repositories):
    # the checkout is behind and on another branch: the release is based on main of the remote
    _git(repositories.checkout, "switch", "--create", "work", "HEAD~1")
    later = _commit(repositories.maintainer, {"other.txt": "later"}, "feat: later (#4)")
    _git(repositories.maintainer, "push", "origin", "main")

    release.prepare_pull_request(
        repositories.repository, "1.1.0", _DATE, confirm=_yes, open_pr=lambda *args: None, sign=False
    )

    assert _git(repositories.origin, "rev-parse", "release/v1.1.0^") == later


# release tag


def _open_release_pull_request(repositories: Repositories) -> None:
    release.prepare_pull_request(
        repositories.repository, "1.1.0", _DATE, confirm=_yes, open_pr=lambda *args: None, sign=False
    )


def test_tag_the_commit_of_the_merged_pull_request(repositories):
    _open_release_pull_request(repositories)
    merged = repositories.merge("release/v1.1.0")
    _commit(repositories.maintainer, {"other.txt": "later"}, "feat: merged after the release (#4)")
    repositories.change_changelog(_add_unreleased_entry, "fix: merged after the release (#5)")

    assert release.tag_release(repositories.repository, "1.1.0", confirm=_yes, sign=False)

    assert _git(repositories.origin, "rev-parse", "v1.1.0^{commit}") == merged
    assert _git(repositories.origin, "cat-file", "-t", "v1.1.0") == "tag"
    assert _git(repositories.origin, "tag", "--list", "--format=%(contents:subject)", "v1.1.0") == (
        "Release version 1.1.0"
    )


def test_tag_pushes_no_other_tag(repositories):
    _open_release_pull_request(repositories)
    repositories.merge("release/v1.1.0")
    _git(repositories.checkout, "config", "push.followTags", "true")
    _git(repositories.checkout, "tag", "--annotate", "--message", "a try", "v1.0.1-try")

    assert release.tag_release(repositories.repository, "1.1.0", confirm=_yes, sign=False)

    assert _git(repositories.origin, "tag", "--list") == "v1.0.0\nv1.1.0"


def test_tag_refuses_a_section_changed_after_the_release_commit(repositories):
    _open_release_pull_request(repositories)
    maintainer = repositories.maintainer
    _git(maintainer, "fetch", "origin")
    _git(maintainer, "switch", "--create", "release", "origin/release/v1.1.0")
    changelog = (maintainer / "CHANGELOG.md").read_text()
    changelog = changelog.replace(
        " - fix: a bug.", " - fix: a bug ([#7](https://github.com/eclipse-csi/otterdog/pull/7))."
    )
    _commit(maintainer, {"CHANGELOG.md": changelog}, "docs: link the fix")
    # merged with rebase: main gets both commits of the pull request, and the first one adds the section
    _git(maintainer, "switch", "main")
    _git(maintainer, "merge", "--ff-only", "release")
    _git(maintainer, "push", "origin", "main")
    repository = repositories.repository

    with pytest.raises(release.ReleaseError, match=r"section 1\.1\.0 .* changed by [0-9a-f]+ docs: link the fix\."):
        release.tag_release(repository, "1.1.0", confirm=_yes, sign=False)

    assert not repositories.has_tag(repositories.origin, "v1.1.0")


def test_tag_refuses_an_entry_merged_after_the_release_pull_request(repositories):
    # a pull request opened before the release and merged after it: git puts its entry under the released version
    repositories.contribute()
    _open_release_pull_request(repositories)
    merged = repositories.merge("release/v1.1.0")
    repositories.merge("feature", "feat: contributed (#4)")
    repository = repositories.repository

    with pytest.raises(release.ReleaseError, match=r"changed by [0-9a-f]+ feat: contributed \(#4\)\."):
        release.tag_release(repository, "1.1.0", confirm=_yes, sign=False)

    assert not repositories.has_tag(repositories.origin, "v1.1.0")
    repositories.change_changelog(_move_contributed_entry_back, "docs: move the entry of #4 to the next release (#6)")
    assert release.tag_release(repository, "1.1.0", confirm=_yes, sign=False)
    assert _git(repositories.origin, "rev-parse", "v1.1.0^{commit}") == merged


def test_tag_before_the_merge_fails(repositories):
    _open_release_pull_request(repositories)
    repository = repositories.repository

    with pytest.raises(release.ReleaseError, match="merge the pull request"):
        release.tag_release(repository, "1.1.0", confirm=_yes, sign=False)

    assert not repositories.has_tag(repositories.origin, "v1.1.0")


def test_tag_a_version_that_is_not_the_first_section_fails(repositories):
    _open_release_pull_request(repositories)
    repositories.merge("release/v1.1.0")
    changelog = (repositories.maintainer / "CHANGELOG.md").read_text()
    # a section added below the latest one would not be the notes of the GitHub release
    changelog = changelog.replace("## [1.0.0]", "## [1.2.0] - 03/12/2026\n\n### Fixed\n\n - fix: x.\n\n## [1.0.0]")
    _commit(repositories.maintainer, {"CHANGELOG.md": changelog}, "docs: misplaced section")
    _git(repositories.maintainer, "push", "origin", "main")
    repository = repositories.repository

    with pytest.raises(release.ReleaseError, match=r"first versioned section .* is 1\.1\.0, not 1\.2\.0"):
        release.tag_release(repository, "1.2.0", confirm=_yes, sign=False)

    assert not repositories.has_tag(repositories.origin, "v1.2.0")


def test_tag_not_confirmed_pushes_nothing(repositories):
    _open_release_pull_request(repositories)
    repositories.merge("release/v1.1.0")

    assert not release.tag_release(repositories.repository, "1.1.0", confirm=_no, sign=False)

    assert not repositories.has_tag(repositories.origin, "v1.1.0")
    assert not repositories.has_tag(repositories.checkout, "v1.1.0")


def test_tag_that_cannot_be_pushed_is_deleted(repositories):
    _open_release_pull_request(repositories)
    repositories.merge("release/v1.1.0")
    hook = repositories.origin / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    repository = repositories.repository

    with pytest.raises(release.ReleaseError, match=re.escape("git push --no-follow-tags origin refs/tags/v1.1.0")):
        release.tag_release(repository, "1.1.0", confirm=_yes, sign=False)

    assert not repositories.has_tag(repositories.checkout, "v1.1.0")


def test_tag_refuses_a_released_version(repositories):
    repository = repositories.repository

    with pytest.raises(release.ReleaseError, match=re.escape("the tag v1.0.0 already exists")):
        release.tag_release(repository, "1.0.0", confirm=_yes, sign=False)


def test_main_refuses_an_invalid_version():
    with pytest.raises(SystemExit, match=re.escape("error: invalid version '1.2'")):
        release.main(["pr", "1.2"])
