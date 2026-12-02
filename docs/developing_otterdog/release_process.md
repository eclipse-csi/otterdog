# Release Process

Each pull request with a change visible to users adds its own entry to
[`CHANGELOG.md`](https://github.com/eclipse-csi/otterdog/blob/main/CHANGELOG.md), under `## [Unreleased]` (see
[Update the changelog](contribution_workflow.md#update-the-changelog)). A release does not collect the changes: it
gives the `[Unreleased]` section a version and a date, then tags that commit.

The GitHub release shows the section of the version from `CHANGELOG.md`, followed by the list that GitHub generates
of every pull request merged since the previous release, with its author, the new contributors, and the dependency
updates grouped apart (configured in `.github/release.yml`).

The version of the package comes from the git tag (`poetry-dynamic-versioning`): there is no version to change in
`pyproject.toml`.

The release process is performed by committers following these steps. The commands use `upstream` for the remote of
`eclipse-csi/otterdog`, as set up in the [contribution workflow](contribution_workflow.md#add-a-git-remote); if you
cloned `eclipse-csi/otterdog` directly, it is `origin`.

1. **Review the unreleased entries**: update `main` and the tags, check that the CI of `main` passes, then compare the
   `## [Unreleased]` section of `CHANGELOG.md` with the commits since the last release:

    ```bash
    git switch main
    git pull --ff-only upstream main
    git fetch --tags upstream
    git log --oneline $(git describe --tags --abbrev=0)..HEAD
    ```

    Every change visible to users has its entry, every breaking change gives its migration path, and no subsection is
    empty. A missing or wrong entry is fixed in the release commit. The generated list shows the titles of the
    merged pull requests: rename a pull request whose title does not describe its change before you tag.

2. **Choose the version** from the entries, following [semantic versioning](https://semver.org/):

    - a breaking change (an entry that starts with `**Breaking**:`): bump the major version (e.g., 1.2.0 → 2.0.0);
    - new features (`### Added`): bump the minor version (e.g., 1.2.0 → 1.3.0);
    - bug fixes only: bump the patch version (e.g., 1.2.0 → 1.2.1).

3. **Commit the release** on `main`. The commit only changes `CHANGELOG.md`:

    - rename `## [Unreleased]` to `## [X.Y.Z] - DD/MM/YYYY`, with the date of the release;
    - add a new, empty `## [Unreleased]` section above it, for the next pull requests.

    ```bash
    git commit -S -s -m "docs: changelog X.Y.Z" CHANGELOG.md
    git push upstream main
    ```

    The ruleset of `main` requires a pull request, but committers bypass it, which allows this direct push.

4. **Create the tag `vX.Y.Z` on the release commit**, in one of two ways:

    - from the command line, signed (recommended):

        ```bash
        git tag -s vX.Y.Z -m "Release version X.Y.Z"
        git push upstream vX.Y.Z
        ```

    - or in the GitHub web interface: **Releases** → **Draft a new release**, create the tag `vX.Y.Z` with the release
      commit as target (`main`, if nothing was merged after it), then **Publish release**. The tag is created when
      the release is published, not while it is a draft, and it is not signed. The title and the description can
      stay empty: the `Publish` workflow replaces them with `Otterdog vX.Y.Z` and the notes of the version.

    !!! warning

        A tag can be neither moved nor deleted (ruleset `tags-protection` of the repository): check the commit before
        you create it. The notes of the GitHub release are the first versioned section of `CHANGELOG.md` in the tagged
        commit, so a tag on an earlier commit publishes the notes of the previous release, and the release can then
        only be fixed by editing its notes by hand.

5. **Check the publication**: the tag starts the `Publish` workflow (`.github/workflows/publish.yml`), which builds
   the package and its SLSA provenance, publishes it to PyPI, pushes the container image `ghcr.io/eclipse-csi/otterdog`
   tagged with the version, and creates or updates the GitHub release with the notes of the version and the
   generated list of pull requests. Check that the workflow succeeded and that the GitHub release shows the notes of
   the new version.
