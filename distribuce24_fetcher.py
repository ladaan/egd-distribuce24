import os
import csv
import requests
import json
import configparser
from datetime import datetime, timedelta, time
from collections import defaultdict

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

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
    if not data or not isinstance(data, list) or not data[0]:
        return []

    api_data_dict = data[0]
    if 'data' not in api_data_dict or not api_data_dict['data']:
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


def generate_import_csv(output_path, consumption_hourly, delivery_hourly, cumulative_state):
    """Aggregates 15-min data into hourly values and writes CSV for the
    Import Statistics HA plugin (klausj1/homeassistant-statistics).

    Columns: statistic_id, start, unit, state, sum
    - state: the meter reading (cumulative across all imports)
    - sum:   cumulative total since first import (tracks growth in HA)
    """
    rows = []

    for stat_id, quarter_data in [
        ("distribuce24:consumption", consumption_hourly),
        ("distribuce24:delivery", delivery_hourly),
    ]:
        # Group 15-min values by hour
        hourly = defaultdict(float)
        for item in quarter_data:
            ts = datetime.fromisoformat(item['timestamp'].replace('Z', '+00:00'))
            hour_key = ts.replace(minute=0, second=0, microsecond=0)
            hourly[hour_key] += item['kwh']

        # Continue from last known cumulative value
        cumulative = cumulative_state.get(stat_id, 0.0)
        for hour_key in sorted(hourly):
            cumulative = round(cumulative + hourly[hour_key], 4)
            rows.append({
                "statistic_id": stat_id,
                "start": hour_key.strftime("%Y-%m-%d %H:%M"),
                "unit": "kWh",
                "state": cumulative,
                "sum": cumulative,
            })

        # Update state for next run
        cumulative_state[stat_id] = cumulative

    with open(output_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["statistic_id", "start", "unit", "state", "sum"])
        writer.writeheader()
        writer.writerows(rows)

    print(f"Wrote {len(rows)} hourly rows to {output_path}")


def main():
    """Main function to orchestrate the data fetching and processing."""
    config = configparser.ConfigParser()
    config.read(os.path.join(SCRIPT_DIR, 'config.ini'))

    try:
        client_id = config['distribuce24']['client_id']
        client_secret = config['distribuce24']['client_secret']
        ean_code = config['distribuce24']['ean_code']
    except KeyError:
        print("Error: Make sure config.ini exists and has client_id, client_secret, and ean_code under the [distribuce24] section.")
        return

    access_token = get_access_token(client_id, client_secret)
    if not access_token:
        return

    # Get the date range for the day before yesterday
    target_day = datetime.now().date() - timedelta(days=2)
    from_datetime = datetime.combine(target_day, time.min).strftime('%Y-%m-%dT%H:%M:%S.000Z')
    to_datetime = datetime.combine(target_day, time.max).strftime('%Y-%m-%dT%H:%M:%S.999Z')

    # Fetch consumption data (ICC1 - spotřeba ze sítě)
    consumption_data = get_measured_data(access_token, ean_code, "ICC1", from_datetime, to_datetime)
    consumption_hourly = process_hourly_data(consumption_data)

    # Fetch delivery data (ISC1 - dodávka do sítě)
    delivery_data = get_measured_data(access_token, ean_code, "ISC1", from_datetime, to_datetime)
    delivery_hourly = process_hourly_data(delivery_data)

    # Load cumulative state from previous runs
    state_path = os.path.join(SCRIPT_DIR, "cumulative_state.json")
    cumulative_state = load_cumulative_state(state_path)

    # Generate CSV for Import Statistics plugin (hourly aggregated)
    csv_path = os.path.join(SCRIPT_DIR, "distribuce24_import.csv")
    generate_import_csv(csv_path, consumption_hourly, delivery_hourly, cumulative_state)

    # Persist cumulative state for next run
    save_cumulative_state(state_path, cumulative_state)

    # Save local JSON backup (raw 15-min data)
    output_data = {
        "last_updated": datetime.now().isoformat(),
        "date": target_day.isoformat(),
        "consumption_hourly": consumption_hourly,
        "delivery_hourly": delivery_hourly,
    }
    json_path = os.path.join(SCRIPT_DIR, "distribuce24_data.json")
    with open(json_path, "w") as f:
        json.dump(output_data, f, indent=4)
    print(f"Saved 15-min backup to {json_path}")

if __name__ == "__main__":
    main()
