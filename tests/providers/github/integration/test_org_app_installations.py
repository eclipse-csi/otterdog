#  *******************************************************************************
#  Copyright (c) 2026 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

from .conftest import GitHubProviderTestKit

# Constants
ORG_ID = "test-org"
INSTALLATIONS_URL = f"/orgs/{ORG_ID}/installations"


def _installation(app_id: int, app_slug: str) -> dict[str, object]:
    return {"id": app_id * 10, "app_id": app_id, "app_slug": app_slug}


async def test_read_app_installations_from_all_pages(github: GitHubProviderTestKit):
    # Given: the installations span two pages
    # API: https://docs.github.com/en/rest/orgs/orgs#list-app-installations-for-an-organization
    github.http.expect(
        "GET",
        INSTALLATIONS_URL,
        request_params={"per_page": "100"},
        response_json={"total_count": 2, "installations": [_installation(1, "first-app")]},
        response_links={"next": {"url": f"https://api.github.com{INSTALLATIONS_URL}?page=2&per_page=100"}},
    )
    github.http.expect(
        "GET",
        INSTALLATIONS_URL,
        request_params={"page": "2", "per_page": "100"},
        response_json={"total_count": 2, "installations": [_installation(2, "second-app")]},
    )

    # When
    installations = await github.provider.rest_api.org.get_app_installations(ORG_ID)

    # Then
    assert [installation["app_slug"] for installation in installations] == ["first-app", "second-app"]


async def test_read_app_installations_skips_null_entries(github: GitHubProviderTestKit):
    # Given: GitHub returns null entries in the list, included in its total_count
    github.http.expect(
        "GET",
        INSTALLATIONS_URL,
        request_params={"per_page": "100"},
        response_json={"total_count": 3, "installations": [_installation(1, "visible-app"), None, None]},
    )

    # When
    installations = await github.provider.rest_api.org.get_app_installations(ORG_ID)

    # Then
    assert [installation["app_slug"] for installation in installations] == ["visible-app"]
