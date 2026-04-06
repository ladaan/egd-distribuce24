# Distribuce24 — Data Fetcher

Fetch data from https://www.egd.cz/distribuce24 and store to CSV and JSON file. Then import it to Home Assistant.

## Architecture

```
┌─────────────┐   cron (daily)   ┌──────────────────────┐
│ Distribuce24 │ ◄──────────────  │ distribuce24_fetcher │
│     API      │   fetch D-2     │       .py            │
└─────────────┘                  └──────┬───────────────┘
                                        │
                              ┌─────────┴─────────┐
                              ▼                   ▼
                     distribuce24_        distribuce24_
                     _import.csv          _data.json
                     (hourly, for HA)     (15-min backup)
```

## Prerequisites

- Python 3.x with `requests` (`pip install requests`)
- Distribuce24 API credentials (client_id, client_secret, EAN code)

## Setup

### 1. Configure credentials

```bash
cp config.ini.example config.ini
# Edit config.ini with your Distribuce24 credentials
```

### 2. Run the script

```bash
python3 distribuce24_fetcher.py
```

### 3. Set up cron (optional)

Data becomes available ~40 hours after the measurement day (D-2).

```bash
crontab -e
```

```cron
0 6 * * * cd /path/to/egd && /usr/bin/python3 distribuce24_fetcher.py >> /var/log/distribuce24.log 2>&1
```

## Output Files

### `distribuce24_import.csv`

Hourly-aggregated CSV for the [Import Statistics](https://github.com/klausj1/homeassistant-statistics) HA plugin. Uses `state/sum` columns with cumulative values.

| Column | Description |
|---|---|
| `statistic_id` | `distribuce24:consumption` or `distribuce24:delivery` |
| `start` | Hourly timestamp (`YYYY-MM-DD HH:MM`) |
| `unit` | `kWh` |
| `state` | Cumulative meter reading (running total) |
| `sum` | Cumulative total since first record |

Example:
```csv
statistic_id,start,unit,state,sum
distribuce24:consumption,2026-04-04 00:00,kWh,0.45,0.45
distribuce24:consumption,2026-04-04 01:00,kWh,0.82,0.82
distribuce24:delivery,2026-04-04 00:00,kWh,0.0,0.0
distribuce24:delivery,2026-04-04 01:00,kWh,0.12,0.12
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

1. Set up cron to run the fetcher and copy the CSV to HA's `/config/` directory daily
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

## Troubleshooting

| Problem | Solution |
|---|---|
| No data returned | Data is available D-2; check if the target date has data on the Distribuce24 portal |
| Auth error | Verify client_id and client_secret in config.ini |
| Empty CSV | Check that the API returned data — inspect distribuce24_data.json |
| Cron not running | Check `crontab -l`, verify log output |
