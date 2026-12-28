import requests
import os
import time
from datetime import datetime, timezone
from dotenv import load_dotenv
from engine import calculate_truerank
from robotevents_client import RobotEventsError, fetch_all_pages, is_season_active

load_dotenv()

SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY")

supabase_headers = {"apikey": SUPABASE_KEY, "Authorization": f"Bearer {SUPABASE_KEY}", "Content-Type": "application/json", "Prefer": "resolution=merge-duplicates"}

TARGET_SEASONS = [204, 197, 240, 190, 181, 173, 154, 139, 130, 125, 119, 115, 110, 102, 92, 85, 73]

def upload_in_batches(endpoint, payload, headers, batch_size=1000):
    """Returns True only if every batch was stored."""
    all_ok = True
    for i in range(0, len(payload), batch_size):
        batch = payload[i:i + batch_size]
        res = requests.post(endpoint, json=batch, headers=headers, timeout=60)
        if res.status_code in [200, 201]: print(f"   -> Uploaded batch of {len(batch)}")
        else:
            print(f"   -> ❌ Batch failed: {res.text}")
            all_ok = False
    return all_ok

def check_season_completed(season_id):
    url = f"{SUPABASE_URL}/rest/v1/season_status?season_id=eq.{season_id}&select=is_completed"
    try:
        res = requests.get(url, headers=supabase_headers, timeout=20)
        if res.status_code == 200:
            data = res.json()
            if data and data[0].get('is_completed') == True: return True
    except requests.exceptions.RequestException as e:
        print(f"⚠️ Could not read season status: {e}")
    return False

def mark_season_completed(season_id):
    url = f"{SUPABASE_URL}/rest/v1/season_status"
    payload = {"season_id": season_id, "is_completed": True, "last_updated": datetime.now(timezone.utc).isoformat()}
    requests.post(url, json=payload, headers=supabase_headers, timeout=20).raise_for_status()

def run_worker():
    print(f"🤖 Starting Pipeline for {len(TARGET_SEASONS)} seasons...")
    season_meta = {s["id"]: s for s in fetch_all_pages("/seasons")}

    for season_id in TARGET_SEASONS:
        print(f"\n==================================================")
        print(f"📅 COMMENCING PROCESSING FOR SEASON ID: {season_id}")
        print(f"==================================================")

        if check_season_completed(season_id):
            print(f"✅ Season {season_id} is marked as COMPLETED. Skipping.")
            continue

        print("📡 Fetching event manifest...", end=" ")
        all_events = fetch_all_pages("/events", {"season[]": season_id})
        today = datetime.now().strftime('%Y-%m-%d')
        past_events = [e for e in all_events if e.get('start', '')[:10] < today]
        print(f"✅ Found {len(past_events)} completed events.\n")

        if not past_events: continue

        all_teams, all_matches, failed_events = [], [], []
        for idx, event in enumerate(past_events):
            print(f"[{idx+1}/{len(past_events)}] Extracting: {event.get('sku')}")
            try:
                for div in event.get('divisions') or []:
                    div_path = f"/events/{event['id']}/divisions/{div['id']}"
                    print("   ↳ Roster: ", end="", flush=True)
                    all_teams.extend([r["team"] for r in fetch_all_pages(f"{div_path}/rankings")])
                    print("   ↳ Matches: ", end="", flush=True)
                    all_matches.extend(fetch_all_pages(f"{div_path}/matches"))
            except RobotEventsError as e:
                print(f"\n   ❌ {e}")
                failed_events.append(event.get('sku'))
            time.sleep(3)

        if failed_events:
            # Ratings built from a partial season would replace correct ones
            print(f"❌ Skipping season {season_id}, these events could not be downloaded: {failed_events}")
            continue

        if not all_matches: continue

        # Teams can play without appearing in the rankings; they need a roster row too
        for match in all_matches:
            for alliance in match["alliances"]:
                all_teams.extend(t["team"] for t in alliance["teams"])

        print(f"\n🧠 Running TrueRank & OPR Engine on {len(all_matches)} matches...")
        final_elo_data = calculate_truerank(all_teams, all_matches)

        for data in final_elo_data: data["season_id"] = season_id

        print("\n☁️ Connecting to Supabase...")
        print(f"☁️ Step 1/2: Pushing global roster...")
        teams_payload = []
        seen_teams = set()
        for t in all_teams:
            t_id = t.get("name") or t.get("code") or t.get("number")
            if not t_id or t_id in seen_teams: continue
            seen_teams.add(t_id)
            teams_payload.append({"id": t_id, "team_name": t.get("team_name", t.get("name", "Unknown Name")), "grade_level": t.get("grade", "Unknown")})
        teams_ok = upload_in_batches(f"{SUPABASE_URL}/rest/v1/teams", teams_payload, supabase_headers)

        print(f"\n☁️ Step 2/2: Uploading {len(final_elo_data)} Elo & OPR records...")
        ranks_ok = upload_in_batches(f"{SUPABASE_URL}/rest/v1/global_truerank", final_elo_data, supabase_headers)

        # Only lock seasons that have officially ended and were fully stored
        meta = season_meta.get(season_id)
        if meta and not is_season_active(meta) and teams_ok and ranks_ok:
            print(f"\n🔒 Locking Season {season_id} as COMPLETED.")
            mark_season_completed(season_id)

if __name__ == "__main__":
    run_worker()
