import os
import sys
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest
import requests

# Ensure pytest can find the backend modules
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import fast_worker
import raw_data_builder
import robotevents_client
import worker
from robotevents_client import RobotEventsError, fetch_all_pages


def response(status=200, data=None, last_page=1, headers=None):
    res = MagicMock(status_code=status, headers=headers or {}, text="")
    res.json.return_value = {"data": data or [], "meta": {"last_page": last_page}}
    return res


def season(season_id, days_until_end):
    end = datetime.now() + timedelta(days=days_until_end)
    return {"id": season_id, "end": end.strftime("%Y-%m-%dT00:00:00Z")}


@pytest.fixture(autouse=True)
def no_sleep():
    with patch("time.sleep") as sleep:
        yield sleep


@pytest.fixture
def api_get():
    with patch("robotevents_client.requests.get") as get:
        yield get


# ---------- API client ----------

def test_uses_new_endpoint_and_reads_every_page(api_get):
    api_get.side_effect = [response(data=[1, 2], last_page=2), response(data=[3], last_page=2)]

    assert fetch_all_pages("/events", {"season[]": 204}) == [1, 2, 3]

    assert api_get.call_args_list[0].args[0] == "https://events.vex.com/api/v2/events"
    assert [c.kwargs["params"]["page"] for c in api_get.call_args_list] == [1, 2]
    assert api_get.call_args.kwargs["params"]["season[]"] == 204


@pytest.mark.parametrize("failure", [
    response(500), response(429), requests.exceptions.Timeout("timed out"),
])
def test_temporary_failure_is_retried(api_get, failure):
    api_get.side_effect = [failure, response(data=["ok"])]
    assert fetch_all_pages("/seasons") == ["ok"]


def test_rate_limit_honours_retry_after(api_get, no_sleep):
    api_get.side_effect = [response(429, headers={"Retry-After": "7"}), response()]
    fetch_all_pages("/seasons")
    no_sleep.assert_called_once_with(7)


@pytest.mark.parametrize("status", [429, 500])
def test_permanent_outage_raises_instead_of_returning_partial_data(api_get, status):
    api_get.side_effect = [response(data=[1], last_page=2)] + [response(status)] * robotevents_client.MAX_ATTEMPTS
    with pytest.raises(RobotEventsError):
        fetch_all_pages("/seasons")


@pytest.mark.parametrize("status", [401, 404])
def test_client_errors_fail_immediately(api_get, status):
    api_get.return_value = response(status)
    with pytest.raises(RobotEventsError):
        fetch_all_pages("/seasons")
    assert api_get.call_count == 1


# ---------- Smart Router ----------

def test_router_picks_active_and_missing_seasons():
    seasons = [season(204, 100), season(197, -200), season(190, -500)]

    def db_check(url, **kwargs):
        res = MagicMock()
        res.json.return_value = [{"id": 1}] if "eq.197&" in url else []
        return res

    with patch.object(raw_data_builder, "TARGET_SEASONS", [204, 197, 190]), \
            patch("raw_data_builder.fetch_all_pages", return_value=seasons), \
            patch("raw_data_builder.requests.get", side_effect=db_check):
        # 204 is active, 197 is archived and stored, 190 is archived but missing
        assert raw_data_builder.get_seasons_to_process() == [204, 190]


def test_failed_event_is_reported_and_the_rest_is_uploaded():
    match = {"id": 9, "alliances": [
        {"color": "red", "score": 5, "teams": [{"team": {"name": "A"}}, {"team": None}]},
        {"color": "blue", "score": 3, "teams": [{"team": {"name": "B"}}]},
    ]}

    def fetch(path, params=None):
        if path == "/events":
            return [{"id": i, "sku": f"RE-{i}", "divisions": [{"id": 1}]} for i in (1, 2)]
        if path.startswith("/events/1/"):
            raise RobotEventsError("down")
        return [match]

    with patch("raw_data_builder.fetch_all_pages", side_effect=fetch), \
            patch("raw_data_builder.upload_to_supabase") as upload:
        assert raw_data_builder.build_cache([204]) == ["RE-1"]

    (row,), = upload.call_args.args
    assert (row["id"], row["match_data"]["rt"]) == (9, ["A"])


# ---------- Leaderboard safety ----------

def test_partial_database_read_never_overwrites_leaderboard():
    page = MagicMock()
    page.json.return_value = [{"match_data": {"rs": 1, "bs": 0, "rt": ["A"], "bt": ["B"]}}] * 500
    broken = MagicMock()
    broken.raise_for_status.side_effect = requests.exceptions.HTTPError("500")

    with patch("fast_worker.requests.get", side_effect=[page, broken]), \
            patch("fast_worker.requests.post") as post:
        assert fast_worker.run_fast_compute([197]) == [197]
    post.assert_not_called()


@pytest.mark.parametrize("days_until_end, locked", [(100, False), (-100, True)])
def test_worker_only_locks_finished_seasons(days_until_end, locked):
    alliances = [{"color": c, "score": s, "teams": [{"team": {"name": n}}]}
                 for c, s, n in (("red", 5, "A"), ("blue", 3, "B"))]

    def fetch(path, params=None):
        if path == "/seasons":
            return [season(204, days_until_end)]
        if path == "/events":
            return [{"id": 1, "sku": "RE-1", "start": "2020-01-01", "divisions": [{"id": 1}]}]
        return [{"alliances": alliances}] if path.endswith("/matches") else [{"team": {"name": "A"}}]

    with patch.object(worker, "TARGET_SEASONS", [204]), \
            patch("worker.check_season_completed", return_value=False), \
            patch("worker.fetch_all_pages", side_effect=fetch), \
            patch("worker.requests.post", return_value=MagicMock(status_code=201)) as post, \
            patch("worker.mark_season_completed") as lock:
        worker.run_worker()

    assert lock.called == locked
    roster = post.call_args_list[0].kwargs["json"]
    assert {t["id"] for t in roster} == {"A", "B"}
