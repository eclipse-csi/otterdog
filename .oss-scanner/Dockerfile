# syntax=docker/dockerfile:1
# Build environment for Anthropic's OSS Scanner (https://github.com/anthropics/oss-scanner).
# The scanner builds this file with the repository as the build context, with network access, and then audits the
# image offline: every dependency the code and the tests need is installed here.

# Node.js as in CI (Debian's is too old for `npm test`), from an image on the same Debian release as the one below
FROM node:26-slim@sha256:d1bc497dd8ceb2b022365a924f667bca16d1cfe64079911ede70f426a8346818 AS node

FROM python:3.15-slim@sha256:65a65fc7b30b06cb6df4930fd4650697cb23f4c2698ab81fc87e4b031bc36928

# Install from wheels only, as docker/Dockerfile does. jsonbender only publishes a source distribution, and PyYAML
# has no wheel for Python 3.15 (see docker/Dockerfile).
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    POETRY_VERSION=2.5.1 \
    POETRY_INSTALLER_ONLY_BINARY=:all: \
    POETRY_INSTALLER_NO_BINARY=jsonbender,pyyaml \
    POETRY_DYNAMIC_VERSIONING_BYPASS=0.0.0.dev0

COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm

RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl git libatomic1 libstdc++6 \
    && rm -rf /var/lib/apt/lists/* \
    && ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
    && pip install --only-binary :all: "poetry-dynamic-versioning[plugin]==1.10.0" "poetry==${POETRY_VERSION}" \
    && useradd --create-home --uid 1000 scanner \
    # the scanner audits as root, and git refuses a repository owned by another user
    && git config --system --add safe.directory /src

# scanner contract: the whole checkout lives inside the image, at /src (Dockerfile.dockerignore leaves out local
# secrets, local configuration and host build output)
# NOSONAR docker:S6470 - the scanner needs the whole checkout; Dockerfile.dockerignore excludes secrets
COPY --chown=scanner:scanner . /src

# the build and the tests run as an unprivileged user (the scanner audits the image as root)
USER scanner

# Dockerfile.dockerignore is only used by BuildKit: the repository's .dockerignore would leave out the JavaScript tests
WORKDIR /src/otterdog/webapp/static
RUN find src/js -name '*.test.js' | grep -q . \
    || { echo "ERROR: the JavaScript tests are missing, build with BuildKit" >&2; exit 1; }

# webapp static assets, so that create_app() finds manifest.json
RUN npm ci --ignore-scripts && npm run build

WORKDIR /src
ENV PATH="/src/.venv/bin:$PATH"

# runtime, webapp and test dependencies as in CI
RUN poetry config virtualenvs.in-project true \
    && poetry install --no-interaction --no-ansi --without=dev,typing,docs

# Firefox (and its system libraries) for the end-to-end tests of the playground, as in CI; without a working browser
# driver (libatomic1) these tests error out instead of being skipped
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright
USER root
RUN python -m playwright install --with-deps firefox \
    && rm -rf /var/lib/apt/lists/* \
    && chmod -R a+rX /opt/ms-playwright
USER scanner

# Failing tests (exit code 1) do not fail the build, a broken test environment does: an interruption, an internal or
# usage error, or no tests collected.
RUN (cd otterdog/webapp/static && npm test) || echo "WARNING: npm test reported failures"; \
    pytest -q -ra tests; status=$?; \
    if [ "$status" -eq 1 ]; then echo "WARNING: pytest reported failures"; elif [ "$status" -ne 0 ]; then exit "$status"; fi
