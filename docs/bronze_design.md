# Bronze layer design

## Purpose

This document defines the design of the Bronze layer, which holds the raw data extracted from the Garmin export. Bronze does not modify or clean the source data.

## Scope

This design covers the Garmin export ZIP. Other sources, such as an API, are out of scope and would need their own lineage columns.

The platform runs locally for a single athlete, so Bronze has no user or athlete column.

## Decision: how FIT data is split into tables

### Problem

Every row in a table needs to have the same meaning, so that the Silver layer can query it reliably.

### Options

**Option 1: one table per FIT file type**

One row is one message, of any message type, from a FIT file of that file type.

Trade-offs:

- Messages with many fields add columns that stay empty for the other messages in the same file.
- Rows in the same table mean different things. For example, `record` messages are frequent timestamped sensor readings, while a `session` message is a short summary of the whole activity's averages and results.

**Option 2: one table per FIT message type**

One row is one message of that message type, from any FIT file. Each field of the message is a column.

Trade-offs:

- There are more tables, so combining data across message types costs more.

### Decision

Option 2.

### Reasoning

One table per message type makes the schema easier to work with in the Silver layer, because each table holds only one kind of message instead of unrelated messages mixed together.

## Decision: which data enters Bronze

Bronze loads only the retained source scope defined in `docs/data_dictionary.md`, section 2.

- **Why:** the platform has a defined scope, and loading data outside it adds tables nobody uses. Bronze filters which sources it loads, but it never changes the values it loads.
- **Trade-off:** if the scope widens later, the new sources have to be ingested again from the export ZIP. Nothing is lost, because the ZIP is kept.
- **FIT files:** extraction writes every FIT file in the export to `data/raw/fit`, including excluded file types. The Bronze load reads each file's type from its `file_id` message and loads only the retained types: `activity`, `monitoring_b`, 49 (sleep) and 68 (HRV). A file of any other type produces no rows. Its messages are not loaded either, even when they belong to a table Bronze keeps, such as `file_id` or `device_info`.

## Decision: FIT parser

Bronze parses FIT files with Garmin's official Python SDK, `garmin-fit-sdk`, rather than `fitparse`.

- **Problem:** `fitparse` 1.2.0 knows no message number above 268, and also lacks a few lower ones (13, 104, 211, 216, 229). Garmin's official FIT profile documents many of these that appear in this export, such as `sleep_assessment` (346), `hrv_value` (371) and `respiration_rate` (297). `fitparse` reports them as `unknown_*`, without field names, units or scaling.
- **Options:** keep `fitparse`; keep `fitparse` and maintain a mapping to official names by hand; or use `garmin-fit-sdk`.
- **Decision:** `garmin-fit-sdk`. It provides the official names, units and scaling directly from Garmin's profile, and the Bronze code is not written yet, so switching costs nothing extra.
- **Not changed:** the existing verification scripts keep using `fitparse`. Their results are already recorded in `docs/recon.md`.
- **Cross-check (done, 25 November 2026):** `src/recon/check_sdk_message_counts.py` decodes every FIT file with `garmin-fit-sdk` 21.221.0, using the decoder options below, and counts messages per type in the 10,777 retained files. Every count matches `fitparse`: the core counts in `docs/recon.md` (`record` 2,682,496, `session` 740, `lap` 3,942, `monitoring` 1,717,174, `stress_level` 1,458,399, `activity` 740), and every other message type, including those `fitparse` reports as `unknown_*` (for example `hrv_value` 92,056, `sleep_level` 21,190, `respiration_rate` 1,466,586). The two parsers find the same messages; the SDK adds the official names.
- **Limit of the cross-check:** equal counts do not show equal values. Some values differ by design: for messages `fitparse` does not know, it returns raw integers, while the SDK applies the profile's scale and offset. Values are checked by the Bronze verification step instead.
- **Requirement for the Bronze load:** the count check did not inspect the decoder's `errors`. The Bronze load must record decode errors per file, as a data-quality signal. Implemented: see "Decode errors".

### Decoder options

The rule for each option: after it is applied, can we still tell exactly what the device wrote? If yes, it is decoding and stays on in Bronze. If no, it is a transformation and belongs in Silver, where it is a documented decision.

| Option | Bronze | Reason |
|---|---|---|
| `apply_scale_and_offset` | on | Decoding: applies the scale and offset from Garmin's profile. |
| `convert_datetimes_to_dates` | on | Decoding: FIT seconds become datetimes. |
| `convert_types_to_strings` | on | Decoding: enum numbers become their profile names. |
| `expand_sub_fields` | on | Decoding: adds the documented meaning of a field whose meaning depends on another field. The SDK's source adds the sub-field as a new field and keeps the original. |
| `expand_components` | off | Creates new fields, some of them accumulated from earlier messages in the file, which is a calculation across rows. |
| `merge_heart_rates` | off | Copies heart rates from `hr` messages into `record` rows the device did not write them to. Afterwards, original and copied values cannot be told apart. |

The option names were confirmed against `garmin-fit-sdk` 21.221.0, the pinned version, which matches the profile version cited in `docs/data_dictionary.md`.

### Enum values are stored as text

- **Problem:** many FIT fields are enums: the device writes a code number, and the profile gives each code a name, for example `sleep_level` 3 is `deep`. `convert_types_to_strings` replaces a code with its name only when the profile defines that code, and leaves any other code as a number. The same column then holds text in some rows and numbers in others. A sample load of every 50th FIT file found this in 6 of 336 fields (for example `event.event` and `device_info.battery_status`). When all rows are in one DataFrame, Spark silently stores such a column as text. When the load writes in batches, a batch with only numbers would make the column numeric, and a later batch with text would fail.
- **Decision:** for every field whose profile type is an enum, a value the SDK left as a number is stored as text, so 38 becomes `"38"`. The column then always holds text. A purely numeric value means a code the profile does not name.
- **Why this is decoding, not transforming:** the stored text is exactly the code the device wrote.
- **Which fields count as enums:** a field counts as an enum when its profile type is listed in the profile's types. Five listed types are excluded, because they are numbers with only one or two named special values: `date_time`, `local_date_time`, `message_index`, `left_right_balance` and `left_right_balance_100`. Their values stay numbers. Sub-fields such as `garmin_product` are checked by their own type.
- **Numeric types keep their numbers:** `convert_types_to_strings` also replaces the named special values of these five types, for example `left_right_balance` 128 becomes `"right"`. For these types, a value the SDK returned as a name is turned back into its number from the profile, so 128 is stored. The column then always holds numbers, and the stored number is exactly what the device wrote. This was found in Bronze verification (see below).
- **Result:** after the change, the same sample has no field with mixed types. The full load is checked again in Bronze verification.

## FIT tables

Each table is named after the message's name in the official FIT profile. A message the profile does not define is named `unknown_<number>`, after its message number. Bronze does not give undefined messages a meaningful name, because that would be an interpretation. Silver can name them once their meaning is established with evidence.

| Table | One row is | Why it is kept |
|---|---|---|
| `session` | One `session` message | Activity summary |
| `lap` | One `lap` message | Grain between session and record |
| `record` | One `record` message | Activity time series |
| `activity` | One `activity` message | Activity-level metadata |
| `event` | One `event` message | Start, stop and pause markers. Needed to tell a pause in an activity apart from missing data. |
| `monitoring` | One `monitoring` message | Background monitoring time series |
| `stress_level` | One `stress_level` message | Stress time series |
| `respiration_rate` | One `respiration_rate` message | All-day breathing-rate time series |
| `sleep_level` | One `sleep_level` message | Sleep-stage timeline through the night. JSON sleep has only the stage totals. |
| `sleep_assessment` | One `sleep_assessment` message | Sleep scores. Also in JSON sleep; the two sources can be checked against each other. |
| `hrv_value` | One `hrv_value` message | Heart-rate variability every 5 minutes during the night. The only HRV source in scope. |
| `hrv_status_summary` | One `hrv_status_summary` message | Nightly HRV summary and baseline |
| `file_id` | One `file_id` message, so one per file | File-level metadata: creation time, device serial number, raw file type |
| `device_info` | One `device_info` message | Device, sensor and firmware provenance. A change in device or sensor can explain a shift in the data that is not a change in the athlete. |
| `timestamp_correlation` | One `timestamp_correlation` message | Raw material for the timestamp and timezone strategy. Needed as evidence before the time model is decided. |

Bronze loads only the message types in this table, even when a retained file contains others. The scope rule applies at every level: file types, message types and fields.

The same applies to fields: a field the official profile does not define is not loaded, even inside a defined message. For example, `record` messages in this export carry several such fields, which the SDK reports by field number instead of a name. Undefined fields beyond a message's official definition, such as the extra fields in `sleep_assessment` and `hrv_status_summary`, are dropped the same way.

Developer fields are not loaded either. A third-party app can add its own fields to Garmin's messages, and the SDK collects them in a nested dictionary under the key `developer_fields`. Only the app describes these fields, inside the file. Garmin's profile does not define them, so they fall under the same rule. They occur in 15 activity files.

Messages the official profile does not define are not loaded, so Bronze has no `unknown_*` tables. Their meaning cannot be established from any official source, and none is needed by the coach. If that changes, they can be ingested again from the export ZIP.

## JSON tables

Each JSON table holds one kind of record. A row is one element of the file's array of records, and everything nested inside that element stays in the same row: nested objects become struct columns and nested arrays become array columns. Flattening them is a Silver task.

| Table | Source family | One row is |
|---|---|---|
| `daily_wellness` | `daily_wellness` | One day's wellness report |
| `sleep` | `sleep` | One sleep record |
| `vo2_max` | `performance`, Activity VO2 Max | One recorded VO2 Max value |
| `max_met` | `performance`, Max MET | One recorded Max MET value |
| `fitness_age` | `performance`, fitness age | One recorded fitness-age value |
| `summarized_activities` | `summarizedActivities` | One activity |

- **Why `performance` is three tables:** it contains three record structures with different fields. One table would mix rows that mean different things, which is the same problem that led to one table per message type for FIT.
- **Hydration:** the nested `hydration` object in `daily_wellness` is not loaded, because hydration is out of scope. This removes a field. It does not change any value that is kept.
- **Performance rows:** every VO2 Max record carries an `activityId` that exists in `summarizedActivities`, so a VO2 Max row is most likely one value computed from one activity. Max MET records come in two categories, `CYCLING` and `GENERIC`, and most repeated dates hold one record of each. Fitness age has one record per date. These are inferences from the record structure, not documented by Garmin.
- **`summarizedActivities`:** the records are not at the top level of the file but in the array under the key `summarizedActivitiesExport`.
- **Data observations for Silver:** some sleep records have no `calendarDate`, and some Max MET dates have more than one record. Bronze keeps these as they are.
- **Table from file name:** the JSON files say nothing about their family inside, so each file is assigned to a table by a pattern in its name (for example `UDSFile_` for `daily_wellness`), the same patterns used in reconnaissance. A file that matches no pattern is outside the retained scope and is not loaded.
- **Empty objects are not loaded:** a field whose value is an empty object (`{}`) is left out of the row. Parquet, the file format under Delta, cannot store a struct with no fields. No value is lost, because an empty object holds none. `summarizedDiveInfo` is empty in all 748 activities, so `summarized_activities` has no such column. `allDayStress` is empty in 76 wellness records, which therefore have null in that column; both mean that no data was recorded.
- **Nested objects as structs:** PySpark turns a nested Python dictionary into a map by default, a set of key-value pairs that must all share one value type. With `spark.sql.pyspark.inferNestedDictAsStruct.enabled`, it becomes a struct instead: named fields, each with its own type, matching the JSON.
- **Checked before loading:** in every JSON table, including nested fields, no field holds values of different types, and no field is null in every record.

### JSON lineage columns

| Column | Holds | Why it is needed |
|---|---|---|
| `_source_path` | The relative path of the JSON file inside the export. | Same as for FIT. |
| `_record_index` | The position of the record in the file's array of records: 0 for the first, and so on. | JSON records have no guaranteed natural key: some have no date, and some dates repeat. Together with `_export_sha256` and `_source_path`, it identifies exactly one row. |
| `_loaded_at` | When the pipeline loaded the row, as a timestamp. | Same as for FIT. |
| `_export_sha256` | The SHA-256 hash of the uploaded export ZIP. | Same as for FIT. |

JSON tables have no `_file_type` column, because each table holds a single family and the table name already says which one.

## Lineage columns

Every FIT table gets these columns, added by the pipeline. The lineage columns for JSON tables are decided in the JSON section. They are not part of the Garmin data. Their names start with `_` so they can never clash with a Garmin field name, and so it is clear which columns the pipeline added.

| Column | Holds | Why it is needed |
|---|---|---|
| `_source_path` | The relative path of the FIT file the message came from, inside the export. | Traces a row directly to its file, and stays unique even if two files in different folders share a name. |
| `_file_type` | The FIT file type of that file, as text: `activity`, `monitoring_b`, `49` or `68`. | The same message type can come from more than one file type, and this column tells them apart. It is always text so it has the same type in every table, including for the two numeric types. |
| `_message_index` | The position of the message in its file: 0 for the first message, 1 for the next, and so on. | `timestamp_16` reconstruction depends on message order. It is also part of the row key. |
| `_loaded_at` | When the pipeline loaded the row, as a timestamp. | Identifies the pipeline run. A timestamp rather than a date keeps two runs on the same day apart. |
| `_export_sha256` | The SHA-256 hash of the uploaded export ZIP. | Identifies the export. Load time cannot do this, because loading the same ZIP twice gives two different load times, while the hash stays the same. |

### Row key

`_export_sha256` + `_source_path` + `_message_index` identifies exactly one row. All three are needed: every file has a message at index 0, and the same file can appear in more than one export.

### Loading the same export twice

Before loading, the pipeline checks whether the export's hash is already in the load log (see below). If it is, the export is skipped. Reloading an identical ZIP adds no information, and skipping it keeps the row key unique. Running the pipeline twice on the same input therefore changes nothing (the load is idempotent).

### Load log

`load_log` is a Delta table with one row per completed load.

| Column | Holds |
|---|---|
| `export_sha256` | The SHA-256 hash of the export ZIP. |
| `loaded_at` | When the load started, the same value as `_loaded_at` in the rows it wrote. |
| `files_read` | The number of FIT and JSON files the load opened. This counts every file in the export folders, including files outside the retained scope, which are opened and then produce no rows. |
| `fit_files_with_errors` | The number of retained FIT files whose decoding reported an error. See "Decode errors". |

**One load per export:** `src/bronze/load_bronze.py` loads the FIT files, then the JSON files, and writes the log row only after both are done. The export ZIP is the unit that is loaded, so one log row means the whole export is in Bronze. The cleanup after a failed load covers every FIT table, every JSON table and `decode_errors`. JSON is loaded in one write per table rather than in batches, because it is about 3,700 records.

- **Why a separate log rather than checking the data tables:** the hash appears in the data tables as soon as the first batch is written. If a load fails halfway, a check on the data tables would find the hash and skip the export from then on, leaving Bronze incomplete without any error. The log row is written only after the last batch, so it means "this load finished".
- **Name:** the table is not named `_load_log`, because Spark treats paths starting with `_` as hidden.

### Recovering from a failed load

If the export's hash is not in the load log, the export has never been fully loaded. Before loading, the pipeline therefore deletes every row with that hash from every Bronze FIT table and from `decode_errors`. These can only be rows left by a failed load. Rows from other exports are not touched.

Tested on a sample by interrupting a load after two batches and running it again: the second run deleted the 33,722 `record` rows written by the interrupted run, and the final counts matched an uninterrupted load. Without the cleanup, those rows would have been loaded twice.

### Batches

The load reads FIT files in batches of 1,000 and appends each batch to the Delta tables before reading the next. Holding all rows in memory at once (about 7.9 million messages as Python dictionaries) risks running out of memory.

- `append` adds rows and never replaces them, so a batch cannot overwrite earlier batches or earlier exports. With `mergeSchema`, a later batch can add a column that earlier batches did not have, such as cycling power fields. It cannot change a column's type, which is why enum values are stored as text.
- **Batch size:** each write splits every table into one Parquet file per processor core. Small batches would leave thousands of small files per table, which slows every later read (the small files problem). 1,000 files per batch gives about 26 batches.

### Decode errors

The SDK returns decode errors next to the messages. It stops at the first error and keeps the messages it decoded before it, so a damaged file yields its first part only.

- **Problem:** without a record of the error, a damaged file looks like complete data. In a sample of 17 activity files from this export, 12 store `session` and `activity` at the start of the file and 5 at the end, so a damaged file can have a complete summary but only part of its `record` time series.
- **Options:** (A) a `decode_errors` table with one row per error; (B) the same table, plus a count of files with errors in the load log (`fit_files_with_errors`).
- **Decision:** B. A table is only created when it has rows, so with A a load without errors leaves no trace, and "no errors" cannot be told apart from "not checked". The count records a zero explicitly.
- **`decode_errors` columns:** `error` (the error message as text), `_source_path`, `_file_type`, `_loaded_at` and `_export_sha256`. There is no `_message_index`, because an error belongs to a file. Only retained files are recorded.
- **Tested** on a copy of an activity file cut to 60% of its length, outside the export: one error row, and the messages before the cut were kept.

### Load results

The first full FIT load (3 December 2026) read all 25,148 FIT files in 11 minutes and loaded the 10,777 retained files with no decode errors. Every table count that can be compared with `docs/recon.md` matches exactly: `record` 2,682,496, `monitoring` 1,717,174, `respiration_rate` 1,466,586, `stress_level` 1,458,399, `hrv_value` 92,056, `sleep_level` 21,190, `lap` 3,942, `session` 740, `activity` 740, `file_id` 10,777, `sleep_assessment` 1,025, `hrv_status_summary` 1,019. The counts for `device_info` (225,320), `event` (236,033) and `timestamp_correlation` (13,482) are not recorded elsewhere and are checked in Bronze verification.

The first full load of the whole export (4 December 2026) read 25,320 files (25,148 FIT and 172 JSON) in 11 minutes, with no FIT decode errors. Every FIT table count is identical to the 3 December load. The JSON table counts match the record counts found in reconnaissance: `daily_wellness` 1,106, `sleep` 1,003, `summarized_activities` 748, `max_met` 429, `fitness_age` 358 and `vo2_max` 32.

### Loading a newer export

A newer export does not replace an older one: all exports are kept. A newer Garmin export is not guaranteed to contain everything an older one did. Part of an export can be missing, as happened with an earlier export of this dataset. An activity deleted in Garmin Connect would also be expected to be missing from later exports, although this has not been tested. Deleting an older export could therefore lose data permanently, while keeping it costs only disk space.

Successive exports overlap, so the same data can appear more than once in Bronze. Removing duplicates across exports is a Silver task.

## Verification

The full load of the export was verified on 4 December 2026. The checks were run again after the fix below, on the reloaded data, with the same results.

| Check | Method | Result |
|---|---|---|
| No FIT messages lost or duplicated | Count every message type in the retained files with `src/recon/check_sdk_message_counts.py`, which decodes the files without the Bronze row building, filters, Spark or Delta, and compare with each Bronze FIT table. These SDK counts matched `fitparse` for every message type on 25 November. | All 15 FIT tables match exactly. |
| No JSON records lost or duplicated | Compare each JSON table with the record counts from reconnaissance. | All 6 JSON tables match exactly. |
| Row key unique | `src/bronze/verify_bronze.py`: in every table, the number of rows equals the number of distinct keys (`_export_sha256`, `_source_path`, and `_message_index` for FIT or `_record_index` for JSON). | All 21 tables: no duplicate keys. |
| Loading the same export again changes nothing | Run `src/bronze/load_bronze.py` a second time. | The export is recognised as loaded and skipped. |
| Interrupted load leaves no partial data | Interrupt a sample load after two batches, then run it again (3 December). | The rows of the interrupted run were deleted and the final counts matched an uninterrupted load. |
| No column mixes types | Decode every retained FIT file and record the Python type of each field's values. JSON fields were checked the same way before loading. | First run: 1 of 477 FIT fields mixed. `record.left_right_balance` held numbers and, in 110 rows, the name `"right"` for the value 128, and Spark had silently stored the column as text. Fixed by turning names of numeric types back into numbers (see "Enum values are stored as text"), then reloaded. Second run: 0 of 477; the column is numeric again, with the same 43,189 values. |
| Decode errors are recorded | Load a truncated copy of an activity file (3 December). | One `decode_errors` row; the messages before the damage were kept. |

**Not verified:** values. The checks above show that every message and record arrived exactly once, not that each value equals what the device wrote. The parser cross-check compared counts only. Comparing values for a few files with an independent decoder, such as Garmin's FitCSVTool, is parked as a possible later check.

**`files_read` in the load log** counts every file opened, including files outside the retained scope (25,320 for this export), not the files that produced rows (10,777 FIT and 42 JSON). This is documented rather than changed: the number of loaded FIT files can be read from `file_id`, which has one row per loaded file.
