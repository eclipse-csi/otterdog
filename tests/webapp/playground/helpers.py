#  *******************************************************************************
#  Copyright (c) 2026 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

"""Drives a page of the playground: its editors, documents, output and status."""

import asyncio
import base64
import tempfile
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from otterdog.config import OtterdogConfig
from otterdog.webapp.home import routes

# Counts the evaluations sent to the worker and the messages it has not answered yet, captures the copied texts, and
# finds the CodeMirror view of an element.
_INIT_SCRIPT = """
window.__evaluations = 0;
// the messages not answered yet, of all the workers, and when a message was last sent or answered
window.__pending = 0;
window.__activity = performance.now();
const settled = (count) => {
  window.__pending -= count;
  window.__activity = performance.now();
};
const postMessage = Worker.prototype.postMessage;
Worker.prototype.postMessage = function (message, ...rest) {
  if (this.__pending === undefined) {
    this.__pending = 0;
    this.addEventListener('message', () => { this.__pending--; settled(1); });
    // a worker that failed is terminated without answering
    this.addEventListener('error', () => { settled(this.__pending); this.__pending = 0; });
  }
  this.__pending++;
  window.__pending++;
  window.__activity = performance.now();
  // the comparisons with the default configuration are not counted
  const main = message?.files?.['playground.jsonnet'];
  if (typeof main === 'string' && !main.includes('defaultsSame(')) {
    window.__evaluations++;
  }
  return postMessage.call(this, message, ...rest);
};
window.__copied = null;
Object.defineProperty(navigator, 'clipboard', {value: {writeText: async (text) => { window.__copied = text; }}});
window.__view = (selector) => document.querySelector(selector + ' .cm-content').cmTile.root.view;
// the texts of the marks of a class, the adjacent elements of a mark being merged
window.__marked = (selector, className) => {
  const view = __view(selector);
  const ranges = [];
  for (const element of document.querySelectorAll(selector + ' .' + className)) {
    const from = view.posAtDOM(element, 0);
    const to = from + element.textContent.length;
    const last = ranges[ranges.length - 1];
    if (last !== undefined && last.to === from) last.to = to; else ranges.push({from, to});
  }
  return ranges.map(({from, to}) => view.state.sliceDoc(from, to));
};
"""

EDITOR = "#playground-input-0"
OUTPUT = "#playground-output"

# changes are evaluated once typing paused for this delay, in milliseconds
EVALUATION_DELAY = 300


def encode(code: str) -> str:
    return base64.urlsafe_b64encode(code.encode()).decode().rstrip("=")


def decode(encoded: str) -> str:
    return base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode()


class Playground:
    def __init__(self, page, base_url: str) -> None:
        self.page = page
        self.base_url = base_url
        page.add_init_script(_INIT_SCRIPT)

    def open(self, name: str, fragment: str = "", timeout: int = 30000) -> None:
        self.page.goto(f"{self.base_url}/{name}{fragment}")
        self.wait_status("ok", timeout)

    def view(self, selector: str = EDITOR) -> str:
        return f"__view({selector!r})"

    # ---- editors

    def code(self, selector: str = EDITOR) -> str:
        return self.page.evaluate(f"{self.view(selector)}.state.doc.toString()")

    def output(self) -> str:
        return self.code(OUTPUT)

    def type_code(self, code: str, selector: str = EDITOR) -> None:
        """Replaces the content of an editor like a user, evaluated once typing paused."""
        self.page.evaluate(
            f"(code) => {self.view(selector)}.dispatch("
            f"{{changes: {{from: 0, to: {self.view(selector)}.state.doc.length, insert: code}}, userEvent: 'input'}})",
            code,
        )

    def replace(self, old: str, new: str, selector: str = EDITOR) -> None:
        """Replaces the first occurrence of a text in an editor like a user."""
        start = self.code(selector).index(old)
        self.page.evaluate(
            f"{self.view(selector)}.dispatch({{changes: {{from: {start}, to: {start + len(old)}, insert: {new!r}}},"
            f" userEvent: 'input'}})"
        )

    def set_cursor(self, offset: int, selector: str = EDITOR) -> None:
        self.page.evaluate(
            f"{self.view(selector)}.dispatch({{selection: {{anchor: {offset}}}}}); {self.view(selector)}.focus()"
        )

    def selection(self, selector: str = EDITOR) -> list[int]:
        """The offsets [from, to] of the selection of an editor."""
        view = self.view(selector)
        return self.page.evaluate(f"[{view}.state.selection.main.from, {view}.state.selection.main.to]")

    def rendered(self, selector: str = EDITOR) -> str:
        """The text of the lines of an editor rendered by CodeMirror, the ones that the find of the browser searches."""
        return self.page.locator(f"{selector} .cm-content").inner_text()

    def cursor_line(self, selector: str = EDITOR) -> int:
        """The line of the cursor, starting at 1."""
        view = self.view(selector)
        return self.page.evaluate(f"{view}.state.doc.lineAt({view}.state.selection.main.head).number")

    def line_at(self, element_selector: str, selector: str = EDITOR) -> int:
        """The line of an element of an editor, starting at 1."""
        view = self.view(selector)
        return self.page.evaluate(
            f"{view}.state.doc.lineAt({view}.posAtDOM(document.querySelector({element_selector!r}), 0)).number"
        )

    def marked(self, class_name: str, selector: str = EDITOR) -> list[str]:
        return self.page.evaluate(f"__marked({selector!r}, {class_name!r})")

    # ---- evaluation

    def wait_status(self, state: str, timeout: int = 20000) -> None:
        self.page.wait_for_function(
            f"document.getElementById('playground-status').dataset.state === '{state}'", timeout=timeout
        )

    def wait_evaluated(self, timeout: int = 20000) -> None:
        self.page.wait_for_timeout(EVALUATION_DELAY + 150)
        self.page.wait_for_function(
            "['ok', 'error'].includes(document.getElementById('playground-status').dataset.state)", timeout=timeout
        )
        self.page.wait_for_timeout(150)

    @property
    def evaluations(self) -> int:
        return self.page.evaluate("window.__evaluations")

    def wait_idle(self, quiet: int = 500, timeout: int = 30000) -> None:
        """Waits until the worker has answered every message and none was sent or answered for a while.

        Args:
            quiet: The time without a message sent or answered, in milliseconds. An evaluation following another one,
                e.g. of the values or the changes, is sent once the worker answered the previous one.
            timeout: The maximum time to wait, in milliseconds.

        Raises:
            playwright.sync_api.TimeoutError: The worker did not become idle in time.
        """
        self.page.wait_for_function(
            f"window.__pending === 0 && performance.now() - window.__activity >= {quiet}", timeout=timeout
        )

    @property
    def status(self) -> str:
        return self.page.locator("#playground-status").inner_text()

    def note(self, key: str) -> str | None:
        return self.page.evaluate(
            f"document.querySelector('.playground-status-note[data-key={key}]')?.textContent ?? null"
        )

    def click_note(self, key: str) -> None:
        """
        Clicks the link of a note of the status. The status is aligned to the right: a note added meanwhile, e.g. the
        values already set by the default configuration once compared, moves the other ones, so that a click at the
        position of the link could miss it, the click is dispatched to the link instead.
        """
        self.page.locator(f".playground-status-note[data-key={key}] a").first.dispatch_event("click")

    @property
    def copied(self) -> str | None:
        return self.page.evaluate("window.__copied")

    # ---- documents and files

    def tabs(self) -> list[dict[str, Any]]:
        return self.page.evaluate(
            """() => [...document.querySelectorAll('#playground-documents .playground-document')].map((item) => ({
              label: item.querySelector('.playground-document-label').textContent,
              active: item.querySelector('.nav-link').classList.contains('active'),
              preview: item.classList.contains('playground-document-preview'),
              modified: item.querySelector('.playground-document-modified') !== null,
              closable: item.querySelector('.playground-document-close') !== null,
            }))"""
        )

    def tab(self, label: str):
        return self.page.locator(
            "#playground-documents .playground-document",
            has=self.page.locator(".playground-document-label", has_text=label),
        )

    def shown_file(self) -> str:
        return self.page.evaluate("document.querySelector('.tab-pane[data-file].active').dataset.file")

    def open_file(self, name: str) -> None:
        self.page.locator("#playground-files-toggle").click()
        self.page.locator(f'.playground-file-item[data-file$="/{name}"]').click()
        self.page.wait_for_timeout(150)

    @staticmethod
    def file_editor(name: str) -> str:
        return f'.tab-pane[data-file$="{name}"]'

    def examples(self, page: int | None = None):
        if page is None:
            return self.page.locator(".playground-example")
        return self.page.locator(f'.playground-example[data-page="{page}"]')


def validated_by_otterdog(page) -> list[str]:
    """
    Validates the configurations posted by the playground with otterdog and the example template, like the server of
    the global playground does with it, returns the urls posted to.
    """

    config = OtterdogConfig.from_dict({"defaults": {}, "organizations": []}, False, ".")
    urls = []

    async def validation(data):
        with tempfile.TemporaryDirectory() as work_dir:
            jsonnet_config = await routes._example_jsonnet_config(work_dir)
            return await routes._validate_playground_configuration(config, jsonnet_config, data, "a test")

    def validate(route):
        urls.append(route.request.url)
        # the page is driven by the event loop of playwright
        with ThreadPoolExecutor(1) as executor:
            route.fulfill(json=executor.submit(asyncio.run, validation(route.request.post_data_json)).result())

    page.route("**/playground/validate**", validate)
    return urls
