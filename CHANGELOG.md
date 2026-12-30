# Change Log

The changes that matter to users of otterdog. The [GitHub releases](https://github.com/eclipse-csi/otterdog/releases)
also list every pull request with its author, dependency updates included.

## [Unreleased]

### Added

 - feat(jsonnet): resolve imports of the defaults packaged with otterdog and open shared Playground snippets that use those imports ([#825](https://github.com/eclipse-csi/otterdog/issues/825), [#989](https://github.com/eclipse-csi/otterdog/pull/989)).
 - feat: use the default configuration packaged with otterdog when no `base_template` is configured, without fetching or vendoring it ([#825](https://github.com/eclipse-csi/otterdog/issues/825), [#856](https://github.com/eclipse-csi/otterdog/pull/856)).

### Changed

 - chore(sbom): publish the SBOM of the webapp image as `otterdog-webapp` on [sbom.eclipse.org](https://sbom.eclipse.org), with its front-end, and list in both SBOMs the code compiled into Python wheels, e.g. the OpenSSL of `cryptography`; the image no longer contains pip nor the Playwright driver, which the webapp does not use ([#981](https://github.com/eclipse-csi/otterdog/pull/981)).

### Fixed

 - fix(web): explain how to retry PR validation when a server error prevents Otterdog from setting the pending commit status ([#987](https://github.com/eclipse-csi/otterdog/pull/987)).
 - fix(webapp): keep working when Redis drops a connection or restarts: its commands are retried and give up after a few seconds on a node that does not answer, a task whose failure cannot be reported is recorded as failed instead of finished, and the leases that let a single worker run `/internal/init`, `/internal/check`, the refresh of the pull request statistics or an update of the auto-merge status are kept in MongoDB, so that a restart of Redis no longer lets a second worker start the same work ([#986](https://github.com/eclipse-csi/otterdog/pull/986)).
 - fix(rest): wait up to 60 seconds for GitHub to process the attachment of a code security configuration: when an `apply` attached it to several repositories, a repository whose attachment took longer than 10 seconds failed, and its other settings were not applied ([#978](https://github.com/eclipse-csi/otterdog/pull/978)).
 - fix(rest): read all app installations of an organization: `import`, `plan`, `apply` and the app commands no longer fail with `'NoneType' object is not subscriptable` when GitHub returns `null` entries in the list of installations, and apps beyond the first 30 installations are resolved by name in rulesets and actions policies ([#996](https://github.com/eclipse-csi/otterdog/pull/996)).
 - fix(cli): `install-app` and `uninstall-app` resolve the web UI credentials of the bot account again (username, password and 2FA seed), which they need to install or uninstall an app in the GitHub web UI: since 1.4.0, they failed with `username not available` whenever there was an app to install or uninstall. Without them, they report invalid credentials and exit with 1 when there is an app to install or uninstall, while the API token is still enough when there is nothing to do ([#998](https://github.com/eclipse-csi/otterdog/pull/998)).
 - fix: `validate` checks every `include_repo_names` and `exclude_repo_names` pattern of an organization ruleset against all repositories, instead of reporting the patterns after the first one as matching no repository, and its warning no longer fails on a pattern containing `[`. With `protect_repo_names`, it no longer fails with `object of type '_Unset' has no len()` when `include_repo_names` is not set, and warns about an empty `include_repo_names` whatever `exclude_repo_names` holds, as such a ruleset targets no repository ([#1002](https://github.com/eclipse-csi/otterdog/pull/1002)).

## [1.9.0] - 30/11/2026

### Added

 - feat: manage the GitHub Actions setting `sha_pinning_required` of organizations and repositories, which requires actions to be pinned to a full-length commit SHA ([#945](https://github.com/eclipse-csi/otterdog/issues/945), [#946](https://github.com/eclipse-csi/otterdog/pull/946)).
   When an organization requires SHA pinning, the setting of its repositories is ignored.
 - feat: manage the actions policies of organizations and repositories, which restrict the actors and the events that can run their workflows ([#945](https://github.com/eclipse-csi/otterdog/issues/945), [#947](https://github.com/eclipse-csi/otterdog/pull/947)).
   The rules that otterdog does not support yet, e.g. **Require lockfile** whose rule GitHub does not publish in its API, are kept when a policy is updated.
   A policy added while a policy of the same name already exists on GitHub, e.g. created in the web UI, updates it instead of failing with `Name must be unique`.
   The policies are only managed with a default configuration that defines `newOrgActionsPolicy` and `newRepoActionsPolicy`, and the policies that are not configured are only deleted with `--delete-resources`.
 - feat(cli): apply only selected deletions with --delete-filter by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/939
 - feat(web): explain in the validation comment why a pull request cannot be auto-merged by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/943
 - feat(web): add /internal/ready and run init and check once at a time by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/949

### Changed

 - **Breaking**: the standard Jsonnet defaults set `sha_pinning_required` to `false` in the workflow settings of organizations and repositories ([#945](https://github.com/eclipse-csi/otterdog/issues/945), [#946](https://github.com/eclipse-csi/otterdog/pull/946)).
   An organization or a repository that requires SHA pinning in the GitHub web UI needs `sha_pinning_required: true` in its configuration, otherwise `apply` disables it.
 - test: isolate the credentials tests from the local environment by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/940
 - Perf/parallel repo loading by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/942
 - chore(deps-dev): bump dnspython from 2.9.0 to 2.9.2 in the python-security group across 1 directory by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/948
 - chore(deps): bump the github-actions group with 2 updates by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/953
 - chore(deps-dev): bump types-aiofiles from 25.1.0.20260518 to 25.1.0.20261107 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/957
 - chore(deps): bump the python-minor-patch group across 1 directory with 8 updates by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/955
 - chore(deps-dev): bump types-pyyaml from 6.0.12.20261030 to 6.0.12.20261103 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/956
 - chore(deps): bump the npm-minor-patch group in /otterdog/webapp/static with 4 updates by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/952
 - Docs/rework workflow guides by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/951
 - docs: add instructions and skills for AI coding agents by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/959
 - Chore/python 3.15 by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/958
 - docs: align SECURITY.md with the Eclipse baseline policy by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/966
 - chore(deps): bump the npm-minor-patch group in /otterdog/webapp/static with 6 updates by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/968
 - chore(deps): bump node from `c9f0236` to `6bd9ab4` in /docker by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/969
 - chore(deps): bump the python-minor-patch group with 9 updates by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/970
 - chore(deps-dev): bump types-pyyaml from 6.0.12.20261103 to 6.0.12.20261113 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/971

### Removed

 - **Breaking**: remove the `dependency_track_upload` policy, SBOMs are uploaded to Dependency-Track with [pia](https://github.com/eclipse-csi/pia) instead ([#944](https://github.com/eclipse-csi/otterdog/pull/944)).
   The policy files of type `dependency_track_upload` from the `policies` directory of the otterdog config repository and from `otterdog/policies` of the config repositories of the organizations can be deleted: a file that is left is skipped, but logged as an error each time the policies are loaded.
   The stored policy and its status are removed, and disappear from the dashboard, when the policies of an organization are fetched the next time.
   The settings `DEPENDENCY_TRACK_URL` and `DEPENDENCY_TRACK_TOKEN` are no longer used.
   The GitHub App no longer needs to subscribe to `workflow_run` events: unsubscribe it, the deliveries are ignored until then.
 - chore(webapp): remove the dependency_track_upload policy by @lukpueh in https://github.com/eclipse-csi/otterdog/pull/944

### Fixed

 - fix(cli): exit without a traceback when interrupted at startup by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/937
 - fix(web): perform the 2FA checkup requested by GitHub on web login by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/938
 - fix(repo): stop reporting code scanning languages added by GitHub by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/941
 - fix(web): validate the merge commit of a pull request by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/950
 - fix(rest): only retry idempotent requests by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/960
 - fix(cli): report failures of delete-file and dispatch-workflow by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/961
 - fix(cli): keep errors and logs out of JSON written to stdout by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/963
 - fix(rest): only ignore a 422 for an already deleted reference by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/964
 - fix(rest): raise on a rate limit when reading immutable release settings by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/962
 - Fix/auto merge comment by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/965
 - fix(webapp): find a text in the editors of the playground by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/967
 - fix(rest): wait for pending code security attachments and retry on 409 by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/972

## [1.8.0] - 10/11/2026

### Security

 - fix(credentials): invoke the `pass` and `bitwarden` CLIs without a shell, fixes CVE-2026-123717 ([GHSA-886p-g538-rcmp](https://github.com/eclipse-csi/otterdog/security/advisories/GHSA-886p-g538-rcmp)), reported by @kiki156578, fixed by @mbarbero and @heurtematte

### Added

 - feat: allow to ignore repository environments with exclude_environments by @netomi in https://github.com/eclipse-csi/otterdog/pull/887
 - feat: manage Dependabot and Codespaces secrets by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/890
 - feat: validate configurations with otterdog in the playground by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/891
 - feat(org): manage code security configurations by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/892
 - Feat/ruleset additional rule types by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/900
 - Feat/dashboard theme by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/912
 - Feat/team idp sync by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/911
 - feat: warn when base_template references a branch by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/921
 - feat: allow to disable the web ui by default via otterdog.json by @netomi in https://github.com/eclipse-csi/otterdog/pull/913
 - feat: support a local base template by @netomi in https://github.com/eclipse-csi/otterdog/pull/917
 - feat: restrict the secrets that an organization can reference by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/923

### Changed

 - **Breaking**: move the standard Jsonnet defaults from `examples/template` to `otterdog/resources/defaults` and ship them with the otterdog package ([#889](https://github.com/eclipse-csi/otterdog/pull/889)).
   Configurations using `https://github.com/eclipse-csi/otterdog#examples/template/otterdog-defaults.libsonnet` with a ref that includes this change (e.g. `@v1.8.0` or `@main`) need to update:
   - `defaults.jsonnet.base_template` in `otterdog.json` to `https://github.com/eclipse-csi/otterdog#otterdog/resources/defaults/otterdog-defaults.libsonnet@<ref>`
   - the import statement of every organization configuration from `import 'vendor/otterdog/examples/template/otterdog-defaults.libsonnet'` to `import 'vendor/otterdog/otterdog/resources/defaults/otterdog-defaults.libsonnet'`

   Configurations pinned to an earlier release tag are not affected.
 - **Breaking**: the standard Jsonnet defaults define the functions of Dependabot and Codespaces secrets ([#890](https://github.com/eclipse-csi/otterdog/pull/890)).
   Configurations using them need credentials that can read these secrets, e.g. a GitHub App with the `Codespaces secrets`, `Dependabot secrets`, `Organization codespaces secrets` and `Organization dependabot secrets` permissions, see [Create a GitHub App](https://csi.eclipse.dev/otterdog/operating_otterdog/install/#create-a-github-app).
 - **Breaking**: secret names that are not uppercase are reported as an error by the validation, as GitHub normalizes secret names to uppercase ([#890](https://github.com/eclipse-csi/otterdog/pull/890)).
 - **Breaking**: a failure to read the secrets of an organization, a repository or an environment aborts the operation, instead of being considered as no secrets ([#890](https://github.com/eclipse-csi/otterdog/pull/890)).
   Codespaces secrets that GitHub does not make available for an organization are skipped ([#914](https://github.com/eclipse-csi/otterdog/pull/914)).
 - **Breaking**: the values used to look up credentials with the `pass` and `bitwarden` providers are no longer subject to shell expansion (see Security below).
   A configuration relying on `$VARIABLE`, `~` or globbing inside a bitwarden item id or a pass key must resolve it beforehand, or use the `env` credential provider.
 - refactor: move standard Jsonnet templates into package resources by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/889
 - chore: run the tests in parallel by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/899
 - docs: build the documentation with Zensical by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/908
 - docs: link the documentation at csi.eclipse.dev instead of Read the Docs by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/909
 - website official artwork by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/910
 - chore(deps-dev): bump dnspython from 2.8.0 to 2.9.0 in the python-security group across 1 directory by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/896
 - chore(deps): bump the npm-minor-patch group in /otterdog/webapp/static with 4 updates by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/901
 - chore(deps): bump the github-actions group with 2 updates by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/902
 - chore(deps-dev): bump the python-minor-patch group with 4 updates by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/903
 - chore(deps-dev): bump the python-minor-patch group with 5 updates by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/931
 - chore(deps): bump the npm-minor-patch group in /otterdog/webapp/static with 4 updates by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/928
 - chore(deps): bump rossjrw/pr-preview-action from 1.8.1 to 1.8.2 in the github-actions group by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/930
 - chore(deps-dev): bump types-requests from 2.33.0.20261006 to 2.33.0.20261030 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/932
 - chore(deps-dev): bump types-pyyaml from 6.0.12.20260906 to 6.0.12.20261030 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/935
 - chore(deps-dev): bump pytest-asyncio from 1.4.1 to 1.4.1.post1 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/934
 - chore(deps-dev): bump types-hvac from 2.4.0.20260731 to 2.4.0.20261102 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/933
 - chore(deps): bump cm6-graphql from 0.2.2 to 1.0.0 in /otterdog/webapp/static by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/929
 - chore(deps): declare graphql as a direct dependency of the webapp by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/936

### Fixed

 - fix: do not flag every workflow settings change as cost-related by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/885
 - fix: translate deprecated code scanning language javascript-typescript by @netomi in https://github.com/eclipse-csi/otterdog/pull/888
 - recheck approvals when merging a pull request via /otterdog merge by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/895
 - fix: generate the SBOM with cyclonedx-bom 7.6.0 by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/898
 - fix: respect custom templates throughout the playground by @AlexanderLanin in https://github.com/eclipse-csi/otterdog/pull/893
 - fix: do not remove the teams managed outside otterdog when applying a pull request by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/905
 - fix: find the base of a rebase-merged pull request before GitHub associates its commits by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/904
 - Fix/installation before config by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/906
 - fix(custom-property): default values_editable_by to org_actors by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/907
 - fix: skip Codespaces secrets that GitHub does not make available by @netomi in https://github.com/eclipse-csi/otterdog/pull/914
 - fix: write lists with a null default as replacement in generated jsonnet by @netomi in https://github.com/eclipse-csi/otterdog/pull/916
 - fix: only retrieve workflow settings defined by the default config on import by @netomi in https://github.com/eclipse-csi/otterdog/pull/919
 - fix: send javascript-typescript when updating the code scanning default setup by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/922
 - fix: do not send team permissions when updating repository settings by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/924
 - fix: ignore the private pages setting reported for non-enterprise plans by @netomi in https://github.com/eclipse-csi/otterdog/pull/925
 - fix: synchronize the otterdog processes updating the same base template by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/927

## [1.7.1] - 28/10/2026

### Changed

* chore(deps-dev): bump the python-minor-patch group with 2 updates by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/883
* chore(deps): bump pypa/gh-action-pypi-publish from 1.14.2 to 1.14.3 in the github-actions group by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/882

### Fixed

* fix: execute background tasks scheduled as callable objects by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/884


## [1.7.0] - 27/10/2026

### Added

 - feat: support individual users as ruleset bypass actors by @jacksonsr451 in https://github.com/eclipse-csi/otterdog/pull/779
 - feat:group dependabot update by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/838
 - Configuration guides playground by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/878
 - feat: make web client timeout configurable via OTTERDOG_WEB_TIMEOUT by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/880
 - feat: report GitHub API usage statistics by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/881

### Changed

 - docs: add custom properties permissions to the GitHub App setup by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/774
 - chore(deps-dev): bump ruff from 0.16.6 to 0.16.8 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/789
 - chore(deps-dev): bump python-slugify from 9.0.0 to 9.1.0 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/788
 - chore(deps): bump github/gh-aw-actions/setup from 0.88.8 to 0.89.17 in the github-actions group by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/787
 - chore(deps-dev): bump tox from 4.61.4 to 4.63.0 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/786
 - chore(deps-dev): bump semver from 3.0.4 to 3.1.0 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/785
 - chore(deps): bump playwright from 1.62.0 to 1.63.0 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/784
 - chore(deps): bump moment from 2.30.1 to 2.31.0 in /otterdog/webapp/static by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/807
 - chore(deps): bump urllib3 from 2.7.0 to 2.8.0 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/808
 - chore(deps): bump pyjwt from 2.14.0 to 2.15.0 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/810
 - chore(deps-dev): bump virtualenv from 21.7.9 to 21.7.13 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/809
 - refactor: encapsulate organization diffs in DiffResult by @AlexanderLanin in https://github.com/eclipse-csi/otterdog/pull/782
 - chore(deps): bump pyjwt from 2.15.0 to 2.15.1 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/816
 - chore(deps): bump github/gh-aw-actions/setup from 0.89.17 to 0.90.0 in the github-actions group by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/814
 - chore(deps-dev): bump pymdown-extensions from 12.0.1 to 12.1 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/813
 - chore(deps): bump multidict from 6.8.0 to 6.9.1 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/819
 - chore(deps-dev): bump werkzeug from 3.1.8 to 3.1.9 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/818
 - chore: track npm dependencies with dependabot by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/820
 - chore(deps-dev): bump tox from 4.63.0 to 4.64.4 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/823
 - chore(deps-dev): bump pymongo from 4.18.1 to 4.18.2 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/812
 - chore(deps-dev): bump prek from 0.5.3 to 0.5.4 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/824
 - chore(deps): bump codemirror-graphql from 2.1.1 to 2.2.9 in /otterdog/webapp/static by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/821
 - chore(deps-dev): bump python-slugify from 9.1.0 to 9.1.2 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/815
 - chore(deps-dev): bump ruff from 0.16.8 to 0.16.9 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/811
 - chore(deps): bump admin-lte from 3.2.0 to 4.9.1 in /otterdog/webapp/static by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/822
 - chore(deps-dev): bump ruff from 0.16.9 to 0.16.10 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/837
 - chore(deps-dev): bump tox from 4.64.4 to 4.64.7 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/836
 - chore(deps): bump python-dotenv from 1.2.3 to 1.2.4 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/835
 - chore(deps): bump gitpython from 3.1.62 to 3.2.0 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/834
 - chore(deps): bump codemirror from 5.65.18 to 6.0.2 in /otterdog/webapp/static by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/832
 - chore(deps): bump chart.js from 4.4.6 to 4.5.1 in /otterdog/webapp/static by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/828
 - chore(deps-dev): bump mypy from 2.3.1 to 2.4.0 in the python-minor-patch group across 1 directory by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/840
 - chore(deps): bump highlight.js from 11.10.0 to 11.12.0 in /otterdog/webapp/static by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/831
 - chore(deps): bump @fortawesome/fontawesome-free from 6.6.0 to 7.3.1 in /otterdog/webapp/static by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/830
 - chore(deps-dev): bump vite from 8.1.5 to 8.3.2 in /otterdog/webapp/static by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/829
 - chore(deps-dev): bump vite from 8.3.2 to 8.3.3 in /otterdog/webapp/static by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/846
 - chore(deps-dev): bump husky from 9.1.6 to 9.1.7 in /otterdog/webapp/static by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/845
 - chore(deps): bump the python-minor-patch group with 3 updates by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/849
 - chore(deps-dev): bump types-jsonschema from 4.26.0.20260518 to 4.26.0.20261006 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/851
 - chore(deps-dev): bump types-requests from 2.33.0.20260906 to 2.33.0.20261006 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/850
 - chore(deps): bump admin-lte from 4.9.1 to 4.10.0 in /otterdog/webapp/static by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/847
 - docs: document team_permissions of repositories by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/853
 - Replace jsgrid with datatables by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/852
 - chore(deps): bump marked from 15.0.0 to 18.1.0 in /otterdog/webapp/static by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/844
 - gh pages custom domain by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/858
 - chore(deps): bump the python-minor-patch group with 9 updates by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/863
 - chore(deps): bump the github-actions group with 4 updates by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/862
 - chore(deps): bump python from 3.12-slim to 3.14-slim in /docker by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/861
 - chore(deps-dev): bump vite from 8.3.3 to 8.3.4 in /otterdog/webapp/static by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/860
 - chore(deps): bump marked from 18.1.0 to 18.1.1 in /otterdog/webapp/static by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/859
 - chore(deps-dev): bump virtualenv from 21.7.13 to 21.14.9 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/866
 - chore(deps): bump the npm-minor-patch group in /otterdog/webapp/static with 3 updates by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/875
 - chore(deps): bump the python-minor-patch group with 6 updates by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/874
 - chore(deps): bump the python-security group across 1 directory with 4 updates by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/877
 - chore(deps): bump certifi from 2026.7.22 to 2026.10.19 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/868

### Fixed

 - Fix grammatic issues in validation warnings by @fredg02 in https://github.com/eclipse-csi/otterdog/pull/771
 - fix: validate code scanning languages for new repositories by @jacksonsr451 in https://github.com/eclipse-csi/otterdog/pull/767
 - Prevent Issue Triage from spending its only comment on draft output by @heurtematte with @Copilot in https://github.com/eclipse-csi/otterdog/pull/769
 - fix: do not drop webhook events whose payload cannot be formatted by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/775
 - Apply all commits of rebase-merged pull requests by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/773
 - fix: only disable code scanning of new repos when it is configured by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/791
 - fix: validate required status checks of rulesets by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/790
 - fix: do not revert pull request status with an outdated snapshot by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/792
 - fix: model allowed_merge_methods in the pull_request ruleset rule by @c-vigo in https://github.com/eclipse-csi/otterdog/pull/777
 - fix: agent workflow with dependabot by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/827
 - Fix: bound installation refresh tasks by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/843
 - Apply fixes from PR 664 by @mbarbero in https://github.com/eclipse-csi/otterdog/pull/665
 - fix: mark private repository creation and conversion as cost-related by @AlexanderLanin in https://github.com/eclipse-csi/otterdog/pull/854
 - fix: store the config of a blueprint changed along with its description by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/864
 - Fix/drop quart flask patch by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/865
 - fix: detect and apply repository team access removals by @AlexanderLanin in https://github.com/eclipse-csi/otterdog/pull/842
 - ignore repository permissions of excluded teams by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/879

## [1.6.1] - 24/09/2026

### Fixed

 - Fix cost policy auto merge by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/770

## [1.6.0] - 23/09/2026

### Added

 - Dependabot support python by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/744
 - Pull Request Statistics dashboard by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/752
 - Add AI-assisted issue triage workflow via GitHub Agentic Workflows by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/759

### Changed

 - chore(deps): bump the github-actions group with 2 updates by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/742
 - chore(deps): bump gitpython from 3.1.58 to 3.1.59 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/743
 - chore(deps-dev): bump quart from 0.20.0 to 0.22.0 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/745
 - chore(deps-dev): bump quart-auth from 0.10.1 to 0.12.0 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/747
 - chore(deps-dev): bump pymongo from 4.9.1 to 4.17.0 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/748
 - chore(deps-dev): bump quart-redis from 2.0.0 to 3.0.0 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/746
 - chore(deps-dev): bump pymongo from 4.17.0 to 4.18.0 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/750
 - chore(deps-dev): bump pymongo from 4.18.0 to 4.18.1 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/753
 - chore(deps-dev): bump prek from 0.5.2 to 0.5.3 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/758
 - chore(deps): bump pyjwt from 2.13.0 to 2.14.0 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/754
 - chore(deps-dev): bump python-slugify from 8.0.4 to 9.0.0 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/757
 - chore(deps): bump docker/build-push-action from 7.3.0 to 7.4.0 in the github-actions group by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/756
 - chore(deps-dev): bump pymdown-extensions from 11.0.2 to 12.0.1 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/755

### Fixed

 - Handle null ref conditions in disabled rulesets by @AlexanderLanin in https://github.com/eclipse-csi/otterdog/pull/751
 - fix: raise out-of-sync notification level by @jacksonsr451 in https://github.com/eclipse-csi/otterdog/pull/765
 - Fix blueprint dismissed by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/766

## [1.5.0] - 07/09/2026

### Added

 - feat(org-settings): add deploy_keys_enabled_for_repositories support by @gdams in https://github.com/eclipse-csi/otterdog/pull/643
 - Add pull_request_template by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/740
 - Add GITHUB_APPROVAL_TEAMS, handle configurable approval teams by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/715
 - Support GitHub Actions cache storage limits by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/739
 - feat(custom-property): add values_editable_by support by @gdams in https://github.com/eclipse-csi/otterdog/pull/642

### Changed

 - Adapt skaffold dev to the otterdog helm chart 1.2.0 by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/706
 - chore(deps): bump the github-actions group with 3 updates by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/709
 - chore(deps): bump gitpython from 3.1.52 to 3.1.54 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/710
 - chore(deps): bump postcss from 8.5.12 to 8.5.23 in /otterdog/webapp/static by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/711
 - chore(deps-dev): bump pymdown-extensions from 10.21.3 to 11.0 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/708
 - chore(deps-dev): bump vite and vite-plugin-static-copy in /otterdog/webapp/static by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/696
 - chore(deps): bump the github-actions group with 2 updates by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/720
 - chore(deps): bump gitpython from 3.1.54 to 3.1.57 by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/721
 - Upgrade Ruff and prek by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/724
 - Pin dependency-track chart to 1.3.0 for scaffold by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/728
 - Optimize docker build for scaffold by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/727
 - ngrok as a tailscale alternative for dev tunnel by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/730
 - Upload SBOMs to sbom.eclipse.org with pia by @lukpueh in https://github.com/eclipse-csi/otterdog/pull/733
 - chore(deps): bump the github-actions group across 1 directory with 2 updates by @dependabot[bot] in https://github.com/eclipse-csi/otterdog/pull/734
 - chore(otterdog): pinning workflows due to blueprint `pin-workflows` by @eclipse-otterdog[bot] in https://github.com/eclipse-csi/otterdog/pull/736

### Fixed

 - Failfast when required configuration is missing, empty or not trim by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/712
 - fix: docker-compose deployment by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/707
 - Manage already deleted branch by github by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/713
 - Potential memory leak in macos large runners policy by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/714
 - Wrap git connection and allow explicit cleanup after checkout by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/716
 - fix update symlink when otterdog location changes by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/719
 - Warn on unknown properties found while validating organization by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/718
 - fix password_store_dir with .otterdog-defaults.json by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/725
 - fix: ruff linter with TRY004 by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/726
 - fix ruleset on private repo regarding paid plan by @heurtematte in https://github.com/eclipse-csi/otterdog/pull/731

## [1.4.0] - 24/07/2026

### Added

 - Add support for environment secrets and variables ([#537](https://github.com/eclipse-csi/otterdog/issues/537))
 - Add support for `prevent_self_review` on environments ([#641](https://github.com/eclipse-csi/otterdog/issues/641))
 - Add environment variables and secrets [[#689]](https://github.com/eclipse-csi/otterdog/pull/689)

### CHANGED

 - Make --author mandatory for open-pr [[#691]](https://github.com/eclipse-csi/otterdog/pull/691)
 - Enhance scaffold [[#683]](https://github.com/eclipse-csi/otterdog/pull/683)
 - docs: enhance testing documentation [[#679]](https://github.com/eclipse-csi/otterdog/pull/679)

### Fixed

 - Retry loading org settings pages via the web UI on a transient 404, which can occur right after an organization has been created Handle transient 404 on organization repository-defaults during first import [[#659]](https://github.com/eclipse-csi/otterdog/pull/659), issue:([#649](https://github.com/eclipse-csi/otterdog/issues/649))

 - Workflow file parsing error [[#684]](https://github.com/eclipse-csi/otterdog/pull/684)
 - Handle invalid workflow YAML in PinWorkflowTask [[#685]](https://github.com/eclipse-csi/otterdog/pull/685)
 - fix: stylesheet on 404 pages [[#687]](https://github.com/eclipse-csi/otterdog/pull/687)
 - Dont access web ui credentials for operations that do not need them ([#693](https://github.com/eclipse-csi/otterdog/issues/693))
 - Fix provider transformation for ruleset status checks ([#695](https://github.com/eclipse-csi/otterdog/issues/695))
 - Add `python-dotenv` as a main depdendency as required by the `EnvVault` [[#698]](https://github.com/eclipse-csi/otterdog/pull/698) issue:([#692](https://github.com/eclipse-csi/otterdog/issues/692))
 - fix: only access tokens in operations if web ui access is permitted [[#699]](https://github.com/eclipse-csi/otterdog/pull/699)
 - fix: support integration_ids for status checks [[#700]](https://github.com/eclipse-csi/otterdog/pull/700)
 - Handle mongodb uri with alternative authSource [[#702]](https://github.com/eclipse-csi/otterdog/pull/702)


## [1.3.4] - 29/06/2026

### Fixed

 - Fix ruleset default value when UNSET ([#675](https://github.com/eclipse-csi/otterdog/pull/675))
 - Don't send `allowed_values` for `string`/`true_false` custom properties ([#653](https://github.com/eclipse-csi/otterdog/pull/653))
 - Strip OTTERDOG_CONFIG_TOKEN and fix log info for config_file_path ([#677](https://github.com/eclipse-csi/otterdog/pull/677))

## [1.3.3] - 08/05/2026

### Fixed

 - Fix signature of import_callback when evaluating jsonnet files or snippets

## [1.3.2] - 07/05/2026

### Fixed

 - Confine jsonnet imports to the org configuration directory in the webapp, and replace raw evaluator exception text with a friendly message in pull request validation comments

### Changed

 - Replace string-based webhook event filter expressions with direct callables, and require `GITHUB_WEBHOOK_SECRET` to be configured at startup so the `X-Hub-Signature` header is always validated

## [1.3.1] - 06/05/2026

### Added

 - Add team_permissions support to repository ([#623](https://github.com/eclipse-csi/otterdog/pull/612))
 - Add tests for workflow validation settings ([#633](https://github.com/eclipse-csi/otterdog/pull/633))
 - Add support for `OTTERDOG_CONFIG_ROOT` environment variable ([#632](https://github.com/eclipse-csi/otterdog/pull/632))

### Fixed

 - Skip fork PR approval API calls for private repositories to avoid 422 errors from GitHub ([#635](https://github.com/eclipse-csi/otterdog/issues/635))

## [1.3.0] - 30/03/2026

### Added

 - Environment-based credential provider ([#593](https://github.com/eclipse-csi/otterdog/pull/593))
 - Auto-Comment on auto-merge problems ([#603](https://github.com/eclipse-csi/otterdog/pull/603))
 - Support for workflow setting `fork_pr_approval_policy` ([#576](https://github.com/eclipse-csi/otterdog/pull/576))
 - Added HashiCorp Vault credential provider support with hvac library integration ([#540](https://github.com/eclipse-csi/otterdog/pull/540))
 - Added flag `--only-secrets` to only process secret changes

### Changed

 - Fix web-login ([#597](https://github.com/eclipse-csi/otterdog/pull/597))

### Fixed

 - Fix printing of changes for nested dicts

## [1.2.0] - 12/02/2026

### Added

 - Support for config files written in jsonnet ([#542](https://github.com/eclipse-csi/otterdog/pull/542))

### Changed

 - Do not take `in-sync` into account anymore when deciding if a PR can be automerged.

### Fixed

 - Correctly handle rulesets with empty `status_checks`. ([#562](https://github.com/eclipse-csi/otterdog/issues/562))

## [1.1.1] - 21/11/2025

### Added

 - Adding "Rust" support for Code Scanning
 - Remove the out of sync PR comment
 - Code scanning language check for repositories ([#507](https://github.com/eclipse-csi/otterdog/issues/507))

### Fixed

 - Resolve status checks to their fully-qualified name for `OrgRulesets` as the GH API only returns the `integration_id`. ([#491](https://github.com/eclipse-csi/otterdog/issues/491))
 - Fix renaming a repository and modifying settings in a single operation. ([#472](https://github.com/eclipse-csi/otterdog/issues/472))
 - Fix crashes during webapp startup in multi-worker environments.

## [1.1.0] - 04/09/2025

### Added

 - Add Documentation for Otterdog Web App deployment
 - Add support for marking organizations as archived and to ignore them. ([#463](https://github.com/eclipse-csi/otterdog/issues/463))
 - Add new check-status CLI command. This outputs a json file of with sync, validation, and archival status of organizations. ([#457](https://github.com/eclipse-csi/otterdog/issues/457))
 - Added support for setting `gh_pages_visibility` in repositories. ([#474](https://github.com/eclipse-csi/otterdog/pull/474))
 - Added support for setting `members_can_create_private_pages` in organization settings. ([#474](https://github.com/eclipse-csi/otterdog/pull/474))

### Changed

 - Make the `sync-check` always succeed to not prevent PRs from being merged due to unrelated changes in the live settings.
 - Contributing documentation to include instructions for Otterdog Web App

### Fixed

 - Fixed GitHub Page updates due missing required fields ([#450](https://github.com/eclipse-csi/otterdog/pull/455))
 - Properly escape string values when passing them to a rich Console. ([#440](https://github.com/eclipse-csi/otterdog/issues/440))
 - Fixed regression of live settings and expected code scanning default setup ([#458](https://github.com/eclipse-csi/otterdog/issues/458))

## [1.0.4] - 22/05/2025

 - Fixed filter invalid codeql lang values returned by gh api ([#435](https://github.com/eclipse-csi/otterdog/pull/435))
 - Documentation improvement
 - Dependencies updates for otterdog

## [1.0.3] - 23/04/2025

### Fixed

 - Dependencies updates for otterdog
 - Minor development docs and build updates

## [1.0.2] - 23/04/2025

### Fixed

 - Fixed support for using common DNS in MongoDB URL configuration ([#417](https://github.com/eclipse-csi/otterdog/pull/417))

## [1.0.1] - 08/04/2025

### Fixed

- Fixed support for `actions` as code scanning language ([#411](https://github.com/eclipse-csi/otterdog/pull/411))
- Fixed coercion of `has_discussion` property in case the repository is the source of organization discussions.
- Fixed importing an organization that has multiple custom properties defined.
- Fixed updating organization teams with `local-apply` operation.


## [1.0.0] - 28/02/2025

### Changed

- Changed severity of validation messages wrt to missing 'github-pages' environments from WARNING to INFO.


## [0.11.0] - 20/02/2025

### Added

- Added policy `dependency_track_upload` to upload SBOM data from workflows to a dependency track instance.
- Added operations `list-blueprints` and `approve-blueprints` to list and approve remediation PRs created for specific organizations.
- Added support for teams.
- Use asyncer to speed up retrieval of live settings. ([#209](https://github.com/eclipse-csi/otterdog/issues/209))

### Changed

- Updated development environment to use `poetry` version `2.0.0` and changed license classifier to `EPL-2.0`. ([#328](https://github.com/eclipse-csi/otterdog/issues/328))
- Changes the `exclude_team` filter to not consider teams defined in the default config.
- Converted workflow related settings into an embedded model object.
- Included option `repo-filter` of diff related operations already when getting live data from GitHub to speed up execution.

### Fixed

- Fixed display of forced updates in `plan` operations.

## [0.10.0] - 20/12/2024

### Added

- Added support for organization roles.
- Added operation `check-token-permissions` to list all granted and missing scopes for the cli token.
- Added option to specify reviewers for blueprint type `append_configuration`.
- Added view for currently active remediation PRs for configured blueprints.

### Changed

- Adapted default template for GitHub organizations to take an additional parameter: project_name.
- Changed accessing security managers of an organization using the organization roles api. ([#365](https://github.com/eclipse-csi/otterdog/issues/365))
- Disabled adding automatic help comments for bot users creating a pull request in the config repo.
- Disabled checking of team membership for bot users creating a pull request in the config repo.

### Fixed

- Fixed displaying changes when settings `squash_merge_commit_title` and `squash_merge_commit_message` were changed at the same time.
- Prevented setting `private_vulnerability_reporting_enabled` for private repositories.
- Prevented wrapping of long texts when importing the configuration.


## [0.9.0] - 09/12/2024

### Added

- Added validation rules for `squash` and `merge` commit title and message settings of a repository.
- Added new blueprint `scorecard_integration` to integrate OSSF Scorecard evaluations. ([#345](https://github.com/eclipse-csi/otterdog/issues/345))
- Added new blueprint `append_configuration` to append configuration snippets depending on certain conditions.
- Added support for organization rulesets. ([#158](https://github.com/eclipse-csi/otterdog/issues/158))
- Added support for templates in `required-file` blueprints. ([#322](https://github.com/eclipse-csi/otterdog/issues/322))
- Added support for a `post-add-objects` hook in the default configuration that gets executed after resources have been added. ([#318](https://github.com/eclipse-csi/otterdog/issues/318))
- Added new blueprint `pin_workflow` to pin used GitHub actions in workflows.
- Added new blueprint `required_file` to create files in repositories.
- Added a new operation `list-advisories` to list GitHub Security Advisories for organizations.

### Changed

- Added raising an `InsufficientPermissionsException` if the token lacks required OAuth scopes for a specific endpoint. ([#126](https://github.com/eclipse-csi/otterdog/issues/126))
- Improved the check mechanism for blueprints by only checking a certain number each run and by taking the last check time into account.
- Improved the update mechanism when installing a new GitHub organization to only update the newly added organization. ([#349](https://github.com/eclipse-csi/otterdog/issues/349))
- Integrated existing logging with standard python logging facility.
- Utilized `rich` console formatting instead of low-level colorama styles.
- Improved processing when archiving repositories to process all other requested changes before archiving them. ([#134](https://github.com/eclipse-csi/otterdog/issues/134))
- Split up policies into policies and blueprint and added support for them in the UI
- Improved processing of organization settings `web_commit_signoff_required` and `actions_can_approve_pull_request_reviews` to force update the same settings on repo level as changes will be implicitly performed by GitHub.

### Fixed

- Fixed retrieval of setting `two_factor_requirement` which has been renamed to `two_factor_required` in the Web UI. ([#339](https://github.com/eclipse-csi/otterdog/issues/339))
- Fixed exclusion of settings that can only be accessed via the Web UI in the `local-apply` operation. ([#330](https://github.com/eclipse-csi/otterdog/issues/330))
- Fixed updating or deleting webhooks with wildcard patterns via the `local-apply` operation. ([#325](https://github.com/eclipse-csi/otterdog/issues/325))
- Fixed importing of `rulesets` due to missing handling of embedded model object `required_status_checks`.
- Changing setting `squash_merge_commit_message` also requires that setting `squash_merge_commit_title` is present in the payload sent to GitHub.


## [0.8.0] - 27/10/2024

### Added

- Added validation for setting `gh_pages_source_path` of a repository to check for allowed values.
- Added a playground and visualization of the default settings for a project to the dashboard. ([#293](https://github.com/eclipse-csi/otterdog/issues/293))
- Added support for overriding default settings in the `otterdog config` from a file `.otterdog-defaults.json`.
- Added support for setting `required_merge_queue` in repository rulesets. ([#282](https://github.com/eclipse-csi/otterdog/issues/282))
- Added support for setting `target` in repository rulesets.
- Added support for parameter `--repo-filter` for `plan` and `apply` operations. ([#275](https://github.com/eclipse-csi/otterdog/issues/275))
- Added support for tags for deployment policies in `environments`. ([#268](https://github.com/eclipse-csi/otterdog/issues/268))
- Added support for `custom properties`. ([#256](https://github.com/eclipse-csi/otterdog/issues/256))
- Added validation for setting `forked_repository` of a repository to match the expected format `<owner>/<repo>`.
- Added operation `review-permissions` to review requested permissions updates from GitHub apps for an organization. ([#260](https://github.com/eclipse-csi/otterdog/issues/260))
- Added operation `uninstall-app` to uninstall a GitHub app for an organization.
- Added operation `local-apply` to apply change based on two local configurations. ([#257](https://github.com/eclipse-csi/otterdog/issues/257))
- Added policy `macos_large_runners` to control whether MacOS large runners are permitted to use in an organization. ([#251](https://github.com/eclipse-csi/otterdog/issues/251))
- Added operation `install-app` to install a GitHub app for an organization. ([#250](https://github.com/eclipse-csi/otterdog/issues/250))
- Added option `--no-diff` and `--force` to the `push-config` operation to disable showing diffs and interactive approvals. ([#246](https://github.com/eclipse-csi/otterdog/issues/246))

### Changed

- Do not include settings whose values is `null` in the plan operation output when a resource is added.
- Include `model_only` settings in the plan operation output when a resource is added.
- Converted status check related settings of a Ruleset into an embedded model object similar to merge queue settings.
- Display changes in list properties using sequence comparison.
- Converted pull request related settings of a Ruleset into an embedded model object similar to merge queue settings.
- Use `jsonata` instead of `jq` for querying json objects.
- Use `ghproxy` by default as transparent cache / proxy when accessing the GitHub API from the webapp. ([#274](https://github.com/eclipse-csi/otterdog/issues/274))
- Changed parameter `--update-filter` for various operations from a python regular expression to a shell pattern format.
- Changed operation `import` to mask webhook urls in a similar way as in the previous configuration if present.
- Added a retry logic for calls to `https://api.github.com` to gracefully handle intermittent connection problems.
- Changed `ApplyChangesTask` to use a `local-apply` operation rather than an `apply` operation. ([#257](https://github.com/eclipse-csi/otterdog/issues/257))
- Changed operation `fetch-config` to include 2 additional parameters `suffix` and `ref` to fetch a config from a specific git reference.
- Changed operation `push-config` to always show a diff of the local changes compared to the current remote configuration prior to execution. ([#246](https://github.com/eclipse-csi/otterdog/issues/246))

### Fixed

- Fixed throttling of comments generated when checking if the configuration is in sync with the live settings.
- Fixed creation of a `Ruleset` if no merge queue is specified.
- Ensured that validation for a `Ruleset` fails if any parameter of `required_pull_request` is missing as they are required.
- Creating a repo with `gh_pages_build_type: "disabled"` is now working again after changes on GitHub side.
- Avoided unnecessary GitHub API calls when getting the `default_branch` or `id` of a repository.
- Detect errors during an automatic `apply` operation and add a corresponding comment to the pull request.
- Support showing dialog windows when using operation `web-login`.
- Fixed showing changes to dummy secret values when performing a `local-plan` operation. ([#245](https://github.com/eclipse-csi/otterdog/issues/245))
- Added proper error handling in case no base_template is defined in the otterdog configuration file. ([#247](https://github.com/eclipse-csi/otterdog/issues/247))


## [0.7.0] - 10/06/2024

### Added

- Added support for disabling default code security configurations. ([#234](https://github.com/eclipse-csi/otterdog/issues/234))
- Added support for configuring default code scanning setup of a repository. ([#198](https://github.com/eclipse-csi/otterdog/issues/198))
- Added operation `open-pr` to automatically create a PR for local changes. ([#230](https://github.com/eclipse-csi/otterdog/issues/230))
- Added author information from git when pushing config changes with `push-config`. ([#228](https://github.com/eclipse-csi/otterdog/issues/228))

### Changed

- Deprecated organization settings `dependabot_alerts_enabled_for_new_repositories`,
  `dependabot_security_updates_enabled_for_new_repositories` and `dependency_graph_enabled_for_new_repositories`.
- Deprecated organization setting `has_repository_projects`.

### Fixed

- Fixed updating the configuration of a project when its base template changed. ([#221](https://github.com/eclipse-csi/otterdog/issues/221))
- Fixed updating configuration when the `github_id` of a project changed. ([#235](https://github.com/eclipse-csi/otterdog/issues/235))


## [0.6.0] - 24/04/2024

### Added

- Added support for oauth authentication using GitHub. ([#202](https://github.com/eclipse-csi/otterdog/issues/202))
- Added support for auto-merging of PRs under certain conditions. ([#110](https://github.com/eclipse-csi/otterdog/issues/110))
- Added handling for settings that require access to the Web UI. ([#208](https://github.com/eclipse-csi/otterdog/issues/208))
- Added support for repository setting `private_vulnerability_reporting_enabled`. ([#205](https://github.com/eclipse-csi/otterdog/issues/205))
- Added a graphql based query interface to the dashboard. ([#204](https://github.com/eclipse-csi/otterdog/issues/204))

### Changed

- Reduced the number of automatic checks that are performed every time a PR gets updated. ([#217](https://github.com/eclipse-csi/otterdog/issues/217))
- Support auto-merge also for project leads and admins. ([#216](https://github.com/eclipse-csi/otterdog/issues/216))
- Do not enable auto-merge for PRs that also touch files other than the configuration. ([#220](https://github.com/eclipse-csi/otterdog/issues/220))
- Use scoped commands for interaction via pull requests. ([#211](https://github.com/eclipse-csi/otterdog/issues/211))

### Fixed

- Use pagination when retrieving all branches of a repository.


## [0.5.0] - 05/03/2024

Note: this version includes lots of additions and changes related to the GitHub App mode which are not
covered in the changelog.

### Added

- Added automatic handling of configuration changes by acting as a GitHub App.
- Support adding wildcards to `Webhook` urls to hide sensitive parts. ([#84](https://github.com/eclipse-csi/otterdog/issues/84))

### Changed

- Removed `jsonnetfile.json` and `jsonnetfile.lock.json` files in the config repo.

## [0.4.0] - 31/01/2024

### Added

- Support running otterdog as a GitHub app. ([#16](https://github.com/eclipse-csi/otterdog/issues/16))
- Added operation `install-deps` in order to install required runtime dependencies (firefox browser).

### Changed

- Include changes to secret values in `Webhooks` and `Secret` resources in plan operations. ([#168](https://github.com/eclipse-csi/otterdog/issues/168))
- Improve coercing of organization-level settings for repository settings. ([#161](https://github.com/eclipse-csi/otterdog/issues/161))
- Coerce repository workflow settings from organization workflow settings that are more restrictive. ([#135](https://github.com/eclipse-csi/otterdog/issues/135))

### Fixed

- Correctly coerce workflow setting `actions_can_approve_pull_request_reviews` and add a validation rule. ([#166](https://github.com/eclipse-csi/otterdog/issues/166))


## [0.3.0] - 05/12/2023

### Added

- Added support for creating new repositories as fork. ([#153](https://github.com/eclipse-csi/otterdog/issues/153))
- Added support for action variables on organizational and repository level. ([#150](https://github.com/eclipse-csi/otterdog/issues/150))
- Added operation `list-members` to display the amount of members for an organization.
- Added support for repository rulesets. ([#53](https://github.com/eclipse-csi/otterdog/issues/53))
- Added support for workflow settings of a repository. ([#113](https://github.com/eclipse-csi/otterdog/issues/113))
- Added possibility to define custom hooks in the default configuration when adding new resource. ([#106](https://github.com/eclipse-csi/otterdog/issues/106))
- Added validation for repos hosting the organization site, i.e. <org-id>.github.io. ([#83](https://github.com/eclipse-csi/otterdog/issues/83))
- Added validation for secrets and webhooks to issue a warning if a value is provided that does not use a credential provider.
- Added operation `delete-file` to delete files in a repo of an organization.
- Added support for workflow settings for an organization. ([#62](https://github.com/eclipse-csi/otterdog/issues/62))
- Added operation `list-apps` to display current app installations for an organization. ([#101](https://github.com/eclipse-csi/otterdog/issues/101))
- Added validation for secrets to not start with restricted prefix "GITHUB_". ([#100](https://github.com/eclipse-csi/otterdog/issues/100))
- Added operation `dispatch-workflow` to dispatch a workflow in a specified repository.
- Added flag `--update-filter` for plan, local-plan and apply operations to only update matching webhooks / secrets. ([#90](https://github.com/eclipse-csi/otterdog/issues/90))
- Added support for `github-pages` configuration for a repository. ([#59](https://github.com/eclipse-csi/otterdog/issues/59))
- Added support for `blocks_creations` and `restricts_pushes` settings for a branch protection rule. ([#87](https://github.com/eclipse-csi/otterdog/issues/87))
- Added support for custom validation rules that are retrieved together with the default configuration.
- Added support for `dependabot_security_updates_enabled` setting for a repository. ([#69](https://github.com/eclipse-csi/otterdog/issues/69))
- Added support for configuring discussions on organization and repository level. ([#67](https://github.com/eclipse-csi/otterdog/issues/67))
- Added support for shell autocompletion. ([#65](https://github.com/eclipse-csi/otterdog/issues/65))

### Removed

- Removed organization setting `default_workflow_permissions` which is now part of the workflow settings.
- Removed organization setting `members_can_create_pages` which is a read-only setting.
- Removed organization setting `organization_projects_enabled` which encodes the same information as `has_organization_projects`.

### Changed

- Updated library `aiohttp-client-cache` to v0.10.0 to support conditional requests natively. ([#139](https://github.com/eclipse-csi/otterdog/issues/139))
- Support renaming the current `default_branch` if the new branch does not exist yet. ([#76](https://github.com/eclipse-csi/otterdog/issues/76))
- Use async io for to speed up retrieval of current resources from GitHub. ([#114](https://github.com/eclipse-csi/otterdog/issues/114))
- Changed Operation `canonical-diff` to ignore ordering of keys.
- Support setting a non-existing branch as source branch for GitHub Pages deployment. ([#96](https://github.com/eclipse-csi/otterdog/issues/96))
- Renamed branch protection rule property `required_approving_reviews` to `requires_pull_request` which is more consistent with its semantics.
- Exclude temporary private fork repositories created for security advisories. ([#66](https://github.com/eclipse-csi/otterdog/issues/66))
- Adding a retry mechanism for generating a totp when signing in via the GitHub Web UI due to a recent change that a totp can not be reused anymore.

### Fixed

- Apply repository workflow settings when creating a new repository. ([#130](https://github.com/eclipse-csi/otterdog/issues/130))
- Added validation for the maximum number of supported `topics` defined for a repository. ([#129](https://github.com/eclipse-csi/otterdog/issues/129))
- Prevent `sync-template` operation to fail in some cases due to cached responses. ([#125](https://github.com/eclipse-csi/otterdog/issues/125))
- Made creating of repositories from a template more resilient to errors. ([#124](https://github.com/eclipse-csi/otterdog/issues/124))
- Do not take `push_restrictions` into account for diff calculation when `restricts_pushes` is disabled. ([#121](https://github.com/eclipse-csi/otterdog/issues/121))
- Made retrieval of organization setting `readers_can_create_discussions` optional as it's not available for empty organizations. ([#116](https://github.com/eclipse-csi/otterdog/issues/116))
- Fixed resetting apply operation when running it on multiple organizations at the same time.
- Fixed retrieving repository secrets for temporary private clone repositories.

## [0.2.0] - 06/07/2023

### Added

- Added new operation `web-login` to open a browser window logged in to an organization.
- Added support for organization level `secrets`. ([#52](https://github.com/eclipse-csi/otterdog/issues/52))
- Added support for repository level `secrets`. ([#52](https://github.com/eclipse-csi/otterdog/issues/52))
- Added support for repository level `environments`. ([#58](https://github.com/eclipse-csi/otterdog/issues/58))
- Added new operation `show-live` to show the current live resources of an organization.
- Added support for changing the webhook url by introducing an additional field `aliases`.
- Added support for repository webhooks. ([#56](https://github.com/eclipse-csi/otterdog/issues/56))
- Added support for `requires_deployment` and `required_deployment_environment` settings for branch protection rules. ([#29](https://github.com/eclipse-csi/otterdog/issues/29))
- Added support for `auto_init` setting for repositories: when enabled, repositories will get initialized with a README.md upon creation.
- Added support to post process some content initialized from a template repo using setting `post_process_template_content`.
- Added support to delete resources that are missing in definition (must be explicitly enabled with flag `--delete-resources`). ([#49](https://github.com/eclipse-csi/otterdog/issues/49))
- Added support for renaming of repositories by introducing an additional field `aliases`. ([#43](https://github.com/eclipse-csi/otterdog/issues/43))
- Added support for overriding the `config_repo` setting per organization. ([#48](https://github.com/eclipse-csi/otterdog/issues/48))
- Added new operation `canonical-diff` to show differences of the current configuration compared to a canonical version. ([#45](https://github.com/eclipse-csi/otterdog/issues/45))
- Added new operation `sync-template` to synchronize the contents of repositories created from a template. ([#41](https://github.com/eclipse-csi/otterdog/issues/41))
- Added support for `topics` setting for repositories. ([#44](https://github.com/eclipse-csi/otterdog/issues/44))

### Changed

- Changed `import` operation to sync secrets from existing configurations.
- Changed format to specify actors in branch protection rules, using a '@' prefix to denote users and teams, and not prefix for apps.
- Deprecated setting `team_discussions_allowed` which has been removed from the GitHub Web UI. ([#54](https://github.com/eclipse-csi/otterdog/issues/54))
- Changed indentation for import operation.
- Skipping organization webhooks with a dummy secret during processing.
- Simplified setting `base_template` and support a per-organization override. ([#39](https://github.com/eclipse-csi/otterdog/issues/39))
- Operation `import` will create a backup of the existing definition for an organization if it already exists.
- Non-existing users and teams will now trigger a warning message rather a failure during the execution of an `apply` operation. ([#51](https://github.com/eclipse-csi/otterdog/issues/51))
- Prevent printing of credential data when trace mode is enabled. ([#47](https://github.com/eclipse-csi/otterdog/issues/47))
- Switching to module `click` for command line parsing.
- Updated module `playwright` to version 1.33.0.
- Updated module `requests` to version 2.30.0.

### Fixed

- Fixed selector for logging out a user when accessing the GitHub Web UI after some changes to the Web UI.


## [0.1.0] - 15/05/2023

### Added

- Added support for `default_workflow_permissions` setting for organizations. ([#36](https://github.com/eclipse-csi/otterdog/issues/36))
- Added support for `security_managers` setting for organizations. ([#35](https://github.com/eclipse-csi/otterdog/issues/35))
- Added support for `is_template` and `template_repository` setting for repository settings. ([#34](https://github.com/eclipse-csi/otterdog/issues/34))
- Added flag `--update-webhooks` for apply / plan / local-plan operations to force updates of webhooks with secrets. ([#21](https://github.com/eclipse-csi/otterdog/issues/21))
- Added support for `secret_scanning_push_protection` setting for repository settings. ([#33](https://github.com/eclipse-csi/otterdog/issues/33))
- Added support for extending list-based properties, e.g. `required_status_checks` for branch protection rules.
- Added operation `local-plan` to output changes that will be applied by based on another local config.
- Added flag `--pull-request` for fetch-config operation to fetch the config from a specific pull request.
- Added support for `required_status_checks` setting for branch protection rules. ([#5](https://github.com/eclipse-csi/otterdog/issues/5))
- Added flag `--message` for push-config operation to specify the commit message.
- Added support for pre-defined repositories in the default configuration. ([#23](https://github.com/eclipse-csi/otterdog/issues/23))
- Added option `--no-web-ui` for import operation as well. ([#20](https://github.com/eclipse-csi/otterdog/issues/20))
- Added request caching for REST api calls. ([#18](https://github.com/eclipse-csi/otterdog/issues/18))
- Added support for `bypass_force_push_allowances` setting for branch protection rules. ([#5](https://github.com/eclipse-csi/otterdog/issues/5))
- Added support for `bypass_pull_request_allowances` setting for branch protection rules. ([#5](https://github.com/eclipse-csi/otterdog/issues/5))
- Added support for `review_dismissal_allowances` setting for branch protection rules. ([#5](https://github.com/eclipse-csi/otterdog/issues/5))
- Added support for `push_restrictions` setting for branch protection rules. ([#5](https://github.com/eclipse-csi/otterdog/issues/5))
- Added option `--no-web-ui` to skip processing settings accessed via the GitHub Web UI. ([#12](https://github.com/eclipse-csi/otterdog/issues/12))

### Changed

- Changed settings for branch protection rules from camel case to snake case notation. ([#37](https://github.com/eclipse-csi/otterdog/issues/37))
- Removed prefix `organization_` from settings `organization_projects_enabled` and `members_can_change_project_visibility` for organizations. ([#38](https://github.com/eclipse-csi/otterdog/issues/38))
- Switch to go-jsonnet and use released version `v0.20.0` in the container image. ([#25](https://github.com/eclipse-csi/otterdog/issues/25))
- Use released version `v0.5.1` of `jsonnet-bundler` in the container image. ([#24](https://github.com/eclipse-csi/otterdog/issues/24))
- Update some repo settings after creation as they are not taken correctly into account during creation by GitHub.
- Added special handling for `web_commit_signoff_required`: if changed organization wide, it will implicitly change the same setting on repo level.
- Removed `restricts_pushes` setting from branch protection rules as it is implicitly set based on setting `push_restrictions`.
