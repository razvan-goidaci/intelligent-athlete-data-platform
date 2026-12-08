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
3. **Same time and type, different values:** the copy from the file written later is kept, and the number of such conflicts is recorded as a data-quality result.

The rules apply to monitoring rows with reconstructed `timestamp_16` times as well, once Silver has rebuilt those times.

## Decision: missing values

Silver **never fills gaps**. A missing value stays null, and a column records why it is missing.

- **Why:** every value in Silver is then a measured value, which matters for a thesis about data quality. A filled value cannot later be told apart from a real one, the same reason heart-rate merging is off in Bronze.
- **Where filling happens:** in Gold, where each use can choose and document its own method.
- **Earlier decisions applied here:** heart rate 0 means a missed reading and becomes null with a reason. Stress values −1, −2 and 0 mean no valid reading and are stored as a status, not as a stress level.

## Decision: what an activity is

`summarizedActivities` is the **master list of activities**: 748 activities. FIT details are attached to the 740 that have a FIT file.

- **Link:** exact start time first, `beginTimestamp` against `session.start_time`, which matches 739 of 740 FIT activities. A small tolerance is used only for activities still unmatched, and each FIT file is linked to at most one activity. With this rule, all 740 FIT activities are linked, including one that starts 13 seconds apart.
- **Activities without FIT:** 8 activities have no FIT file. Seven, in March 2025, have no manufacturer and fall on the days of the 7 GPX files in the export; they are full indoor-length sessions of 85 to 105 minutes. The athlete believes they were manually imported from an indoor-training app, which fits the evidence but is not confirmed. The eighth is a July 2026 road ride recorded on the Edge head unit, whose FIT file is missing for an unknown reason.
- **Why this list:** all 8 are real workouts. With FIT as the master list they would disappear, and training load on those days would be too low. It also matches the time decision, which takes activity offsets from `summarizedActivities`.

## Notes for later layers

- **Monitoring totals:** the per-type monitoring rows hold running totals, not readings for one interval. Adding them up across time would count the same steps many times. `duration_min` equals the minutes since midnight UTC in the example inspected, which suggests the totals count from the start of the day; this is an inference.
- **Reconstructed times are derived:** `timestamp_16` times rebuilt in Silver are calculated, not recorded, and should stay distinguishable from times the device wrote.

## Parked

- **Offset cross-check:** compare the `summarizedActivities` offset with the FIT `activity.local_timestamp` offset as a quality check.
- **Device priority for conflicts:** for monitoring conflicts, prefer the more relevant device instead of the later file, if conflicting copies turn out to come from different devices.
- **Session totals against records:** a damaged file can have a complete `session` but only part of its `record` rows; comparing the two is a candidate quality check.

## Still to decide when building

- The list of Silver tables and the grain of each.
- The values allowed in the missing-reason column.
- How a reconstructed time is marked.
