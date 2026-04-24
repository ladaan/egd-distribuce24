# Distribuce24 — Data Fetcher

Fetch data from https://www.egd.cz/distribuce24 and store to CSV and JSON file. Then import it to Home Assistant.

## Architecture

```
┌──────────────┐   cron (daily)  ┌──────────────────────┐
│ Distribuce24 │ ◄────────────── │ distribuce24_fetcher │
│     API      │   fetch D-2     │       .py            │
└──────────────┘                 └──────┬───────────────┘
                                        │
                              ┌─────────┴─────────┐
                              ▼                   ▼
                     distribuce24_        distribuce24_
                     _import.csv          _data.json
                     (hourly, for HA)     (15-min backup)
```

## Prerequisites

- Python 3.x with `requests` and `python-dotenv` (`pip install requests python-dotenv`)
- Distribuce24 API credentials (client_id, client_secret, EAN code)

## Setup

### 1. Configure credentials

Credentials are loaded from a `.env` file (kept out of git to avoid leaking secrets):

```bash
cp .env.example .env
# Edit .env with your Distribuce24 credentials
```

### 2. Initial import (full history)

```bash
python3 distribuce24_fetcher.py --from 2025-01-01 --to 2026-04-18
```

Copy the CSV to HA and run the import action (see [Importing into Home Assistant](#importing-into-home-assistant)).

### 3. Daily updates

Data becomes available ~40 hours after the measurement day (D-2). After the initial import, use `--delta` for daily updates. Pick the approach that matches your HA deployment:

#### Option A: cron (HA in Docker / separate host)

```bash
crontab -e
```

```cron
0 6 * * * cd /ha/egd && /usr/bin/python3 distribuce24_fetcher.py --delta && cp distribuce24_import.csv /path/to/ha/config/ >> /var/log/distribuce24.log 2>&1
```

Then add an HA automation to import the CSV 5 minutes later (see [Automated import](#automated-import)).

#### Option B: HA shell_command + automation (HAOS)

Trigger the script from HA itself (recommended for HAOS). Deploy the script (and its `.env`) under `/config/`, e.g. `/config/egd-distribuce24/`.

Add a shell command in `configuration.yaml`:

```yaml
shell_command:
  fetch_distribuce24: "cd /config/egd-distribuce24 && python3 distribuce24_fetcher.py --delta >> /config/egd-distribuce24/distribuce24.log 2>&1"
```

Add an automation (e.g. in `automations.yaml`) to run the fetch at 06:00:

```yaml
- alias: "Fetch Distribuce24 Data"
  trigger:
    - platform: time
      at: "06:00:00"
  action:
    - action: shell_command.fetch_distribuce24
```

Then add the import automation 5 minutes later (see [Automated import](#automated-import)).

> **Note:** In HAOS, `/homeassistant` on the host is mounted as `/config` inside the HA container. Restart HA after editing `configuration.yaml` to register the new `shell_command`.

### Command-line options

| Option | Description |
|---|---|
| (no args) | Fetch D-2 data in sum mode |
| `--from YYYY-MM-DD` | Start date (default: D-2) |
| `--to YYYY-MM-DD` | End date (default: same as `--from`) |
| `--delta` | Use delta format (requires existing data in DB, use for daily updates) |

## Output Files

### `distribuce24_import.csv`

Hourly-aggregated CSV for the [Import Statistics](https://github.com/klausj1/homeassistant-statistics) HA plugin. Timestamps are in local time (`Europe/Prague`).

**Sum mode** (default, for initial import):

| Column | Description |
|---|---|
| `statistic_id` | `distribuce24:consumption` or `distribuce24:delivery` |
| `start` | Hourly timestamp in local time (`YYYY-MM-DD HH:MM`) |
| `unit` | `kWh` |
| `state` | Cumulative meter reading (running total) |
| `sum` | Cumulative total since first record |

**Delta mode** (`--delta`, for daily updates):

| Column | Description |
|---|---|
| `statistic_id` | `distribuce24:consumption` or `distribuce24:delivery` |
| `start` | Hourly timestamp in local time (`YYYY-MM-DD HH:MM`) |
| `unit` | `kWh` |
| `delta` | kWh consumed/delivered in that hour |

Example (delta):
```csv
statistic_id,start,unit,delta
distribuce24:consumption,2026-04-04 01:00,kWh,0.125
distribuce24:consumption,2026-04-04 02:00,kWh,0.082
distribuce24:delivery,2026-04-04 01:00,kWh,0.0
distribuce24:delivery,2026-04-04 02:00,kWh,0.12
```

### `distribuce24_data.json`

Raw 15-minute interval data backup with fields: `last_updated`, `date`, `consumption_hourly`, `delivery_hourly`.

## Importing into Home Assistant

### Manual import

1. Install [Import Statistics](https://github.com/klausj1/homeassistant-statistics) via HACS
2. Copy `distribuce24_import.csv` to your HA `/config/` directory
3. Go to **Developer Tools > Actions** and call `import_statistics.import_from_file` with:
   - Filename: `distribuce24_import.csv`
   - Delimiter: `,`
   - Datetime format: `%Y-%m-%d %H:%M`
   - Timezone: your local timezone (e.g. `Europe/Prague`)

### Automated import

1. Set up the cron job (see [Daily updates](#3-daily-updates-cron))
2. Add this automation to HA (e.g. in `automations.yaml`):

```yaml
- alias: "Import Distribuce24 data"
  trigger:
    - platform: time
      at: "06:05:00"
  action:
    - action: import_statistics.import_from_file
      data:
        filename: distribuce24_import.csv
        delimiter: ","
        datetime_format: "%Y-%m-%d %H:%M"
        timezone_identifier: "Europe/Prague"
```

## Energy Dashboard

External statistics can take up to 24 hours to appear after the first import.

1. Go to **Settings > Dashboards > Energy**
2. **Grid consumption** -> Add consumption -> select `distribuce24:consumption`
3. **Return to grid** -> Add return -> select `distribuce24:delivery`

## Dashboard with Period Totals (Distribuce24)

Use `statistics-graph` cards to display totals from Distribuce24 external statistics. These cards have a built-in period selector and can show sums directly from `distribuce24:*` statistic IDs.

Add cards to any dashboard via **Edit Dashboard > Add Card > Manual YAML** (one card per YAML block):

First add the date picker card, then the graph card — both on the same dashboard view:

```yaml
type: energy-date-selection
```

```yaml
type: statistics-graph
chart_type: bar
title: Distribuce24 – Spotřeba vs Dodávka
entities:
  - entity: distribuce24:consumption
    name: Spotřeba ze sítě
  - entity: distribuce24:delivery
    name: Dodávka do sítě
stat_types:
  - change
energy_date_selection: true
```

The `energy_date_selection: true` flag makes the graph respond to the date picker above.

### Showing a single total number

To show just a number (no graph), use the `statistic` card with a fixed period:

```yaml
type: statistic
entity: distribuce24:consumption
name: Spotřeba ze sítě
period:
  calendar:
    period: month
stat_type: change
```

> **Note:** The `statistic` card does NOT respond to `energy-date-selection` — it uses its own fixed period.

### Stat types

| `stat_types` value | Shows |
|---|---|
| `change` | **kWh consumed/delivered** in the period |
| `sum` | Cumulative total |
| `mean` | Average value |
| `min` / `max` | Min / max value |

## Data Profiles

| Profile | Czech Name | Description |
|---|---|---|
| ICC1 | Spotřeba ze sítě | Grid consumption (power drawn from grid) |
| ISC1 | Dodávka do sítě | Grid delivery (power exported to grid) |

## Clearing Statistics (reimport from scratch)

To delete existing Distribuce24 statistics from Home Assistant, open your HA in a browser, press **F12** to open the developer console, and run:

```javascript
// Authenticate first
const ws = new WebSocket(location.origin.replace('http', 'ws') + '/api/websocket');
ws.onmessage = (e) => {
    const msg = JSON.parse(e.data);
    console.log(msg);
    if (msg.type === 'auth_required') {
        ws.send(JSON.stringify({
            type: 'auth',
            access_token: JSON.parse(localStorage.hassTokens).access_token
        }));
    }
    if (msg.type === 'auth_ok') {
        // Clear statistics after successful auth
        ws.send(JSON.stringify({
            id: 1,
            type: 'recorder/clear_statistics',
            statistic_ids: ['distribuce24:consumption', 'distribuce24:delivery']
        }));
    }
};
```

Then reimport from scratch:

```bash
python3 distribuce24_fetcher.py --from 2025-01-01 --to 2026-04-18
# Copy CSV to HA and run the import action
```

## Troubleshooting

| Problem | Solution |
|---|---|
| No data returned | Data is available D-2; check if the target date has data on the Distribuce24 portal |
| Auth error | Verify credentials in `.env` |
| Empty CSV | Check that the API returned data — inspect distribuce24_data.json |
| Cron not running | Check `crontab -l`, verify log output |
| Import overlap error | Clear statistics first (see above), then reimport |
| DST / NonExistentTimeError | The script converts UTC to local time, so DST gaps are handled automatically |
