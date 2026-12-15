#  *******************************************************************************
#  Copyright (c) 2026 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

from datetime import UTC, datetime

import pytest


@pytest.fixture
def fixed_now(monkeypatch):
    from otterdog.webapp import statistics

    monkeypatch.setattr(statistics, "current_utc_time", lambda: datetime(2026, 3, 11, 12, 0, tzinfo=UTC))


def _pull_request(
    created_at, closed_at=None, merged_at=None, merged_by=None, author=None, closed_by=None, number=1, title="a change"
):
    pull_request = {
        "number": number,
        "title": title,
        "url": f"https://github.com/eclipse-test/.eclipsefdn/pull/{number}",
        "isDraft": False,
        "createdAt": created_at,
        "updatedAt": merged_at or closed_at or created_at,
        "closedAt": closed_at,
        "mergedAt": merged_at,
        "mergedBy": None if merged_by is None else {"login": merged_by[0], "__typename": merged_by[1]},
        "author": None if author is None else {"login": author, "__typename": "User"},
    }

    if closed_by is not None:
        pull_request["timelineItems"] = {"nodes": [{"actor": {"login": closed_by, "__typename": "User"}}]}

    return pull_request


def _digest(pull_requests, org_id="eclipse-test", bot_login="otterdog"):
    from otterdog.webapp.statistics import build_organization_digest

    return build_organization_digest(org_id, pull_requests, bot_login)


@pytest.mark.parametrize(
    ("interval", "expected"),
    [
        ("day", datetime(2026, 3, 11, tzinfo=UTC)),
        # 2026-03-11 is a wednesday, the week starts on monday
        ("week", datetime(2026, 3, 9, tzinfo=UTC)),
        ("month", datetime(2026, 3, 1, tzinfo=UTC)),
    ],
)
def test_truncate_to_interval(interval, expected):
    from otterdog.webapp.statistics import _truncate_to_interval

    assert _truncate_to_interval(datetime(2026, 3, 11, 17, 42, 13, tzinfo=UTC), interval) == expected


@pytest.mark.parametrize(
    ("interval", "moment", "expected"),
    [
        ("day", datetime(2026, 3, 11, tzinfo=UTC), datetime(2026, 3, 12, tzinfo=UTC)),
        ("week", datetime(2026, 3, 9, tzinfo=UTC), datetime(2026, 3, 16, tzinfo=UTC)),
        ("month", datetime(2026, 3, 1, tzinfo=UTC), datetime(2026, 4, 1, tzinfo=UTC)),
        # rolling over to the next year
        ("month", datetime(2026, 12, 1, tzinfo=UTC), datetime(2027, 1, 1, tzinfo=UTC)),
    ],
)
def test_next_period(interval, moment, expected):
    from otterdog.webapp.statistics import _next_period

    assert _next_period(moment, interval) == expected


def test_unsupported_interval():
    from otterdog.webapp.statistics import _next_period, _truncate_to_interval

    moment = datetime(2026, 3, 11, tzinfo=UTC)

    with pytest.raises(RuntimeError):
        _truncate_to_interval(moment, "year")

    with pytest.raises(RuntimeError):
        _next_period(moment, "year")


@pytest.mark.parametrize(
    ("values", "percentile", "expected"),
    [
        ([], 0.5, None),
        ([5.0], 0.9, 5.0),
        ([1.0, 2.0, 3.0, 4.0], 0.5, 2.0),
        ([1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0], 0.9, 9.0),
    ],
)
def test_percentile(values, percentile, expected):
    from otterdog.webapp.statistics import _percentile

    assert _percentile(values, percentile) == expected


def test_aggregate_pull_request_activity(fixed_now):
    from otterdog.webapp.statistics import aggregate_digests

    pull_requests = [
        # opened and merged within the window, by the app and by a user
        _pull_request("2026-03-09T08:00:00Z", "2026-03-10T08:00:00Z", "2026-03-10T08:00:00Z", ("otterdog", "Bot")),
        _pull_request("2026-03-09T09:00:00Z", "2026-03-10T09:00:00Z", "2026-03-10T09:00:00Z", ("some-user", "User")),
        # closed without being merged
        _pull_request("2026-03-10T10:00:00Z", "2026-03-11T10:00:00Z"),
        # still open
        _pull_request("2026-03-11T11:00:00Z"),
        # opened before the window, merged within it
        _pull_request("2026-03-01T08:00:00Z", "2026-03-11T08:00:00Z", "2026-03-11T08:00:00Z", ("otterdog", "Bot")),
    ]

    statistics = aggregate_digests([_digest(pull_requests)], "day", datetime(2026, 3, 9, tzinfo=UTC))

    assert [x.period for x in statistics.activities] == ["2026-03-09", "2026-03-10", "2026-03-11"]
    assert [x.opened for x in statistics.activities] == [2, 1, 1]
    assert [x.merged for x in statistics.activities] == [0, 2, 1]
    assert [x.auto_merged for x in statistics.activities] == [0, 1, 1]
    assert [x.closed for x in statistics.activities] == [0, 0, 1]

    # only the pull request opened before the window was open when it started
    assert statistics.open_at_start == 1


def test_aggregate_backlog_ends_at_the_current_number_of_open_pull_requests(fixed_now):
    from otterdog.webapp.statistics import aggregate_digests

    pull_requests = [
        _pull_request("2026-03-09T08:00:00Z", "2026-03-10T08:00:00Z", "2026-03-10T08:00:00Z", ("otterdog", "Bot")),
        _pull_request("2026-03-10T10:00:00Z"),
        _pull_request("2026-03-11T11:00:00Z"),
    ]

    statistics = aggregate_digests([_digest(pull_requests)], "day", datetime(2026, 3, 9, tzinfo=UTC))

    # walking forward through the activity, as the chart does, must end at open_now
    backlog = statistics.open_at_start
    for activity in statistics.activities:
        backlog += activity.opened - activity.merged - activity.closed

    assert backlog == 2


def test_aggregate_without_time_range_starts_at_the_oldest_pull_request(fixed_now):
    from otterdog.webapp.statistics import aggregate_digests

    pull_requests = [
        _pull_request("2026-01-15T08:00:00Z", "2026-02-02T08:00:00Z", "2026-02-02T08:00:00Z", ("a-user", "User"))
    ]

    statistics = aggregate_digests([_digest(pull_requests)], "month")

    assert [x.period for x in statistics.activities] == ["2026-01-01", "2026-02-01", "2026-03-01"]
    assert [x.opened for x in statistics.activities] == [1, 0, 0]
    assert [x.merged for x in statistics.activities] == [0, 1, 0]
    assert [x.auto_merged for x in statistics.activities] == [0, 0, 0]


@pytest.mark.parametrize("login", ["otterdog", "otterdog[bot]", "Otterdog"])
def test_a_pull_request_merged_by_the_app_counts_as_auto_merged(fixed_now, login):
    """The graphql api reports a bot as 'otterdog', the rest api as 'otterdog[bot]'."""

    from otterdog.webapp.statistics import aggregate_digests

    pull_requests = [
        _pull_request("2026-03-09T08:00:00Z", "2026-03-10T08:00:00Z", "2026-03-10T08:00:00Z", (login, "Bot"))
    ]

    statistics = aggregate_digests([_digest(pull_requests)], "day", datetime(2026, 3, 9, tzinfo=UTC))

    assert [x.merged for x in statistics.activities] == [0, 1, 0]
    assert [x.auto_merged for x in statistics.activities] == [0, 1, 0]


def test_a_pull_request_merged_by_a_user_does_not_count_as_auto_merged(fixed_now):
    from otterdog.webapp.statistics import aggregate_digests

    pull_requests = [
        _pull_request("2026-03-09T08:00:00Z", "2026-03-10T08:00:00Z", "2026-03-10T08:00:00Z", ("some-user", "User"))
    ]

    statistics = aggregate_digests([_digest(pull_requests)], "day", datetime(2026, 3, 9, tzinfo=UTC))

    assert [x.merged for x in statistics.activities] == [0, 1, 0]
    assert [x.auto_merged for x in statistics.activities] == [0, 0, 0]


def test_top_openers_and_closers(fixed_now):
    from otterdog.webapp.statistics import aggregate_digests

    pull_requests = [
        _pull_request(
            "2026-03-09T08:00:00Z", "2026-03-10T08:00:00Z", "2026-03-10T08:00:00Z", ("otterdog", "Bot"), "alice"
        ),
        _pull_request(
            "2026-03-09T09:00:00Z", "2026-03-10T09:00:00Z", "2026-03-10T09:00:00Z", ("otterdog", "Bot"), "alice"
        ),
        _pull_request("2026-03-09T10:00:00Z", "2026-03-10T10:00:00Z", "2026-03-10T10:00:00Z", ("carol", "User"), "bob"),
        # closed without being merged, the actor of the closing event is the one closing it
        _pull_request("2026-03-10T08:00:00Z", "2026-03-11T08:00:00Z", author="bob", closed_by="carol"),
    ]

    statistics = aggregate_digests([_digest(pull_requests)], "day", datetime(2026, 3, 9, tzinfo=UTC))

    assert sorted((x.login, x.count) for x in statistics.top_openers) == [("alice", 2), ("bob", 2)]
    # both closed two pull requests, the order between ties is not meaningful
    assert sorted((x.login, x.count) for x in statistics.top_closers) == [("carol", 2), ("otterdog", 2)]
    assert [(x.login, x.bot) for x in statistics.top_closers if x.login == "otterdog"] == [("otterdog", True)]


def test_top_contributors_are_limited_to_five(fixed_now):
    from otterdog.webapp.statistics import aggregate_digests

    pull_requests = [_pull_request("2026-03-09T08:00:00Z", author=f"user-{index}") for index in range(8)]

    statistics = aggregate_digests([_digest(pull_requests)], "day", datetime(2026, 3, 9, tzinfo=UTC))

    assert len(statistics.top_openers) == 5


def test_pull_requests_without_an_author_are_ignored_in_the_top_contributors(fixed_now):
    from otterdog.webapp.statistics import aggregate_digests

    # github reports no actor at all once an account has been deleted
    statistics = aggregate_digests(
        [_digest([_pull_request("2026-03-09T08:00:00Z")])],
        "day",
        datetime(2026, 3, 9, tzinfo=UTC),
    )

    assert statistics.top_openers == []
    assert [x.opened for x in statistics.activities] == [1, 0, 0]


def test_cycle_time_is_reported_per_period_and_overall(fixed_now):
    from otterdog.webapp.statistics import aggregate_digests

    pull_requests = [
        # merged after 2 hours, 4 hours and 10 hours on the same day
        _pull_request("2026-03-10T00:00:00Z", "2026-03-10T02:00:00Z", "2026-03-10T02:00:00Z", ("a-user", "User")),
        _pull_request("2026-03-10T00:00:00Z", "2026-03-10T04:00:00Z", "2026-03-10T04:00:00Z", ("a-user", "User")),
        _pull_request("2026-03-10T00:00:00Z", "2026-03-10T10:00:00Z", "2026-03-10T10:00:00Z", ("a-user", "User")),
    ]

    statistics = aggregate_digests([_digest(pull_requests)], "day", datetime(2026, 3, 9, tzinfo=UTC))

    assert [x.cycle_time_median_hours for x in statistics.activities] == [None, 4.0, None]
    assert [x.cycle_time_p90_hours for x in statistics.activities] == [None, 10.0, None]
    assert statistics.cycle_time_median_hours == 4.0
    assert statistics.cycle_time_p90_hours == 10.0


def test_auto_merge_rate_is_reported_per_organization(fixed_now):
    from otterdog.webapp.statistics import aggregate_digests

    first = _digest(
        [
            _pull_request("2026-03-09T08:00:00Z", "2026-03-10T08:00:00Z", "2026-03-10T08:00:00Z", ("otterdog", "Bot")),
            _pull_request("2026-03-09T09:00:00Z", "2026-03-10T09:00:00Z", "2026-03-10T09:00:00Z", ("a-user", "User")),
        ],
        org_id="org-with-two",
    )
    second = _digest(
        [_pull_request("2026-03-09T08:00:00Z", "2026-03-10T08:00:00Z", "2026-03-10T08:00:00Z", ("a-user", "User"))],
        org_id="org-with-one",
    )
    # an organization without any merge is not listed at all
    third = _digest([_pull_request("2026-03-09T08:00:00Z")], org_id="org-without-merge")

    statistics = aggregate_digests([second, first, third], "day", datetime(2026, 3, 9, tzinfo=UTC))

    assert [(x.org_id, x.merged, x.auto_merged) for x in statistics.organizations] == [
        ("org-with-two", 2, 1),
        ("org-with-one", 1, 0),
    ]


def test_switching_the_interval_reuses_the_same_digest(fixed_now):
    from otterdog.webapp.statistics import aggregate_digests

    pull_requests = [
        _pull_request("2026-03-02T08:00:00Z", "2026-03-03T08:00:00Z", "2026-03-03T08:00:00Z", ("otterdog", "Bot")),
        _pull_request("2026-03-09T08:00:00Z", "2026-03-10T08:00:00Z", "2026-03-10T08:00:00Z", ("otterdog", "Bot")),
    ]
    digests = [_digest(pull_requests)]

    daily = aggregate_digests(digests, "day", datetime(2026, 3, 1, tzinfo=UTC))
    monthly = aggregate_digests(digests, "month", datetime(2026, 3, 1, tzinfo=UTC))

    assert sum(x.merged for x in daily.activities) == sum(x.merged for x in monthly.activities) == 2
    assert len(monthly.activities) == 1


def test_failed_organizations_are_reported(fixed_now):
    from otterdog.webapp.statistics import aggregate_digests

    statistics = aggregate_digests([], "month", None, ["org-a", "org-b"], rate_limited=True)

    assert statistics.failed_organizations == ["org-a", "org-b"]
    assert statistics.rate_limited is True


@pytest.mark.parametrize("parameters", ["interval=year", "range=100y"])
async def test_statistics_endpoints_reject_unsupported_parameters(app, parameters):
    """
    Exercised through a request context rather than a test client.

    Booting the app would run its startup hooks, which expect a running mongodb.
    """

    from otterdog.webapp.api.routes import pullrequest_statistics_progress

    async with app.test_request_context(f"/api/pullrequests/statistics/progress?{parameters}"):
        body, status = await pullrequest_statistics_progress()

        assert status == 400
        assert "unsupported" in body["error"]


def _ranges_offered_by_the_template() -> list[str]:
    import pathlib
    import re

    template = pathlib.Path("otterdog/webapp/templates/home/pullrequests.html").read_text()
    select = re.search(r'id="stats-range">(.*?)</select>', template, re.DOTALL)
    assert select is not None

    return re.findall(r'value="([^"]+)"', select.group(1))


@pytest.mark.parametrize("time_range", _ranges_offered_by_the_template())
def test_statistics_endpoint_accepts_every_offered_range(time_range):
    """Every range of the select must be known to the api, an unknown one answers with a 400."""

    from otterdog.webapp.api.routes import _STATISTICS_RANGES, _validate_statistics_parameters

    assert time_range in _STATISTICS_RANGES
    assert _validate_statistics_parameters("month", time_range) is None


def test_aggregating_many_organizations_stays_fast(fixed_now):
    """Guards the aggregation against turning quadratic as the number of organizations grows."""

    import time

    from otterdog.webapp.statistics import aggregate_digests

    digests = [
        _digest(
            [
                _pull_request(
                    f"2026-0{1 + index % 2}-1{index % 9}T08:00:00Z",
                    f"2026-0{2 + index % 2}-1{index % 9}T08:00:00Z",
                    f"2026-0{2 + index % 2}-1{index % 9}T08:00:00Z",
                    ("otterdog", "Bot"),
                    f"user-{index % 20}",
                )
                for index in range(20)
            ],
            org_id=f"org-{org}",
        )
        for org in range(400)
    ]

    started_at = time.perf_counter()
    statistics = aggregate_digests(digests, "month", None)
    duration = time.perf_counter() - started_at

    assert sum(x.merged for x in statistics.activities) == 400 * 20
    assert duration < 2


def test_open_pull_requests_are_bucketed_by_age(fixed_now):
    from otterdog.webapp.statistics import aggregate_digests

    # ages measured against the frozen now of 2026-03-11 12:00
    pull_requests = [
        _pull_request("2026-03-11T06:00:00Z", number=1),  # 6 hours
        _pull_request("2026-03-10T06:00:00Z", number=2),  # 1.25 days
        _pull_request("2026-03-06T12:00:00Z", number=3),  # 5 days
        _pull_request("2026-03-01T12:00:00Z", number=4),  # 10 days
        _pull_request("2025-12-01T12:00:00Z", number=5),  # 100 days
    ]

    statistics = aggregate_digests([_digest(pull_requests)], "month", None)

    assert [(x.label, x.count) for x in statistics.open_aging] == [
        ("< 1 day", 1),
        ("1-3 days", 1),
        ("3-7 days", 1),
        ("7-30 days", 1),
        ("> 30 days", 1),
    ]


def test_the_oldest_open_pull_requests_come_first(fixed_now):
    from otterdog.webapp.statistics import aggregate_digests

    pull_requests = [
        _pull_request("2026-03-10T12:00:00Z", number=1),
        _pull_request("2025-12-01T12:00:00Z", number=2),
        _pull_request("2026-03-01T12:00:00Z", number=3),
    ]

    statistics = aggregate_digests([_digest(pull_requests)], "month", None)

    assert [x.number for x in statistics.oldest_open] == [2, 3, 1]
    assert statistics.oldest_open[0].age_days == 100.0
    assert statistics.oldest_open[0].url.endswith("/pull/2")


def test_merged_and_closed_pull_requests_are_not_counted_as_open(fixed_now):
    from otterdog.webapp.statistics import aggregate_digests

    pull_requests = [
        _pull_request("2026-03-01T12:00:00Z", "2026-03-02T12:00:00Z", "2026-03-02T12:00:00Z", ("a-user", "User")),
        _pull_request("2026-03-01T12:00:00Z", "2026-03-02T12:00:00Z"),
        _pull_request("2026-03-01T12:00:00Z", number=3),
    ]

    statistics = aggregate_digests([_digest(pull_requests)], "month", None)

    assert sum(x.count for x in statistics.open_aging) == 1
    assert [x.number for x in statistics.oldest_open] == [3]


def test_the_age_of_an_open_pull_request_does_not_depend_on_the_selected_range(fixed_now):
    from otterdog.webapp.statistics import aggregate_digests

    # opened long before any range the ui offers, it still has to show up as open
    digests = [_digest([_pull_request("2025-01-01T12:00:00Z", number=7)])]

    within_a_week = aggregate_digests(digests, "day", datetime(2026, 3, 4, tzinfo=UTC))
    everything = aggregate_digests(digests, "month", None)

    assert [x.number for x in within_a_week.oldest_open] == [7]
    assert within_a_week.oldest_open[0].age_days == everything.oldest_open[0].age_days


def test_cycle_time_separates_auto_merged_from_manually_merged(fixed_now):
    from otterdog.webapp.statistics import aggregate_digests

    pull_requests = [
        # merged by the app after 15 minutes and 1 hour
        _pull_request("2026-03-10T00:00:00Z", "2026-03-10T00:15:00Z", "2026-03-10T00:15:00Z", ("otterdog", "Bot")),
        _pull_request("2026-03-10T00:00:00Z", "2026-03-10T01:00:00Z", "2026-03-10T01:00:00Z", ("otterdog", "Bot")),
        # merged by hand after 2 and 4 days
        _pull_request("2026-03-06T00:00:00Z", "2026-03-08T00:00:00Z", "2026-03-08T00:00:00Z", ("a-user", "User")),
        _pull_request("2026-03-06T00:00:00Z", "2026-03-10T00:00:00Z", "2026-03-10T00:00:00Z", ("a-user", "User")),
    ]

    statistics = aggregate_digests([_digest(pull_requests)], "month", None)

    by_label = {x.label: x for x in statistics.cycle_times}

    # nearest rank, so the median of two values is the lower one, and the value keeps its full
    # precision: rounding 0.25 to 0.2 would make the ui report 12 minutes instead of 15
    assert by_label["Auto-merge"].count == 2
    assert by_label["Auto-merge"].median_hours == 0.25
    assert by_label["Auto-merge"].p90_hours == 1.0
    assert by_label["Manual merge"].count == 2
    assert by_label["Manual merge"].median_hours == 48.0
    assert by_label["Manual merge"].p90_hours == 96.0

    # the overall figures still cover both populations together
    assert statistics.cycle_time_median_hours == 1.0


def test_cycle_time_of_a_population_without_any_merge_is_undefined(fixed_now):
    from otterdog.webapp.statistics import aggregate_digests

    pull_requests = [
        _pull_request("2026-03-10T00:00:00Z", "2026-03-10T00:15:00Z", "2026-03-10T00:15:00Z", ("otterdog", "Bot"))
    ]

    statistics = aggregate_digests([_digest(pull_requests)], "month", None)

    by_label = {x.label: x for x in statistics.cycle_times}

    assert by_label["Manual merge"].count == 0
    assert by_label["Manual merge"].median_hours is None
    assert by_label["Manual merge"].p90_hours is None


@pytest.mark.parametrize(
    ("time_range", "expected_days"),
    [("7d", 7), ("14d", 14), ("30d", 30)],
)
def test_a_range_covers_exactly_as_many_days_as_it_says(app, monkeypatch, time_range, expected_days):
    """A range of 7 days must produce 7 daily buckets, today included, not 8."""

    from otterdog.webapp.api import routes
    from otterdog.webapp.statistics import aggregate_digests

    monkeypatch.setattr(routes, "current_utc_time", lambda: datetime(2026, 3, 11, 12, 0, tzinfo=UTC))
    monkeypatch.setattr("otterdog.webapp.statistics.current_utc_time", lambda: datetime(2026, 3, 11, 12, 0, tzinfo=UTC))

    statistics = aggregate_digests([], "day", routes._since_of_range(time_range))

    assert len(statistics.activities) == expected_days
    assert statistics.activities[-1].period == "2026-03-11"


def test_the_all_range_has_no_lower_bound(app):
    from otterdog.webapp.api import routes

    assert routes._since_of_range("all") is None


def test_the_organization_breakdown_reports_how_many_it_ranks_among(fixed_now):
    from otterdog.webapp.statistics import aggregate_digests

    digests = [
        _digest(
            [
                _pull_request(
                    "2026-03-09T08:00:00Z", "2026-03-10T08:00:00Z", "2026-03-10T08:00:00Z", ("otterdog", "Bot")
                )
            ],
            org_id=f"org-{index:02d}",
        )
        for index in range(14)
    ]

    statistics = aggregate_digests(digests, "month", None)

    # only ten are listed, but the caller is told how many there are
    assert len(statistics.organizations) == 10
    assert statistics.organizations_total == 14


def test_the_age_of_the_data_is_that_of_the_oldest_digest(fixed_now):
    from otterdog.webapp.statistics import aggregate_digests

    recent = _digest([_pull_request("2026-03-09T08:00:00Z")], org_id="recent")
    stale = _digest([_pull_request("2026-03-09T08:00:00Z")], org_id="stale")
    stale["collected_at"] = "2026-03-01T00:00:00+00:00"

    statistics = aggregate_digests([recent, stale], "month", None)

    assert statistics.data_as_of == "2026-03-01T00:00:00+00:00"


async def test_a_rate_limited_organization_does_not_hold_back_the_others(monkeypatch):
    """A github app is rate limited per installation, so the other quotas stay usable."""

    from otterdog.providers.github.exception import RateLimitExceededException
    from otterdog.webapp import statistics

    class _Installation:
        def __init__(self, github_id):
            self.github_id = github_id
            self.installation_id = 1
            self.config_repo = ".eclipsefdn"

    collected = []

    async def collect(installation, bot_login):
        if installation.github_id == "exhausted":
            raise RateLimitExceededException("rate limit exceeded")

        collected.append(installation.github_id)
        return {"org_id": installation.github_id, "days": {}, "open": [], "open_now": 0, "bots": []}

    async def no_cache(installations):
        return [], list(installations)

    async def no_store(org_id, digest):
        return None

    monkeypatch.setattr(statistics, "_collect_organization_digest", collect)
    monkeypatch.setattr(statistics, "_read_cached_digests", no_cache)
    monkeypatch.setattr(statistics, "_store_digest", no_store)

    installations = [_Installation("exhausted"), _Installation("first"), _Installation("second")]
    digests, failed, rate_limited = await statistics.collect_organization_digests(installations, "otterdog")

    assert sorted(collected) == ["first", "second"]
    assert failed == ["exhausted"]
    assert rate_limited is True
    assert len(digests) == 2


def test_a_sub_hour_cycle_time_keeps_its_precision(fixed_now):
    """Rounding to a tenth of an hour would turn a 15 minute median into 12 minutes."""

    from otterdog.webapp.statistics import aggregate_digests

    pull_requests = [
        _pull_request("2026-03-10T00:00:00Z", "2026-03-10T00:15:00Z", "2026-03-10T00:15:00Z", ("otterdog", "Bot"))
    ]

    statistics = aggregate_digests([_digest(pull_requests)], "month", None)

    assert statistics.cycle_time_median_hours == 0.25
    assert round(statistics.cycle_time_median_hours * 60) == 15


def test_the_wait_time_covers_the_requests_the_cycle_time_leaves_out(fixed_now):
    """A pull request left open never reaches the cycle time, which is what hides the worst waits."""

    from otterdog.webapp.statistics import aggregate_digests

    pull_requests = [
        # merged within an hour
        _pull_request("2026-03-10T00:00:00Z", "2026-03-10T01:00:00Z", "2026-03-10T01:00:00Z", ("otterdog", "Bot")),
        # given up on after two days
        _pull_request("2026-03-08T12:00:00Z", "2026-03-10T12:00:00Z", number=2),
        # opened a hundred days ago and still waiting
        _pull_request("2025-12-01T12:00:00Z", number=3),
    ]

    statistics = aggregate_digests([_digest(pull_requests)], "month", None)

    by_label = {x.label: x for x in statistics.wait_times}

    # the cycle time only knows the merged one
    assert by_label["Merged only"].count == 1
    assert by_label["Merged only"].median_hours == 1.0

    # the wait covers the three of them, and the still open one dominates
    assert by_label["All requests"].count == 3
    assert by_label["All requests"].median_hours == 48.0
    assert by_label["All requests"].p90_hours == 2400.0


def test_the_wait_of_a_still_open_request_grows_with_time(fixed_now):
    from otterdog.webapp.statistics import aggregate_digests

    digests = [_digest([_pull_request("2026-03-10T12:00:00Z")])]

    statistics = aggregate_digests(digests, "month", None)
    by_label = {x.label: x for x in statistics.wait_times}

    # frozen now is 2026-03-11 12:00, so the request has been waiting for a day
    assert by_label["All requests"].median_hours == 24.0
    assert by_label["Merged only"].count == 0


async def test_a_refresh_of_the_digests_is_skipped_while_another_one_runs(fake_leases, monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock

    from otterdog.webapp import statistics

    refreshing = asyncio.Event()
    finish = asyncio.Event()

    async def collect(installations, bot_login, progress, **kwargs):
        await progress(1, 1, 1)
        refreshing.set()
        await finish.wait()
        return {}, [], False

    collect_digests = AsyncMock(side_effect=collect)
    monkeypatch.setattr(statistics, "get_app_bot_login", AsyncMock(return_value="otterdog[bot]"))
    monkeypatch.setattr(statistics, "_installations_for", AsyncMock(return_value=[]))
    monkeypatch.setattr(statistics, "collect_organization_digests", collect_digests)

    async with asyncio.timeout(5):
        first = asyncio.create_task(statistics.refresh_organization_digests())
        await refreshing.wait()

        # e.g. started by another worker
        await statistics.refresh_organization_digests()

        collect_digests.assert_awaited_once()
        # renewed as the first refresh makes progress
        assert fake_leases.renewals == 1

        finish.set()
        await first

    assert statistics._REFRESH_LOCK_KEY not in fake_leases.documents


async def test_a_refresh_whose_lease_is_left_unanswered_is_skipped(fake_leases, monkeypatch, caplog):
    """MongoDB does not answer the claim: no other refresh is known to be running, which is not reported either."""
    import asyncio
    from unittest.mock import AsyncMock

    from otterdog.webapp import lease, statistics

    async def never_answered(*args, **kwargs):
        await asyncio.Event().wait()

    collect_digests = AsyncMock()
    monkeypatch.setattr(lease, "_TIMEOUT_IN_SECONDS", 0.05)
    monkeypatch.setattr(fake_leases, "find_one_and_update", never_answered)
    monkeypatch.setattr(statistics, "collect_organization_digests", collect_digests)

    with caplog.at_level("INFO"):
        async with asyncio.timeout(2):
            await statistics.refresh_organization_digests()

    collect_digests.assert_not_awaited()
    assert "could not claim the lease of the refresh of the pull request digests, skipping it" in caplog.text
    assert "already running" not in caplog.text


async def test_a_refresh_whose_lease_could_not_be_renewed_releases_it_once_completed(fake_leases, monkeypatch):
    """
    A renewal failing, e.g. while MongoDB fails over, must not end the refresh: the lease expires if it can not be
    renewed anymore, while the organizations still being collected are not left to another refresh.
    """
    import asyncio
    from unittest.mock import AsyncMock

    from pymongo.errors import AutoReconnect

    from otterdog.webapp import statistics
    from otterdog.webapp.lease import Lease

    class _Installation:
        def __init__(self, github_id):
            self.github_id = github_id

    renewal_failed = asyncio.Event()
    slow_collected = asyncio.Event()
    all_renewed = asyncio.Event()
    renewals = 0
    renew = Lease.renew

    async def flaky_renew(self):
        nonlocal renewals
        renewals += 1
        number = renewals
        try:
            # the first renewal comes before collecting, the second one once the fast organization is collected
            if number == 2:
                renewal_failed.set()
                raise AutoReconnect("connection reset by peer")
            return await renew(self)
        finally:
            if number == 3:
                all_renewed.set()

    async def collect(installation, bot_login):
        if installation.github_id == "slow":
            await slow_collected.wait()
        return {"org_id": installation.github_id, "days": {}, "open": [], "open_now": 0, "bots": []}

    installations = [_Installation("fast"), _Installation("slow")]
    monkeypatch.setattr(Lease, "renew", flaky_renew)
    monkeypatch.setattr(statistics, "get_app_bot_login", AsyncMock(return_value="otterdog[bot]"))
    monkeypatch.setattr(statistics, "_installations_for", AsyncMock(return_value=installations))
    monkeypatch.setattr(statistics, "_collect_organization_digest", collect)
    monkeypatch.setattr(statistics, "_store_digest", AsyncMock())

    async with asyncio.timeout(5):
        refresh = asyncio.create_task(statistics.refresh_organization_digests())
        await renewal_failed.wait()
        # gives a refresh that would end on the failure the time to release its lease
        await asyncio.wait([refresh], timeout=0.1)

        slow_collected.set()
        await all_renewed.wait()
        (outcome,) = await asyncio.gather(refresh, return_exceptions=True)

    assert statistics._REFRESH_LOCK_KEY not in fake_leases.documents
    assert outcome is None


async def test_the_collections_in_progress_are_stopped_once_one_failed(monkeypatch):
    """They would otherwise go on querying GitHub after the caller reported the failure, e.g. of a statistics job."""
    import asyncio

    from otterdog.webapp import statistics

    class _Installation:
        def __init__(self, github_id):
            self.github_id = github_id

    outcome = {}

    async def collect(installation, bot_login):
        if installation.github_id == "slow":
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                outcome["slow"] = "cancelled"
                raise
        return {"org_id": installation.github_id, "days": {}, "open": [], "open_now": 0, "bots": []}

    async def no_store(org_id, digest):
        return None

    async def progress(processed, total, fetched):
        # e.g. the state of a job that could not be stored
        if processed == 1:
            raise ConnectionError("redis is not available")

    monkeypatch.setattr(statistics, "_collect_organization_digest", collect)
    monkeypatch.setattr(statistics, "_store_digest", no_store)

    installations = [_Installation("fast"), _Installation("slow")]

    async with asyncio.timeout(5):
        with pytest.raises(ConnectionError):
            await statistics.collect_organization_digests(installations, "otterdog", progress, refresh=True)

    assert outcome == {"slow": "cancelled"}


async def test_a_refresh_whose_renewals_are_left_unanswered_completes(fake_leases, monkeypatch):
    """MongoDB may never answer a renewal: the refresh goes on without it, and ends."""
    import asyncio
    from unittest.mock import AsyncMock

    from otterdog.webapp import lease, statistics

    class _Installation:
        github_id = "org"

    update_one = fake_leases.update_one

    async def never_answered(query, update, upsert=False):
        # the claim is still confirmed
        if "$expr" in query:
            return await update_one(query, update, upsert)
        await asyncio.Event().wait()

    async def collect(installation, bot_login):
        return {"org_id": installation.github_id, "days": {}, "open": [], "open_now": 0, "bots": []}

    store_digest = AsyncMock()
    monkeypatch.setattr(lease, "_TIMEOUT_IN_SECONDS", 0.05, raising=False)
    monkeypatch.setattr(fake_leases, "update_one", never_answered)
    monkeypatch.setattr(statistics, "get_app_bot_login", AsyncMock(return_value="otterdog[bot]"))
    monkeypatch.setattr(statistics, "_installations_for", AsyncMock(return_value=[_Installation()]))
    monkeypatch.setattr(statistics, "_collect_organization_digest", collect)
    monkeypatch.setattr(statistics, "_store_digest", store_digest)

    refresh = asyncio.create_task(statistics.refresh_organization_digests())
    done, _ = await asyncio.wait([refresh], timeout=2)
    refresh.cancel()

    assert done == {refresh}
    store_digest.assert_awaited_once()
    assert statistics._REFRESH_LOCK_KEY not in fake_leases.documents


async def test_the_collections_of_a_cancelled_caller_complete_their_cleanup(monkeypatch):
    """
    gather cancels every collection along with the caller, and ends with the first of them: cancelling the others
    once more would interrupt what they do to end, e.g. closing the client of the GraphQL API.
    """
    import asyncio

    from otterdog.webapp import statistics

    class _Installation:
        def __init__(self, github_id):
            self.github_id = github_id

    collecting = asyncio.Event()
    cleaned_up = []

    async def collect(installation, bot_login):
        try:
            if installation.github_id == "slow":
                collecting.set()
            await asyncio.Event().wait()
        finally:
            if installation.github_id == "slow":
                # as closing a client, takes more than one step of the event loop
                await asyncio.sleep(0.05)
                await asyncio.sleep(0.05)
            cleaned_up.append(installation.github_id)

    monkeypatch.setattr(statistics, "_collect_organization_digest", collect)

    installations = [_Installation("fast"), _Installation("slow")]

    async with asyncio.timeout(5):
        caller = asyncio.create_task(statistics.collect_organization_digests(installations, "otterdog", refresh=True))
        await collecting.wait()
        caller.cancel()

        with pytest.raises(asyncio.CancelledError):
            await caller

    assert sorted(cleaned_up) == ["fast", "slow"]


@pytest.mark.parametrize("cancellations", [1, 2])
async def test_a_cancelled_refresh_leaves_no_lease_behind(fake_leases, monkeypatch, cancellations):
    """
    Cancelled, e.g. as the webapp shuts down, the refresh cancels the collections in progress, each renewing the lease
    as it ends, while gather ends with the first of them. Quart then cancels the tasks still running a second time,
    which ends the refresh before its collections: a renewal completing after the release must not claim the lease.
    """
    import asyncio
    from unittest.mock import AsyncMock

    from otterdog.webapp import statistics

    class _Installation:
        def __init__(self, github_id):
            self.github_id = github_id

    slow_renewal = False
    renewing = asyncio.Event()
    update_one = fake_leases.update_one

    async def slowly_update_one(query, update, upsert=False):
        nonlocal slow_renewal
        if not slow_renewal:
            return await update_one(query, update, upsert)

        async def late_update_one():
            await asyncio.sleep(0.2)
            return await update_one(query, update, upsert)

        slow_renewal = False
        renewing.set()
        # as motor, goes on when the coroutine awaiting it is cancelled
        return await asyncio.shield(late_update_one())

    async def collect(installation, bot_login):
        nonlocal slow_renewal
        if installation.github_id == "blocked":
            await asyncio.Event().wait()
        # the renewal that follows takes a while
        slow_renewal = True
        return {"org_id": installation.github_id, "days": {}, "open": [], "open_now": 0, "bots": []}

    installations = [_Installation("blocked"), _Installation("collected")]
    monkeypatch.setattr(fake_leases, "update_one", slowly_update_one)
    monkeypatch.setattr(statistics, "get_app_bot_login", AsyncMock(return_value="otterdog[bot]"))
    monkeypatch.setattr(statistics, "_installations_for", AsyncMock(return_value=installations))
    monkeypatch.setattr(statistics, "_collect_organization_digest", collect)
    monkeypatch.setattr(statistics, "_store_digest", AsyncMock())

    async with asyncio.timeout(5):
        refresh = asyncio.create_task(statistics.refresh_organization_digests())
        await renewing.wait()

        for _ in range(cancellations):
            refresh.cancel()
            await asyncio.sleep(0.01)

        with pytest.raises(asyncio.CancelledError):
            await refresh

        # leaves the time to complete to a renewal that the release did not wait for
        await asyncio.sleep(0.3)

    assert statistics._REFRESH_LOCK_KEY not in fake_leases.documents


class _RedisLosingReplies:
    """
    Applies the commands of the statistics jobs, but loses the replies of some: the client sends such a command again,
    and returns the reply of that retry. A claim, a SET NX, then finds the key it set itself, and another worker may
    claim the key before a deletion or a state is sent again.
    """

    def __init__(
        self,
        values: dict[str, str] | None = None,
        *,
        claims_lose_replies: bool = False,
        claim_before_sent_again: str | None = None,
    ) -> None:
        self.values = dict(values or {})
        self.claims_lose_replies = claims_lose_replies
        self.claim_before_sent_again = claim_before_sent_again

    async def get(self, key):
        return self.values.get(key)

    async def set(self, key, value, nx=False, ex=None):
        if nx and key in self.values:
            return None

        self.values[key] = value
        return None if nx and self.claims_lose_replies else True

    async def delete(self, key):
        self._sent_again(key, lambda: self.values.pop(key, None))

    async def eval(self, script, numkeys, key, *args):
        import json

        from otterdog.webapp import statistics

        def delete_if_unchanged() -> None:
            (value,) = args
            if self.values.get(key) == value:
                del self.values[key]

        def set_unless_claimed_by_another() -> None:
            claim, value, _ = args
            if key not in self.values or json.loads(self.values[key]).get("claim") == claim:
                self.values[key] = value

        commands = {
            statistics._DELETE_IF_UNCHANGED: delete_if_unchanged,
            statistics._SET_UNLESS_CLAIMED_BY_ANOTHER: set_unless_claimed_by_another,
        }
        self._sent_again(key, commands[script])

    def _sent_again(self, key, command) -> None:
        command()
        if self.claim_before_sent_again is not None:
            self.values[key] = self.claim_before_sent_again
            command()


async def test_a_job_whose_claim_was_sent_again_after_its_reply_was_lost_is_started(monkeypatch):
    """Rather than reported as running, by nobody, until its key expires."""
    import json
    from unittest.mock import Mock

    from otterdog.webapp import statistics

    redis = _RedisLosingReplies(claims_lose_replies=True)

    def start(job, key, claim, *args):
        redis.values[key] = json.dumps({"status": "done", "result": {}, "claim": claim})

    app = Mock(add_background_task=Mock(side_effect=start))
    monkeypatch.setattr(statistics, "get_redis", lambda: redis)
    monkeypatch.setattr(statistics, "current_app", app)

    state = await statistics.get_pull_request_activity_job("month", "all", None, None)

    app.add_background_task.assert_called_once()
    assert state == {"status": "done", "result": {}}


async def test_a_job_claimed_by_another_worker_is_not_started_again(monkeypatch):
    import json
    from unittest.mock import Mock

    from otterdog.webapp import statistics

    key = statistics._job_key("month", "all", None)
    running = {"status": "running", "processed": 0, "total": 0, "fetched": 0}
    redis = _RedisLosingReplies({key: json.dumps({**running, "claim": "of another worker"})})

    app = Mock()
    monkeypatch.setattr(statistics, "get_redis", lambda: redis)
    monkeypatch.setattr(statistics, "current_app", app)

    state = await statistics.get_pull_request_activity_job("month", "all", None, None)

    app.add_background_task.assert_not_called()
    assert state == running


async def test_a_terminal_state_is_dropped_without_a_claim_made_meanwhile(monkeypatch):
    """
    The deletion of the terminal state of a job was applied but its reply lost, and another worker claimed the key
    before the client sent the deletion again: that claim must remain, or yet another worker would start the job.
    """
    import json
    from unittest.mock import Mock

    from otterdog.webapp import statistics

    key = statistics._job_key("month", "all", None)
    failed = {"status": "failed", "error": "rate limit exceeded"}
    claim = json.dumps({"status": "running", "processed": 0, "total": 0, "fetched": 0, "claim": "of another worker"})
    redis = _RedisLosingReplies({key: json.dumps(failed)}, claim_before_sent_again=claim)

    app = Mock()
    monkeypatch.setattr(statistics, "get_redis", lambda: redis)
    monkeypatch.setattr(statistics, "current_app", app)

    state = await statistics.get_pull_request_activity_job("month", "all", None, None)

    assert state == failed
    app.add_background_task.assert_not_called()
    assert redis.values.get(key) == claim


async def test_a_state_sent_again_does_not_overwrite_a_claim_made_meanwhile(monkeypatch):
    """
    The terminal state of a job was stored but its reply lost, a request read and dropped that state, and another
    worker claimed the key before the client sent the state again: that claim must remain, or yet another worker
    would start the job.
    """
    import json
    from unittest.mock import AsyncMock

    from otterdog.webapp import statistics

    key = statistics._job_key("month", "all", None)
    claim = json.dumps({"status": "running", "processed": 0, "total": 0, "fetched": 0, "claim": "of another worker"})
    redis = _RedisLosingReplies(claim_before_sent_again=claim)

    failure = AsyncMock(side_effect=RuntimeError("rate limit exceeded"))
    monkeypatch.setattr(statistics, "get_redis", lambda: redis)
    monkeypatch.setattr(statistics, "get_pull_request_activity", failure)

    await statistics._run_pull_request_activity_job(key, "of this worker", "month", "all", None, None)

    assert redis.values.get(key) == claim


async def test_the_claim_of_a_job_is_kept_in_its_states_but_not_returned(monkeypatch):
    import json
    from unittest.mock import AsyncMock, Mock

    from otterdog.webapp import statistics

    key = statistics._job_key("month", "all", None)
    redis = _RedisLosingReplies()

    app = Mock()
    failure = AsyncMock(side_effect=RuntimeError("rate limit exceeded"))
    monkeypatch.setattr(statistics, "get_redis", lambda: redis)
    monkeypatch.setattr(statistics, "current_app", app)
    monkeypatch.setattr(statistics, "get_pull_request_activity", failure)

    await statistics._run_pull_request_activity_job(key, "of this worker", "month", "all", None, None)

    failed = {"status": "failed", "error": "rate limit exceeded"}
    assert json.loads(redis.values[key]) == {**failed, "claim": "of this worker"}

    assert await statistics.get_pull_request_activity_job("month", "all", None, None) == failed
    app.add_background_task.assert_not_called()
    assert key not in redis.values
