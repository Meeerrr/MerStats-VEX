import requests
import os
import sys
import time
from dotenv import load_dotenv
from fast_worker import run_fast_compute
from robotevents_client import RobotEventsError, fetch_all_pages, is_season_active

load_dotenv()

# ==========================================
# API KEYS & HEADERS
# ==========================================
SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY")

supabase_headers = {
    "apikey": SUPABASE_KEY,
    "Authorization": f"Bearer {SUPABASE_KEY}",
    "Content-Type": "application/json",
    "Prefer": "resolution=merge-duplicates"
}

# The master list of seasons you care about.
# You can add new ones here, and the Smart Router will handle the rest!
TARGET_SEASONS = [204, 197, 190, 240, 181, 173, 154, 139, 130, 125, 119, 115, 110, 102, 92]

def upload_to_supabase(payload, batch_size=1000):
    endpoint = f"{SUPABASE_URL}/rest/v1/raw_matches"
    for i in range(0, len(payload), batch_size):
        batch = payload[i:i + batch_size]
        res = requests.post(endpoint, json=batch, headers=supabase_headers, timeout=60)
        if res.status_code in [200, 201]:
            print(f"   ☁️ Upserted batch of {len(batch)} matches to Cloud.")
        else:
            raise requests.exceptions.HTTPError(f"Batch failed: HTTP {res.status_code} {res.text}")

# ==========================================
# 🔥 THE SMART ROUTER LOGIC
# ==========================================
def get_seasons_to_process():
    print("🧠 Initializing Smart Router...")
    print("📡 Fetching official season status from RobotEvents...")

    # 1. Get the official start/end dates for every season
    all_re_seasons = fetch_all_pages("/seasons")
    season_meta_map = {s['id']: s for s in all_re_seasons}

    seasons_to_run = []

    for season_id in TARGET_SEASONS:
        meta = season_meta_map.get(season_id)
        if not meta:
            print(f"   ⚠️ Season {season_id} is unknown to RobotEvents. Skipped.")
            continue

        # 2. Check if the season is ACTIVE by looking at the official end date
        if is_season_active(meta):
            print(f"   🟢 Season {season_id} is ACTIVE. Added to queue.")
            seasons_to_run.append(season_id)
        else:
            # 3. If archived, check if we already downloaded it by asking Supabase for just 1 row
            db_check = requests.get(f"{SUPABASE_URL}/rest/v1/raw_matches?season_id=eq.{season_id}&select=id&limit=1", headers=supabase_headers, timeout=20)
            db_check.raise_for_status()

            if len(db_check.json()) == 0:
                print(f"   🟡 Season {season_id} is ARCHIVED but missing data. Added to queue (One-Time Download).")
                seasons_to_run.append(season_id)
            else:
                print(f"   ⚪ Season {season_id} is ARCHIVED and completed. Skipped.")
    return seasons_to_run

# ==========================================

def team_names(alliance):
    names = [(t.get("team") or {}).get("name") for t in alliance.get("teams") or []]
    return [name for name in names if name]

def build_cache(active_seasons):
    """Downloads each season's matches and returns the SKUs of events that failed."""
    failed_events = []
    if not active_seasons:
        print("✅ No new seasons require data fetching!")
        return failed_events

    print(f"\n🚀 Starting Database Cache Builder for {len(active_seasons)} seasons...")

    for season_id in active_seasons:
        print(f"\n==================================================")
        print(f"📅 CACHING SEASON ID: {season_id}")
        print(f"==================================================")

        print("📡 Fetching event manifest...", end=" ")
        all_events = fetch_all_pages("/events", {"season[]": season_id})
        print(f"✅ Found {len(all_events)} events.\n")

        if not all_events:
            continue

        matches_payload = []

        for idx, event in enumerate(all_events):
            print(f"[{idx+1}/{len(all_events)}] Extracting Matches: {event.get('sku')}", end=" ")
            # 1. Grab the official level from RobotEvents (e.g., "World", "Signature", "National")
            event_level = event.get('level', 'Local')

            for div in event.get('divisions') or []:
                try:
                    div_matches = fetch_all_pages(f"/events/{event['id']}/divisions/{div['id']}/matches")
                except RobotEventsError as e:
                    print(f"\n   ❌ {e}")
                    failed_events.append(event.get('sku'))
                    continue

                for m in div_matches:
                    alliances = m.get("alliances", [])
                    if len(alliances) < 2:
                        continue

                    red_all = alliances[0] if alliances[0].get("color") == "red" else alliances[1]
                    blue_all = alliances[0] if alliances[0].get("color") == "blue" else alliances[1]

                    red_score = red_all.get("score", 0)
                    blue_score = blue_all.get("score", 0)

                    if red_score == 0 and blue_score == 0:
                        continue

                    red_teams = team_names(red_all)
                    blue_teams = team_names(blue_all)

                    #  micro JSON
                    micro_match = {
                        "rs": red_score,
                        "rt": red_teams,
                        "bs": blue_score,
                        "bt": blue_teams,
                        "lvl": event_level
                    }

                    matches_payload.append({
                        "id": m["id"],
                        "season_id": season_id,
                        "match_data": micro_match,
                    })

            time.sleep(1)

            if len(matches_payload) >= 5000:
                print("\n   📦 Payload full. Uploading chunk...")
                upload_to_supabase(matches_payload)
                matches_payload = []

        if matches_payload:
            print(f"\n   📦 Finalizing Season {season_id} uploads...")
            upload_to_supabase(matches_payload)

    return failed_events

if __name__ == "__main__":
    # 1. Run the Smart Router, or force specific seasons: python raw_data_builder.py 197 190
    seasons_to_process = [int(arg) for arg in sys.argv[1:]] or get_seasons_to_process()

    # 2. Only scrape the seasons that actually need it
    failed_events = build_cache(seasons_to_process)
    failed_seasons = []

    # 3. Only crunch math for the seasons that were scraped
    if seasons_to_process:
        print("\n✅ CACHE COMPLETE. Automatically launching the Lightning Engine...")
        time.sleep(2)
        failed_seasons = run_fast_compute(seasons_to_process)
    else:
        print("\n✅ Smart Router determined no updates were needed today. Pipeline resting.")

    if failed_events:
        print(f"\n❌ {len(failed_events)} event downloads failed: {failed_events}")
        print("   Re-run with the season ID as an argument to fetch them again.")
    if failed_events or failed_seasons:
        sys.exit(1)
