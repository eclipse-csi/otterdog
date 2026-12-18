# Contribution Workflow

This document describes the typical workflow for contributing to Otterdog.

## Getting the source code

### Fork the repository
[Fork](https://docs.github.com/en/get-started/quickstart/fork-a-repo) the [repository](https://github.com/eclipse-csi/otterdog.git)
on GitHub and clone your fork locally.

```bash
git clone https://github.com/<your username>/otterdog.git
cd otterdog
```

### Add a git remote

Add a [remote](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/working-with-forks/configuring-a-remote-for-a-fork)
and regularly [sync](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/working-with-forks/syncing-a-fork)
to make sure you stay up-to-date with our repository:

```bash
git remote add upstream https://github.com/eclipse-csi/otterdog
git checkout main
git fetch upstream
git merge upstream/main
```

## Prepare development environment

Install otterdog development Python dependencies
```bash
make init
```

See [Development Setup](development_setup.md) for more details.

### Pre-commit hooks

The project extensively uses `pre-commit` hooks to ensure consistent source code formatting and type checking.
To enable `pre-commit` run the following:

```bash
poetry run prek install
```

## Check out a new branch and make your changes

Create a new branch for your changes.

```bash
# Checkout a new branch and make your changes
git checkout -b my-new-feature-branch
# Make your changes...
```

## Run tests

Run tests locally to make sure everything is working as expected.

```bash
# Run tests
make test
```

Note: Code coverage HTML is also available in `htmlcov/`

The end-to-end tests of the Playground of the dashboard, in `tests/webapp/playground/`, run in Firefox with
Playwright. They are skipped unless the assets of the webapp are built and Firefox is installed, which `make init`
does:

```bash
(cd otterdog/webapp/static && npm ci && npm run build)
poetry run pytest tests/webapp/playground
```

The scripts of the Playground also have unit tests, run with `npm test` in `otterdog/webapp/static`.

In `otterdog/webapp/static/package.json`, a package that the assets bundle or copy goes into `dependencies`, and a
build tool into `devDependencies`: the SBOM of the container image lists only the `dependencies` (see
`docker/Dockerfile`).

## Write docs

Otterdog docs are built with [Zensical](https://zensical.org/), check out its docs
for specific Markdown flavors (admonitions, content tabs, code annotations, snippets).

Relevant sources are:

* `docs/`: Site contents
* `zensical.toml`: Site config (navigation, theme, Markdown extensions)
* `docs-theme/` and `docs/assets/theme.css`: Theme overrides (Eclipse colors, hero of the home page)
* `docs_site.py`: Staging of the site for Zensical (playground links, settings from the environment)
* `.github/workflows/docs.yml`: Build and preview of every pull request, deployment of `main` to GitHub Pages
* `.github/workflows/docs-preview.yml`: Removal of the preview of a pull request when it is closed

Please always review your changes locally (some things render
differently, than you might be used from GitHub):

```bash
make docs-serve              # live preview on http://127.0.0.1:8000/
make docs                    # strict build into site/, broken links and anchors fail
```

Every pull request that changes the documentation is built strictly. When it comes from a branch of the repository,
its preview is published at `https://csi.eclipse.dev/otterdog-website-preview/pr-preview/pr-<number>/`, and a
comment on the pull request links it. The pull requests from forks are built without a preview: they have no access to
the token that publishes it.

Complete jsonnet examples, i.e. examples that define an organization with `orgs.newOrg` without omitting content
with `...` or using placeholders like `<github-id>`, get a link that opens them in the Playground of an otterdog
dashboard. The link is added by `docs_playground.py` when `docs_site.py` stages the site, the url of the dashboard is set by the
environment variable `OTTERDOG_URL` (`https://otterdog.eclipse.org` by default, an empty value omits the links):

```bash
OTTERDOG_URL=https://otterdog.example.org make docs-serve
```

To target the webapp of your development environment, use `make docs-serve-dev`, `make docs-serve-tunnel` or
`make docs-serve-ngrok`, see [Test the Playground with the documentation](testing.md#optional-test-the-playground-with-the-documentation).

The jsonnet examples of the [Configuration Guides](../userguide/guides/index.md) must be complete: the test
`tests/test_docs_examples.py` validates each of them against the example default configuration.

The Playground of the dashboard lists these examples from a catalog generated from the guides, and describes the
properties that it completes from a catalog generated from the [Reference](../reference/index.md), i.e. from the
property tables of its pages and from their "Jsonnet Function" sections. After changing an example or the reference,
update both catalogs, otherwise `tests/test_docs_playground.py` fails:

```bash
make playground-examples
```

## Update the changelog

A pull request with a change visible to users adds its entry to
[`CHANGELOG.md`](https://github.com/eclipse-csi/otterdog/blob/main/CHANGELOG.md), in the same pull request: the
changes are not collected at release time (see [Release Process](release_process.md)). Users are those of the CLI and
of the configuration (Jsonnet, default template, schemas), and the operators of the webapp and its GitHub App.

- Add the entry under `## [Unreleased]`, in the subsection that matches the change: `### Security`, `### Added`,
  `### Changed`, `### Deprecated`, `### Removed` or `### Fixed`, in that order. Append to the subsection if it exists.
- Keep it to one line: the conventional prefix of the change, what changed for users, and the links to the issue and
  to the pull request, which you can add once the pull request is open. The details belong to the issue, the pull
  request and the documentation.
- A breaking change starts with `**Breaking**:` and gives its migration path on the next lines.
- If your change modifies a behaviour that is not released yet, update its entry to describe the final behaviour
  instead of adding a second entry.
- Internal changes need no entry: tests, CI, refactorings, documentation only, development tooling, and dependency
  updates that users do not notice.
- The entry names no author: the GitHub release also lists every merged pull request with its author. The exception
  is the entry of a security advisory, whose fix is merged without a pull request: it links the advisory and credits
  the reporter and the authors of the fix.

```markdown
## [Unreleased]

### Added

 - feat(cli): apply only selected deletions with `--delete-filter` ([#939](https://github.com/eclipse-csi/otterdog/pull/939)).

### Changed

 - **Breaking**: the standard Jsonnet defaults set `sha_pinning_required` to `false` in the workflow settings of organizations and repositories ([#945](https://github.com/eclipse-csi/otterdog/issues/945), [#946](https://github.com/eclipse-csi/otterdog/pull/946)).
   An organization or a repository that requires SHA pinning in the GitHub web UI needs `sha_pinning_required: true` in its configuration, otherwise `apply` disables it.
```

A release renames `## [Unreleased]` to the section of its version. If one is made while your pull request is open,
update your branch from `main` and check that your entry is still under `## [Unreleased]`: git can merge it under the
released version without any conflict, and the release tooling then refuses the next release until the entry is
moved. When `CHANGELOG.md` conflicts with an entry of another pull request, keep both entries.

## Commit and push your changes

Commit your changes, push your branch to GitHub, and create a pull request.

Please follow the pull request template and fill in as much information as possible. Link to any relevant issues and include a description of your changes.

Give the pull request a title in the format of a conventional commit subject that describes the change, e.g.
`fix(rest): only retry idempotent requests`, rather than the name of the branch: the GitHub release lists the merged
pull requests by their titles.

When your pull request is ready for review, add a comment with the message "please review" and we'll take a look as soon as we can.


### Pull Requests

It should be extremely simple to get started and create a Pull Request.

Unless your change is trivial (typo, docs tweak etc.), please create an issue to discuss the change before
creating a pull request.

If you're looking for something to get your teeth into, check out the
["help wanted"](https://github.com/eclipse-csi/otterdog/issues?q=is%3Aissue%20state%3Aopen%20label%3A%22help%20wanted%22)
label on GitHub.

To make contributing as easy and fast as possible, you'll want to run tests and linting locally. Luckily,
Otterdog has few dependencies, doesn't require compiling and tests don't need access to databases, etc.
Because of this, setting up and running the tests should be very simple.
