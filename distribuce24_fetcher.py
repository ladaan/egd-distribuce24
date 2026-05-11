import os
import csv
import argparse
import requests
import json
from datetime import datetime, timedelta, time, date
from collections import defaultdict
from zoneinfo import ZoneInfo
from dotenv import load_dotenv

LOCAL_TZ = ZoneInfo("Europe/Prague")

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(SCRIPT_DIR, '.env'))

def get_access_token(client_id, client_secret):
    """Fetches the access token from the identity provider."""
    url = "https://idm.distribuce24.cz/oauth/token"
    payload = {
        "grant_type": "client_credentials",
        "client_id": client_id,
        "client_secret": client_secret,
        "scope": "namerena_data_openapi"
    }
    headers = {"Content-Type": "application/json"}

    try:
        response = requests.post(url, json=payload, headers=headers)
        response.raise_for_status()
        return response.json().get("access_token")
    except requests.exceptions.RequestException as e:
        print(f"Error getting access token: {e}")
        return None

def get_measured_data(access_token, ean_code, profile, from_date, to_date):
    """Fetches measured data for a given EAN code, profile, and date range."""
    url = f"https://data.distribuce24.cz/rest/spotreby"
    params = {
        "ean": ean_code,
        "profile": profile,
        "from": from_date,
        "to": to_date,
        "PageStart": 0,
        "PageSize": 3000
    }
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/json"
    }

    try:
        response = requests.get(url, headers=headers, params=params)
        response.raise_for_status()
        return response.json()
    except requests.exceptions.RequestException as e:
        print(f"Error getting data for profile {profile}: {e}")
        if e.response is not None:
            print(f"Response Status Code: {e.response.status_code}")
            print(f"Response Text: {e.response.text}")
        return None

def process_hourly_data(data):
    """Processes the raw API data into a list of quarter-hourly kWh values."""
    if not data:
        return []

    # API returns either a bare object {..., "data": [...]} (current)
    # or a single-element list [{..., "data": [...]}] (legacy)
    if isinstance(data, list):
        api_data_dict = data[0] if data else None
    elif isinstance(data, dict):
        api_data_dict = data
    else:
        api_data_dict = None

    if not api_data_dict or 'data' not in api_data_dict or not api_data_dict['data']:
        return []

    processed_data = []
    for item in api_data_dict['data']:
        processed_data.append({
            "timestamp": item['timestamp'],
            "kwh": round(float(item['value']) / 4, 4)
        })
    return processed_data


def load_cumulative_state(state_path):
    """Loads the last cumulative sum values from the state file."""
    if os.path.exists(state_path):
        with open(state_path) as f:
            return json.load(f)
    return {}


def save_cumulative_state(state_path, state):
    """Saves the current cumulative sum values to the state file."""
    with open(state_path, "w") as f:
        json.dump(state, f, indent=2)


def generate_import_csv(output_path, consumption_hourly, delivery_hourly, use_delta=False):
    """Aggregates 15-min data into hourly values and writes CSV for the
    Import Statistics HA plugin (klausj1/homeassistant-statistics).

    Two modes:
    - sum mode (default): uses state/sum columns with cumulative values.
      Works for initial imports without existing data in DB.
    - delta mode (--delta): uses delta column with hourly changes.
      Requires at least one existing record outside the import range.
    """
    rows = []

    for stat_id, quarter_data in [
        ("distribuce24:consumption", consumption_hourly),
        ("distribuce24:delivery", delivery_hourly),
    ]:
        # Group 15-min values by hour
        # Convert UTC timestamps to local time — this naturally skips
        # nonexistent DST hours (e.g. 02:00 on spring-forward day)
        hourly = defaultdict(float)
        for item in quarter_data:
            ts_utc = datetime.fromisoformat(item['timestamp'].replace('Z', '+00:00'))
            ts_local = ts_utc.astimezone(LOCAL_TZ)
            hour_key = ts_local.replace(minute=0, second=0, microsecond=0, tzinfo=None)
            hourly[hour_key] += item['kwh']

        if use_delta:
            for hour_key in sorted(hourly):
                rows.append({
                    "statistic_id": stat_id,
                    "start": hour_key.strftime("%Y-%m-%d %H:%M"),
                    "unit": "kWh",
                    "delta": round(hourly[hour_key], 4),
                })
        else:
            cumulative = 0.0
            for hour_key in sorted(hourly):
                cumulative = round(cumulative + hourly[hour_key], 4)
                rows.append({
                    "statistic_id": stat_id,
                    "start": hour_key.strftime("%Y-%m-%d %H:%M"),
                    "unit": "kWh",
                    "state": cumulative,
                    "sum": cumulative,
                })

    if use_delta:
        fieldnames = ["statistic_id", "start", "unit", "delta"]
    else:
        fieldnames = ["statistic_id", "start", "unit", "state", "sum"]

    with open(output_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    mode = "delta" if use_delta else "sum"
    print(f"Wrote {len(rows)} hourly rows ({mode} mode) to {output_path}")


def fetch_date_range(access_token, ean_code, profile, from_date, to_date):
    """Fetches data for a date range, chunking into 30-day blocks to stay within API PageSize limits."""
    all_data = []
    current = from_date
    while current <= to_date:
        chunk_end = min(current + timedelta(days=29), to_date)
        from_dt = datetime.combine(current, time.min).strftime('%Y-%m-%dT%H:%M:%S.000Z')
        to_dt = datetime.combine(chunk_end, time.max).strftime('%Y-%m-%dT%H:%M:%S.999Z')

        print(f"  Fetching {profile} from {current} to {chunk_end}...")
        data = get_measured_data(access_token, ean_code, profile, from_dt, to_dt)
        all_data.extend(process_hourly_data(data))

        current = chunk_end + timedelta(days=1)
    return all_data


def main():
    """Main function to orchestrate the data fetching and processing."""
    parser = argparse.ArgumentParser(description="Fetch Distribuce24 energy data")
    parser.add_argument("--from", dest="from_date", type=str,
                        help="Start date (YYYY-MM-DD). Defaults to D-2.")
    parser.add_argument("--to", dest="to_date", type=str,
                        help="End date (YYYY-MM-DD). Defaults to D-2.")
    parser.add_argument("--delta", action="store_true",
                        help="Use delta format (requires existing data in DB). Default is sum format.")
    args = parser.parse_args()

    client_id = os.environ.get('DISTRIBUCE24_CLIENT_ID')
    client_secret = os.environ.get('DISTRIBUCE24_CLIENT_SECRET')
    ean_code = os.environ.get('DISTRIBUCE24_EAN_CODE')

    if not all([client_id, client_secret, ean_code]):
        print("Error: Make sure .env exists with DISTRIBUCE24_CLIENT_ID, DISTRIBUCE24_CLIENT_SECRET, and DISTRIBUCE24_EAN_CODE.")
        return

    access_token = get_access_token(client_id, client_secret)
    if not access_token:
        return

    # Determine date range
    if args.from_date:
        from_date = date.fromisoformat(args.from_date)
    else:
        from_date = datetime.now().date() - timedelta(days=2)

    if args.to_date:
        to_date = date.fromisoformat(args.to_date)
    else:
        to_date = from_date

    print(f"Date range: {from_date} to {to_date}")

    # Fetch data (chunked for large ranges)
    consumption_hourly = fetch_date_range(access_token, ean_code, "ICC1", from_date, to_date)
    delivery_hourly = fetch_date_range(access_token, ean_code, "ISC1", from_date, to_date)

    # Generate CSV for Import Statistics plugin
    csv_path = os.path.join(SCRIPT_DIR, "distribuce24_import.csv")
    generate_import_csv(csv_path, consumption_hourly, delivery_hourly, use_delta=args.delta)

    # Save local JSON backup (raw 15-min data)
    output_data = {
        "last_updated": datetime.now().isoformat(),
        "date_from": from_date.isoformat(),
        "date_to": to_date.isoformat(),
        "consumption_hourly": consumption_hourly,
        "delivery_hourly": delivery_hourly,
    }
    json_path = os.path.join(SCRIPT_DIR, "distribuce24_data.json")
    with open(json_path, "w") as f:
        json.dump(output_data, f, indent=4)
    print(f"Saved 15-min backup to {json_path}")

if __name__ == "__main__":
    main()
