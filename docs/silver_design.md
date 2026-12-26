# Silver layer design

## Purpose

This document defines the design of the Silver layer, which turns the Bronze tables into checked, standardized data. Silver is where decisions about the data are made: how time is stored, which copy of a duplicated record is kept, how missing values are marked, and how sources are linked. Bronze stays unchanged, so every Silver decision can be revisited and Silver rebuilt.

The figures below come from the Bronze tables of the November 2026 export, loaded on 4 December 2026 (see `docs/bronze_design.md`).

## Decision: how time is stored

### Problem

The data must be put in order, compared across sources and grouped by day. FIT times are UTC moments, while the JSON wellness and sleep data is organized by `calendarDate`, which is a local day, not a moment.

### Facts

The athlete's data was not recorded in one timezone. Across the 748 activities in `summarizedActivities`:

| Fact | Value |
|---|---:|
| Different `timeZoneId` values | 9 |
| Activities outside the most common timezone | 167 |
| Offsets from UTC | −6 to +4 hours |

The home timezone itself changes its offset for summer time.

### Options

- **Local time only.** Simple, and matches how the athlete thinks about time. But after travel, two moments hours apart can show the same local time, and when clocks go back, the same local hour happens twice. Ordering, durations, linking and duplicate detection would all be unreliable.
- **UTC plus offset; local time computed when needed.** Correct, but every step that needs local time repeats the same conversion.
- **UTC plus offset plus local time, computed once in Silver.**

The offset must be the one in force where the event happened. The computer's current timezone is not enough: a workout recorded abroad would be shown hours off.

### Decision

Silver stores the **UTC moment as the main time**, plus the **offset** in force at that moment, plus the **local time** and **local date** computed from them.

### Reasoning

UTC keeps ordering, durations, linking and duplicate detection correct across travel and summer-time changes. Computing local time once, in one place, gives every later step the same answer. The local date is needed to join events with the daily JSON data, whose `calendarDate` is a local date. The athlete never sees UTC: the coach and daily summaries use local time.

## Decision: where the offset comes from

### Activities

The offset comes from `summarizedActivities`, as `startTimeLocal` minus `startTimeGmt`. It is available for all 748 activities, including those with no FIT file.

The FIT `activity.local_timestamp` gives a valid offset for 691 of the 740 FIT activities. Comparing the two sources would be a cross-source quality check; it is not part of the time model and is parked as a candidate check.

### All other data

Monitoring, stress, respiration, sleep and HRV are not activities. Their offset comes from `daily_wellness`, as `wellnessStartTimeLocal` minus `wellnessStartTimeGmt`, one offset per day.

- **Assigning a reading to a day:** a reading belongs to the wellness day whose UTC window, from `wellnessStartTimeGmt` to `wellnessEndTimeGmt`, contains the reading's UTC time. Matching on the UTC window avoids needing the local date before the offset is known.
- **Other sources considered:** `timestamp_correlation` exists only in HRV files and 493 activity files, and in no monitoring or sleep file. Every monitoring file contains a `monitoring_info` message with its own local timestamp, but Bronze does not load that message, so using it would mean widening Bronze and reloading.
- **Trade-off accepted:** a single offset per day is wrong for part of a day on which the offset changes: travel days and the two summer-time switches each year. Durations are unaffected, because they come from UTC times. Only the day a few hours of readings are assigned to can be wrong, on a few days a year. The coach reasons mainly about amounts and quality (how much was slept, how much was trained), not exact clock times, so this error is accepted to keep Silver simple.
- **A reading in no window:** its offset, local time and local date stay null, and the problem is logged in the quality table (`no_offset`).
- **A reading in two windows:** it is assigned to the earlier day, and the overlap is logged in the quality table.
- **Days without times:** 76 of the 1,106 wellness days have none of the three time fields. Their offset stays null, and no reading can be assigned to them.

### Reconstructed times

`monitoring` rows whose time Silver rebuilds from `timestamp_16` are marked in a `time_source` column: `device` for a full timestamp written by the watch, `reconstructed` for a time calculated in Silver.

## Decision: duplicates

### Across exports

When the same record appears in more than one export, Silver keeps the copy from the **newest export**. A newer export is a deliberate upload, so its version is taken as the more current one.

The same record is recognized by what it describes, such as its date, activity ID or timestamp, not by its file path. Some JSON file names contain date ranges that change between exports.

### Within one export

Bronze's row key cannot detect these, because the same event in two files has two different keys. Counted in the current export:

| Table | Rows | Extra copies of the same moment |
|---|---:|---:|
| `daily_wellness`, by date | 1,106 | 0 |
| `sleep`, by date | 989 dated | 0 |
| Activities, by ID or start time | 748 / 740 | 0, and no two activities overlap in time |
| `stress_level`, by time | 1,458,399 | 1 |
| `respiration_rate`, by time | 1,466,586 | 2 |
| `hrv_value`, by time | 92,056 | 1,785, all fully identical |
| `monitoring`, rows with a full timestamp | 388,560 | 52,127 |

In `monitoring`, after removing fully identical copies, 356,554 rows remain. Of those, about 14,000 share a time with another row of a different `activity_type`, and 6,227 share both the time and the activity type but differ in value.

**Rules:**

1. **Fully identical copies:** one is kept.
2. **Same time, different `activity_type`:** both are kept. In monitoring, the watch writes one row per movement type (`walking`, `running`, `generic`) at the same moment, each holding its own totals. These are separate tallies, not copies.
3. **Same time and type, different values:** the copy from the file written later is kept, and each conflict is logged in the quality table. "Written later" means the later `file_id.time_created`, joined through `_source_path`. If two files have the same `time_created`, the one with the larger `_source_path` is kept, so every rebuild makes the same choice.

The rules apply to monitoring rows with reconstructed `timestamp_16` times as well, once Silver has rebuilt those times.

**Added while building (18 December 2026):**

- **Monitoring rows are compared by kind.** 1,692,181 of the 1,717,174 monitoring rows have no `activity_type`, and a row usually holds one kind of measurement and leaves the other fields empty. Compared by time and activity type only, a heart rate and an ascent at the same second would count as copies, and 447,816 rows would be dropped. Silver therefore adds a `kind` column naming the fields that are filled in, such as `heart_rate` or `ascent+descent`, and treats rows as copies only when the time, activity type and kind are all equal. This drops 40,718 rows.
- **Empty monitoring rows are dropped.** 28,314 rows hold a timestamp but none of the measurement fields. They are used to rebuild the times of the rows around them, and then removed.
- **Third tie rule.** In about 420 cases, rows of the same time and kind but with different values come from the same file, so neither the file date nor the path can decide. The row with the larger `_message_index` is kept, so every rebuild makes the same choice. 415 of the rows dropped this way hold an ascent or descent, nearly always written directly next to the kept one and not consistently smaller or larger. They may be separate measurements within one second; the source does not document this, and the loss is accepted.

| Silver table | Bronze rows | Silver rows |
|---|---:|---:|
| `stress` | 1,458,399 | 1,458,398 |
| `respiration` | 1,466,586 | 1,466,584 |
| `hrv_values` | 92,056 | 90,271 |
| `sleep_levels` | 21,190 | 20,769 |
| `monitoring` | 1,717,174 | 1,669,140 |

## Decision: missing values

Silver **never fills gaps**. A missing value stays null, and the reason is logged in the quality table (see "Decision: data-quality results"). The tables themselves have no reason columns.

- **Why:** every value in Silver is then a measured value, which matters for a thesis about data quality. A filled value cannot later be told apart from a real one, the same reason heart-rate merging is off in Bronze.
- **Where filling happens:** in Gold, where each use can choose and document its own method.
- **Earlier decisions applied here:** heart rate 0 means a missed reading and becomes null with a reason. Stress values −1, −2 and 0 mean no valid reading and are stored as a status, not as a stress level.

**Added while building (18 December 2026):** the status is the column `stress_status` in `stress`. The meanings of −1 and −2 are taken by analogy with `hsa_stress_data` and are not confirmed for this message (see `docs/data_dictionary.md`).

| `stress_level_value` in Bronze | `stress_status` | Readings |
|---|---|---:|
| 1 to 100 | `valid` | 1,154,936 |
| −2 | `excess_motion` | 168,045 |
| −1 | `off_wrist` | 132,698 |
| 0 | `no_reading` | 2,719 |

In `monitoring`, 4,505 heart rates of 0 became null.

**Added while building (22 December 2026):** respiration has the same kind of codes as stress, and here Garmin's official profile documents them for the message itself (see `docs/data_dictionary.md`). They are handled the same way: the value becomes null and the column `respiration_status` keeps the reason. `-3`, documented as invalid, does not occur in this export but is covered for later exports.

| `respiration_rate` in Bronze | `respiration_status` | Readings |
|---|---|---:|
| above 0 | `valid` | 1,170,431 |
| −1 | `off_wrist` | 218,874 |
| −2 | `large_motion` | 50,642 |
| 0 | `no_reading` | 26,637 |
| −3 | `invalid` | 0 |

## Decision: impossible values

Decided and built on 22 December 2026.

A value that cannot be a real measurement becomes null and is logged as `impossible_value` with the action `set_null`, with its original value. Only physical limits are used, not limits for what is unusual for this athlete: an unusual value can be real, and judging it belongs to fault detection, not to Silver.

| Rule | Limit | Applies to | Source | Values found |
|---|---|---|---|---:|
| Heart rate | outside 25–250 bpm | `monitoring`, `activity_records` | the physiologically plausible range used to clean wearable heart-rate data by Anmella et al. (2023), *JMIR mHealth and uHealth* 11:e45405, doi:10.2196/45405 | 0 |
| Speed on foot | above 13 m/s, for running, treadmill running, walking and hiking | `enhanced_speed` and `speed` in `activity_records` | the fastest measured human sprint, about 12.3–12.4 m/s (Bolt, 100 m, Berlin 2009; Čoh et al. 2018, *Kinesiology*), with a margin of about 5% | 37 |

- **Heart rate:** the lowest values in this export are 30 in monitoring and 29 in records, so nothing is outside the range. A stricter lower limit of 30 was considered and rejected: values just under 30 are possible for a resting athlete, and no source supports it.
- **Speed on foot:** all 37 values, from 13.4 to 22.4 m/s, come from one running activity, whose session summary does not show them. They are most likely GPS errors in the records. The fastest foot speed left is 12.7 m/s.
- **Why rules that find nothing are kept:** they protect later exports, and fault detection will check whether injected faults are caught.
- **No limits** for power, temperature, altitude, cycling speed or respiration during exercise. Their highest values (1,100 W, 45 °C on the device, 30.5 m/s on a mountain bike, 55 breaths per minute) are high but possible, or have no clear physical limit.

## Decision: what an activity is

`summarizedActivities` is the **master list of activities**: 748 activities. FIT details are attached to the 740 that have a FIT file.

- **Link:** exact start time first, `beginTimestamp` against `session.start_time`, which matches 739 of 740 FIT activities. A tolerance of 60 seconds is used only for activities still unmatched, and each FIT file is linked to at most one activity. With this rule, all 740 FIT activities are linked, including one that starts 13 seconds apart. Because no two activities overlap in time, a 60-second window cannot link a FIT file to the wrong activity.
- **Activities without FIT:** 8 activities have no FIT file. Seven, in March 2025, have no manufacturer and fall on the days of the 7 GPX files in the export; they are full indoor-length sessions of 85 to 105 minutes. The athlete believes they were manually imported from an indoor-training app, which fits the evidence but is not confirmed. The eighth is a July 2026 road ride recorded on the Edge head unit, whose FIT file is missing for an unknown reason.
- **Why this list:** all 8 are real workouts. With FIT as the master list they would disappear, and training load on those days would be too low. It also matches the time decision, which takes activity offsets from `summarizedActivities`.

**Added while building (21 December 2026):**

- **One link rule instead of two.** An activity is linked to the session that starts at most 60 seconds from it. On this export the result is the same as exact match first and tolerance second: 740 sessions, each linked to a different activity, 739 at the same second and one 13 seconds apart.
- **Session columns** are attached with the prefix `fit_`, because both sources have columns with the same name. `fit__source_path` is the linked FIT file.
- **Laps and records** are linked to their activity through the FIT file and get its `activityId` and offset. All 3,942 laps and 2,682,496 records are linked. 60 FIT activities have no lap messages. No file has two laps or two records at the same time, so there are no copies to remove.
- **Heart rate 0** in 23 records becomes null and is logged, as in `monitoring`.
- **Activities without FIT** are logged as `no_fit_file` with the action `kept_without_fit`.
- **Hydration** is out of scope, so `waterEstimated` and `waterConsumed` are dropped.
- **One set of units.** The JSON columns use other units than the FIT session, so Silver converts them to the FIT units: distances, elevations and pool length divided by 100 (metres), durations and zone times by 1,000 (seconds), speeds, stride length and vertical oscillation by 0.1, and calories by 4.19 (kilocalories). The factors were found by comparing both sources, not taken from Garmin documentation. After conversion, the typical ratio between the two sources is 1 for every pair compared. For distance, durations, speeds, stride length and calories, it is 1 in nearly all activities; for elevation, some activities still differ, which is a disagreement between the sources and not a unit problem.
- **Not converted:** `maxVerticalSpeed`, `avgVerticalSpeed` and `caloriesConsumed` have no FIT column to compare with, so they keep their original units.

## Decision: sleep

Sleep data comes at three grains and becomes three tables: nights, sleep-stage intervals and naps.

### Nights

The JSON `sleep` file is the source of nights: one row per dated night, including its `sleepScores`.

The FIT `sleep_assessment` message is **not used**. Counted in the current export:

| Fact | Value |
|---|---:|
| `sleep_assessment` rows | 1,025, exactly one per sleep file |
| Timestamp in `sleep_assessment` | none |
| Distinct nights the sleep files cover (by UTC end date) | 989 |
| Dates with more than one sleep file | 22 (36 extra files) |
| Pairs of sleep files with overlapping sleep windows | 55 |
| JSON nights with `sleepScores` | 989 |

The assessment is one per file, not one per night, and can only be placed in time through the `sleep_level` rows of its file. Its fields are almost the same scores that JSON `sleepScores` already holds for every dated night. Keeping it would need duplicate removal and linking for values the night already has.

**General rule:** when FIT and JSON describe the same thing at the same grain, Silver uses one as the main source and keeps the second only where it adds something: items the first does not cover, or fields and finer detail the first lacks. This is why activities keep both sources and sleep nights do not. Disagreements between the two sources remain candidate quality checks.

### Undated sleep records

14 of the 1,003 JSON sleep records have no `calendarDate`:

- **11** hold no date, no times and no sleep values, only a `retro` flag of unknown meaning. They are placeholders: left out of Silver and logged in the quality table.
- **3** hold no night, but one nap each. They are left out of `sleep_nights`, and their naps go to `sleep_naps`.

### Naps

The JSON sleep records contain 60 naps in their `napList`: 57 inside 54 dated nights and 3 in undated records. A nap has only four fields (duration, GMT start, GMT end, calendar date), and one night can hold several naps, so naps are a separate grain and a separate table. Each nap gets the same time model as other readings: UTC moment plus the offset of the wellness day it falls in.

### Sleep-stage intervals

`sleep_level` becomes `sleep_levels`, one row per interval. Because some nights were recorded in more than one sleep file, the duplicate rules apply to it as well.

**Added while building (21 December 2026):**

- **Offset by date.** Nights and naps carry their own `calendarDate`, so their offset is taken from the wellness day with that date instead of from the UTC window. Both ways give the same day for all 989 nights and 60 naps, and every record has an offset.
- **Time of a night:** `time_utc` is the wake-up time, because its local date equals `calendarDate` for every night. The start is kept in `sleep_start_utc`.
- **Nights without REM.** `remSleepSeconds` is empty for 13 nights. The other stages of those nights add up to the whole night to within a minute, and the export never holds a 0 for REM, so the empty value probably means that no REM sleep was measured. This is an inference, so the value stays null and is logged as `not_recorded`.

## Decision: HRV summaries and performance tables

Decided and built on 21 December 2026.

- **HRV summaries** have a UTC timestamp and follow the same steps as the other readings. All 1,019 are kept. 26 local dates have more than one summary, usually hours apart; they are separate records and not copies, so choosing one per night is left to Gold. `last_night_average` is empty in 35 summaries, logged as `not_recorded`.
- **VO2 Max, Max MET and fitness age** are Garmin estimates that belong to a date. They get a `date_local` but no offset or UTC time.
- **What counts as a copy:** the same `activityId` in `vo2_max`; the same date, `updateTimestamp` and category in `max_met`; the same date in `fitness_age`. Copies appear only across export files. JSON files have no creation time, so the copy with the larger `_source_path` is kept. All 4 copies found are identical to the kept row.
- **Several Max MET estimates per date** are kept when their `updateTimestamp` differs.

| Silver table | Bronze rows | Silver rows |
|---|---:|---:|
| `hrv_summaries` | 1,019 | 1,019 |
| `vo2_max` | 32 | 31 |
| `max_met` | 429 | 426 |
| `fitness_age` | 358 | 358 |

## Decision: Silver tables

Silver keeps each source at its own grain. It cleans, standardizes, checks and links rows, but does not aggregate, combine different subjects into one table, fill values or compute features; those belong in Gold. Two sources are merged only when they describe the same thing at the same grain.

| Table | One row = | From Bronze |
|---|---|---|
| `activities` | one activity | `summarized_activities`, with `session` attached by start time |
| `activity_laps` | one lap | `lap`, linked to its activity |
| `activity_records` | one sample during an activity | `record`, linked to its activity |
| `monitoring` | one reading at one moment for one `activity_type` | `monitoring` |
| `stress` | one stress reading | `stress_level` |
| `respiration` | one respiration reading | `respiration_rate` |
| `sleep_nights` | one night | `sleep` (dated records) |
| `sleep_levels` | one sleep-stage interval | `sleep_level` |
| `sleep_naps` | one nap | `napList` inside `sleep` |
| `hrv_values` | one HRV reading | `hrv_value` |
| `hrv_summaries` | one HRV summary, sometimes several per night | `hrv_status_summary` |
| `daily_wellness` | one day | `daily_wellness` |
| `vo2_max` | one estimate for one activity | `vo2_max` |
| `max_met` | one estimate per date, update time and category | `max_met` |
| `fitness_age` | one estimate per date | `fitness_age` |
| `quality_issues` | one problem found in one field of one source row | written by the Silver build |

**Used while building, not copied:** `file_id`, for choosing the copy from the file written later.

**Not used:** `device_info` (its only use, device priority, is parked), `event`, `activity` (its `local_timestamp` is only needed for the parked offset cross-check), `timestamp_correlation` (not needed for the time model) and `sleep_assessment` (see "Decision: sleep").

Stress and respiration are not merged into `monitoring`: they are readings at their own times, and merging them would create a table at no single grain, mostly null.

## Decision: data-quality results

Every problem Silver finds is logged as one row in `quality_issues`. This is the input for the data-quality report and for RQ1 (which problems occur, and how often). A separate table is used because a dropped copy no longer exists in any Silver table, and because the report can then count problems in one place instead of searching every table.

| Column | Meaning |
|---|---|
| `table_name` | Silver table the problem belongs to |
| `source_path`, `source_index` | the Bronze row: `_source_path` and `_message_index` or `_record_index` |
| `column_name` | field with the problem |
| `issue_type` | from a fixed list, for example `missed_reading`, `no_valid_reading`, `not_recorded`, `duplicate_identical`, `duplicate_conflict`, `impossible_value`, `no_offset`, `offset_overlap`, `placeholder_record` |
| `action` | what Silver did, from a fixed list, for example `set_null`, `dropped`, `kept_later_file`, `stored_as_status`, `assigned_earlier_day` |
| `original_value` | the value as it was in Bronze, stored as text |
| `event_time_utc` | the UTC time of the source row, so problems can be counted over time |
| `export_sha256` | the export the row came from |

The fixed lists are completed while building; every value added is documented here.

**Added while building (20 December 2026):**

- **Problems with a whole row.** For dropped copies, empty rows and readings that fit two days, `column_name` and `original_value` are null, because the problem is not in one field. The original row can be found in Bronze through `source_path` and `source_index`.
- **New type `empty_record`:** a monitoring row with a time but no measurement.
- **Identical or conflicting copies.** A dropped copy is compared with the kept one on its measurement fields. If they are equal, it is logged as `duplicate_identical` and no information is lost; otherwise it is logged as `duplicate_conflict`.
- **Days without times** are logged as `not_recorded`, not as `no_offset`: the export has no times for them, while `no_offset` means that a reading falls outside every day. Their `event_time_utc` is null.
- **New type `no_fit_file` (21 December 2026)**, with the action `kept_without_fit`: an activity that has no FIT file.
- **Order of the checks.** Overlapping days are logged for every reading, before copies are removed. Missing values and missing offsets are logged for the kept rows only.

Problems logged for all 15 data tables (22 December 2026):

| `issue_type` | `action` | Rows |
|---|---|---:|
| `no_valid_reading` | `stored_as_status` | 599,615 |
| `empty_record` | `dropped` | 28,314 |
| `duplicate_identical` | `dropped` | 13,519 |
| `duplicate_conflict` | `kept_later_file` | 8,414 |
| `missed_reading` | `set_null` | 4,528 |
| `offset_overlap` | `assigned_earlier_day` | 1,030 |
| `not_recorded` | `set_null` | 124 |
| `no_offset` | `set_null` | 17 |
| `impossible_value` | `set_null` | 37 |
| `placeholder_record` | `dropped` | 11 |
| `no_fit_file` | `kept_without_fit` | 8 |
| **Total** | | **655,617** |

## Verification

Run on 22 December 2026 with `src/silver/verify_silver.py`, after a full build. All checks passed.

- **Every Bronze row is accounted for.** For each of the 14 Silver tables built from one Bronze table, the Bronze rows equal the Silver rows plus the rows logged in `quality_issues` as removed (action `dropped` or `kept_later_file`). The one exception is explained: the 3 undated sleep records that hold only naps are not nights and are not removed, because their naps are in `sleep_naps`.
- **Naps:** the 60 naps inside the Bronze `napList`s equal the 60 rows of `sleep_naps`.
- **No duplicates left:** no Silver table has two rows with the same key (for example `activityId`, or `time_utc`, `activity_type` and `kind` in `monitoring`).
- **Every cleaning rule was applied:** no heart rate of 0, no heart rate outside 25–250 bpm, no foot speed above 13 m/s, and no stress or respiration code is left in Silver.

| Silver table | Bronze rows | Silver rows | Logged as removed |
|---|---:|---:|---:|
| `activities` | 748 | 748 | 0 |
| `activity_laps` | 3,942 | 3,942 | 0 |
| `activity_records` | 2,682,496 | 2,682,496 | 0 |
| `daily_wellness` | 1,106 | 1,106 | 0 |
| `sleep_nights` | 1,003 | 989 | 11, plus 3 records holding only naps |
| `stress` | 1,458,399 | 1,458,398 | 1 |
| `respiration` | 1,466,586 | 1,466,584 | 2 |
| `hrv_values` | 92,056 | 90,271 | 1,785 |
| `sleep_levels` | 21,190 | 20,769 | 421 |
| `hrv_summaries` | 1,019 | 1,019 | 0 |
| `monitoring` | 1,717,174 | 1,669,140 | 48,034 |
| `vo2_max` | 32 | 31 | 1 |
| `max_met` | 429 | 426 | 3 |
| `fitness_age` | 358 | 358 | 0 |

## Data-quality report

Produced on 26 December 2026 with `src/silver/quality_report.py`, which summarizes `quality_issues` into four tables written as CSV files to `data/reports/` (local, not in the repository). This section answers RQ1 for this export: which problems occur, how often, and what Silver did about them. Monthly counts are part of the report but are not published here, because they show when the device was worn; they are analysed in the thesis.

### Where the problems come from

| Source | Issue types | Issues | Share |
|---|---|---:|---:|
| Device | `no_valid_reading`, `empty_record`, `missed_reading`, `impossible_value` | 632,494 | 96.5% |
| Export | `duplicate_identical`, `duplicate_conflict`, `placeholder_record`, `no_fit_file` | 21,952 | 3.3% |
| Time model | `offset_overlap`, `no_offset` | 1,047 | 0.2% |
| Missing in the source | `not_recorded` | 124 | 0.02% |
| **Total** | | **655,617** | |

Device-side gaps dominate: the stress and respiration codes alone are 599,615 issues, 91.5% of all. They mark readings the device could not take (off wrist, too much motion), so they make the data incomplete rather than wrong, provided they are read as codes and not as values.

### How heavily each table is affected

Issues per 100 Bronze rows (a row can carry more than one issue):

| Table | Issues | Bronze rows | Per 100 rows |
|---|---:|---:|---:|
| `stress` | 303,837 | 1,458,399 | 20.83 |
| `respiration` | 296,529 | 1,466,586 | 20.22 |
| `daily_wellness` | 76 | 1,106 | 6.87 |
| `hrv_summaries` | 35 | 1,019 | 3.43 |
| `vo2_max` | 1 | 32 | 3.13 |
| `monitoring` | 52,834 | 1,717,174 | 3.08 |
| `sleep_nights` | 24 | 1,003 | 2.39 |
| `sleep_levels` | 422 | 21,190 | 1.99 |
| `hrv_values` | 1,788 | 92,056 | 1.94 |
| `activities` | 8 | 748 | 1.07 |
| `max_met` | 3 | 429 | 0.70 |
| `activity_records` | 60 | 2,682,496 | 0.00 |

The ranking by share matches the ranking by count at the top: stress and respiration are the most affected both in absolute numbers and relative to their size. Activity data is the cleanest.

### What Silver did

| Outcome | Actions | Issues |
|---|---|---:|
| Kept as a status | `stored_as_status` | 599,615 |
| Row removed | `dropped`, `kept_later_file` | 50,258 |
| Value emptied | `set_null` | 4,706 |
| Only flagged | `assigned_earlier_day`, `kept_without_fit` | 1,038 |

Of the 50,258 removed rows, 49,844 carried no information that is not still in Silver: 28,314 empty monitoring rows, 13,519 copies identical to a kept row, and 11 placeholder records. Only the 8,414 conflicting copies involved a choice between different values; that choice follows a fixed rule (the later file wins), and Bronze keeps every original value, reachable through `source_path` and `source_index`.

### What each problem would do if left in

- **Codes read as values** (stress −1 and −2, respiration −1 and −2): averages would come out too low, so the athlete would look less stressed, and breathe more slowly, than measured.
- **Duplicates:** counts and sums would be higher than real, for example steps or readings per day.
- **Wrong offset or day:** data would be assigned to the wrong day, which affects every per-day measure the coach uses, such as daily load or sleep and recovery.
- **GPS jumps:** maximum speed and best pace would be faked, and an interval detector could find efforts that did not happen.

## Notes for later layers

- **Monitoring totals:** the per-type monitoring rows hold running totals, not readings for one interval. Adding them up across time would count the same steps many times. `duration_min` equals the minutes since midnight UTC in the example inspected, which suggests the totals count from the start of the day; this is an inference.
- **Reconstructed times are derived:** `timestamp_16` times rebuilt in Silver are calculated, not recorded, and should stay distinguishable from times the device wrote.

## Parked

- **Offset cross-check:** compare the `summarizedActivities` offset with the FIT `activity.local_timestamp` offset as a quality check.
- **Device priority for conflicts:** for monitoring conflicts, prefer the more relevant device instead of the later file, if conflicting copies turn out to come from different devices.
- **Session totals against records:** a damaged file can have a complete `session` but only part of its `record` rows; comparing the two is a candidate quality check.
- **FIT against JSON sleep scores:** compare `sleep_assessment` with JSON `sleepScores` as a cross-source quality check.
