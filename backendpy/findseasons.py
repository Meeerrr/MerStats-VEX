"""Lists season IDs. Usage: python findseasons.py [text to search for, e.g. "2026-2027"]"""
import sys

from robotevents_client import fetch_all_pages

if __name__ == "__main__":
    search = " ".join(sys.argv[1:]).lower()
    print("🔍 Fetching season IDs from RobotEvents...\n")
    for season in fetch_all_pages("/seasons"):
        name = season.get("name", "")
        if search in name.lower():
            program = (season.get("program") or {}).get("code", "Unknown")
            print(f"🏆 Program: {program} | Season: {name} | ---> ID: {season['id']}")
