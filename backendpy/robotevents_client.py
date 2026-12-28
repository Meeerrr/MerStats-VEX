"""Shared access to the VEX Events (RobotEvents v2) API."""
import os
import time
from datetime import datetime

import requests
from dotenv import load_dotenv

load_dotenv()

# RobotEvents moved here in 2026; www.robotevents.com/api/v2 now returns 404.
# Spec: https://events.vex.com/api/v2/swagger.yml
API_BASE_URL = "https://events.vex.com/api/v2"

MAX_ATTEMPTS = 5


class RobotEventsError(Exception):
    """A page could not be fetched, so the result would have been incomplete."""


def _retry_delay(response, attempt):
    """Seconds to wait before the next attempt (honours Retry-After if sent)."""
    if response is not None:
        retry_after = response.headers.get("Retry-After", "")
        if retry_after.isdigit():
            return min(int(retry_after), 60)
    return min(5 * 2 ** attempt, 60)


def _get_page(url, params):
    headers = {
        "Authorization": f"Bearer {os.environ.get('ROBOT_EVENTS_KEY')}",
        "Accept": "application/json",
    }
    problem = ""
    for attempt in range(MAX_ATTEMPTS):
        res = None
        try:
            res = requests.get(url, headers=headers, params=params, timeout=15)
            if res.status_code == 200:
                return res.json()
            problem = f"HTTP {res.status_code}"
            if res.status_code in (401, 403):
                raise RobotEventsError(
                    f"{problem} for {url}: check ROBOT_EVENTS_KEY. "
                    f"Tokens are requested at {API_BASE_URL}/accessRequest/create"
                )
            if res.status_code != 429 and res.status_code < 500:
                raise RobotEventsError(f"{problem} for {url}")
        except (requests.exceptions.RequestException, ValueError) as e:
            problem = f"{type(e).__name__}: {e}"

        if attempt < MAX_ATTEMPTS - 1:
            delay = _retry_delay(res, attempt)
            print(f"\n⚠️ {problem}. Retrying in {delay}s...")
            time.sleep(delay)

    raise RobotEventsError(f"Gave up on {url} after {MAX_ATTEMPTS} attempts ({problem})")


def fetch_all_pages(path, params=None):
    """
    Returns every row of a paginated endpoint, e.g. fetch_all_pages("/seasons").
    Raises RobotEventsError rather than silently returning partial data.
    """
    results = []
    current_page = 1
    last_page = 1

    while current_page <= last_page:
        page_params = {"per_page": 250, **(params or {}), "page": current_page}
        data = _get_page(f"{API_BASE_URL}{path}", page_params)
        results.extend(data.get("data") or [])
        last_page = (data.get("meta") or {}).get("last_page") or 1
        print("■", end="", flush=True)
        current_page += 1

    print()
    return results


def is_season_active(season):
    """True until the season's official end date has passed."""
    end_date = season.get("end")
    if not end_date:
        return False
    return datetime.now().date() <= datetime.strptime(end_date[:10], "%Y-%m-%d").date()
