# intelligent-athlete-data-platform
Intelligent data platform for data quality analysis, anomaly detection, and athlete performance insights using heterogeneous and time-series data.

This is a bachelor thesis project, using a personal Garmin export as its case study. The export is personal health data and is not included in this repository.

**Status:** source-data reconnaissance is complete, the Bronze layer is complete, the Silver layer is built and verified, and the Gold layer is designed.

## Setup

Developed with Python 3.14. PySpark and Delta Lake also need Java 17.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Code layout

```text
src/
├── bronze/   the pipeline's Bronze layer: raw export to Delta tables
├── silver/   the pipeline's Silver layer: cleaned tables built from Bronze
└── recon/    finished investigations behind docs/recon.md, kept to reproduce its results
```

Place the export at `data/raw/GarminExport.zip`, then run scripts from the repository root, for example `.venv/bin/python src/bronze/extract_files.py`.

### Bronze

| Script | Purpose | Output |
|---|---|---|
| `src/spark_session.py` | Starts the local Spark session with Delta Lake, shared by all layers | Imported by other scripts |
| `src/bronze/extract_files.py` | Extracts the export, including nested ZIPs, into `data/raw/<extension>/` | Raw files by type |
| `src/bronze/fit_to_rows.py` | Turns one FIT file into Bronze rows per table, with lineage columns | Used by `load_bronze.py` |
| `src/bronze/json_to_rows.py` | Turns one JSON file into Bronze rows for its table, with lineage columns | Used by `load_bronze.py` |
| `src/bronze/load_bronze.py` | Loads one export (FIT and JSON) into Delta tables, skips exports already loaded, and logs each load | `data/bronze/<table>/` |
| `src/bronze/verify_bronze.py` | Checks that the row key is unique in every Bronze table | Printed report |

### Silver

| Script | Purpose | Output |
|---|---|---|
| `src/silver/time_model.py` | Calculates each day's offset from UTC, adds local time to readings, and rebuilds shortened monitoring times | Used by `build_silver.py` |
| `src/silver/duplicates.py` | Numbers the copies of a reading so that the one from the latest file is kept, marks copies whose values differ from the kept one, and labels what each monitoring row measures | Used by `build_silver.py` |
| `src/silver/activities.py` | Adds UTC and local time to activities, converts their units to those of the FIT files, attaches each one's FIT session by start time, and links laps and records to their activity | Used by `build_silver.py` |
| `src/silver/sleep.py` | Splits the sleep records into nights and naps, and adds each one's offset and local time | Used by `build_silver.py` |
| `src/silver/missing_values.py` | Empties values that are not measurements: heart rate 0, and the stress and respiration codes, which are kept as a status | Used by `build_silver.py` |
| `src/silver/impossible_values.py` | Defines the limits for values that cannot be real (heart rate, speed on foot) and empties those values | Used by `build_silver.py` |
| `src/silver/quality_issues.py` | Turns the rows with a problem into rows of the `quality_issues` table | Used by `build_silver.py` |
| `src/silver/build_silver.py` | Builds the Silver tables from Bronze, replacing them on every run. The 15 data tables cover activities, daily wellness, sleep, HRV, stress, respiration, monitoring and Garmin's performance estimates; `quality_issues` lists the problems found in them | `data/silver/<table>/` |
| `src/silver/quality_report.py` | Summarizes `quality_issues` by type, by table (per 100 rows), by outcome and by month | CSV files in `data/reports/` |
| `src/silver/verify_silver.py` | Checks that every Bronze row is in Silver or logged as removed, that no Silver table has duplicate keys, and that every cleaning rule was applied | Printed report |

Run the tests with `.venv/bin/python -m pytest`.

### Reconnaissance

| Script | Purpose | Output |
|---|---|---|
| `src/recon/inventory.py` | Counts raw files and records JSON structure | `data/processed/inventory/` |
| `src/recon/reconnaissance.py` | Records FIT messages, FIT fields and JSON structure | `data/processed/reconnaissance/` |
| `src/recon/profile_retained_dataset.py` | Profiles the fields of the retained FIT and JSON sources | `data/processed/profiling/` |
| `src/recon/verify_activity_coverage.py` | Compares the JSON activity list with the FIT files and finds coverage gaps | `data/processed/validation/` |
| `src/recon/verify_monitoring_timestamps.py` | Reconstructs and checks monitoring `timestamp_16` values | `data/processed/validation/` |
| `src/recon/check_sdk_message_counts.py` | Checks that Garmin's FIT SDK finds the same messages as `fitparse` | Printed counts |

## Documentation

- [Reconnaissance findings](docs/recon.md)
- [Data dictionary](docs/data_dictionary.md)
- [Bronze layer design](docs/bronze_design.md)
- [Silver layer design](docs/silver_design.md)
- [Gold layer design](docs/gold_design.md)
