import sys

sys.path.insert(0,"src")
from spark_session import create_spark

from pyspark.sql import functions as F

from time_model import add_local_time, add_wellness_offset, rebuild_monitoring_time
from duplicates import number_copies, add_kind, mark_identical
from missing_values import clean_heart_rate, clean_stress, clean_respiration
from quality_issues import make_issues, make_row_issues
from activities import add_activity_time, link_sessions, add_activity_id, convert_units
from sleep import prepare_naps, prepare_nights, add_days_offset
from impossible_values import heart_rate_impossible, foot_speed_impossible, set_null_where

READING_TABLES = [
    # (Bronze table, its time column, Silver table, its value columns)
    ("stress_level", "stress_level_time", "stress", ["stress_level_value"]),
    ("respiration_rate", "timestamp", "respiration", ["respiration_rate"]),
    ("hrv_value", "timestamp", "hrv_values", ["value"]),
    ("sleep_level", "timestamp", "sleep_levels", ["sleep_level"]),
    ("hrv_status_summary", "timestamp", "hrv_summaries", ["last_night_average", "last_night_5_min_high", "weekly_average", "status", "baseline_low_upper", "baseline_balanced_lower", "baseline_balanced_upper"]),
]

MONITORING_VALUES = [
    # the measurement columns, used to label each row with what it measures
    "current_activity_type_intensity",
    "active_calories",
    "active_time",
    "cycles",
    "distance",
    "heart_rate",
    "activity_type",
    "duration_min",
    "steps",
    "vigorous_activity_minutes",
    "moderate_activity_minutes",
    "ascent",
    "descent",
]

ACTIVITY_TABLES = [
    # (Bronze table, its time column, Silver table)
    ("lap", "start_time", "activity_laps"),
    ("record", "timestamp", "activity_records"),
]

PERFORMANCE_TABLES = [
    # (table, its date column, its key columns, its value columns)
    ("vo2_max", "calendarDate", ["activityId"], ["calendarDate", "timestampGmt", "sport", "subSport", "vo2MaxValue"]),
    ("max_met", "calendarDate", ["calendarDate", "updateTimestamp", "maxMetCategory"], ["sport", "subSport", "vo2MaxValue", "maxMet", "calibratedData", "fitnessAge"]),
    ("fitness_age", "asOfDateGmt", ["asOfDateGmt"], ["currentBioAge", "biometricVo2Max", "rhr", "bmi"]),
]

if __name__ == "__main__":
    spark = create_spark()

    # one small table per problem type, combined at the end
    issues = []

    # activities, each with its FIT session if there is one
    activities = spark.read.format("delta").load("data/bronze/summarized_activities")
    sessions = spark.read.format("delta").load("data/bronze/session")
    # hydration is out of scope
    activities = activities.drop("waterEstimated", "waterConsumed")

    activities = add_activity_time(activities)
    activities = convert_units(activities)
    activities_complete = link_sessions(activities, sessions)

    activities_complete.write.format("delta").mode("overwrite").option("overwriteSchema", "true").save("data/silver/activities")

    saved = spark.read.format("delta").load("data/silver/activities")
    print(f"activities: {saved.count()}")

    # activities without a FIT file
    activities_null_issue = activities_complete.filter(F.col("fit__source_path").isNull())
    activities_null_issue = activities_null_issue.withColumnRenamed("_record_index", "_message_index")
    issues.append(make_issues(activities_null_issue, "activities", "fit__source_path", "no_fit_file", "kept_without_fit"))

    # laps and records, linked to their activity by FIT file
    for bronze_table, time_column, silver_table in ACTIVITY_TABLES:
        rows = spark.read.format("delta").load(f"data/bronze/{bronze_table}")

        rows_linked = add_activity_id(rows, time_column, activities_complete)

        # log missed heart rates before emptying them
        if bronze_table == "record":
            rows_zero_hr = rows_linked.filter(F.col("heart_rate") == 0)
            issues.append(make_issues(rows_zero_hr, "activity_records", "heart_rate", "missed_reading", "set_null"))

            rows_linked = clean_heart_rate(rows_linked)

            # log heart rates that cannot be real before emptying them
            rows_hr_impossible = rows_linked.filter(heart_rate_impossible())
            issues.append(make_issues(rows_hr_impossible, "activity_records", "heart_rate", "impossible_value", "set_null"))

            rows_linked = set_null_where(rows_linked, "heart_rate", heart_rate_impossible())

            # the same for speeds too fast to be on foot
            for speed_column in ["enhanced_speed", "speed"]:
                rows_speed_impossible = rows_linked.filter(foot_speed_impossible(speed_column))
                issues.append(make_issues(rows_speed_impossible, "activity_records", speed_column, "impossible_value", "set_null"))

                rows_linked = set_null_where(rows_linked, speed_column, foot_speed_impossible(speed_column))

        rows_linked.write.format("delta").mode("overwrite").option("overwriteSchema", "true").save(f"data/silver/{silver_table}")

        saved = spark.read.format("delta").load(f"data/silver/{silver_table}")
        print(f"{silver_table}: {saved.count()}")

    # wellness days, used to find each reading's offset
    wellness = spark.read.format("delta").load("data/bronze/daily_wellness")
    days = add_wellness_offset(wellness)
    days.write.format("delta").mode("overwrite").save("data/silver/daily_wellness")

    saved = spark.read.format("delta").load("data/silver/daily_wellness")
    print(f"daily_wellness: {saved.count()}")

    file_id = spark.read.format("delta").load("data/bronze/file_id")

    # days without times, given the columns make_issues needs
    days_no_time = days.filter(F.col("offset_minutes").isNull())
    days_no_time = days_no_time.withColumnRenamed("_record_index", "_message_index")
    days_no_time = days_no_time.withColumn("time_utc", F.lit(None).cast("timestamp"))
    issues.append(make_issues(days_no_time, "daily_wellness", "offset_minutes", "not_recorded", "set_null"))

    # sleep nights and naps, both from the same Bronze table
    sleep = spark.read.format("delta").load("data/bronze/sleep")
    sleep_clean = prepare_nights(sleep)
    sleep_clean = add_days_offset(sleep_clean, days)

    sleep_clean.write.format("delta").mode("overwrite").option("overwriteSchema", "true").save("data/silver/sleep_nights")
    saved = spark.read.format("delta").load("data/silver/sleep_nights")
    print(f"sleep_nights: {saved.count()}")

    naps = prepare_naps(sleep)
    naps = add_days_offset(naps, days)

    naps.write.format("delta").mode("overwrite").option("overwriteSchema", "true").save("data/silver/sleep_naps")
    saved = spark.read.format("delta").load("data/silver/sleep_naps")
    print(f"sleep_naps: {saved.count()}")

    # records without a night or a nap
    sleep_issues = sleep.filter((F.col("calendarDate").isNull()) & (F.col("napList").isNull()))
    sleep_issues = sleep_issues.withColumnRenamed("_record_index", "_message_index")
    sleep_issues = sleep_issues.withColumn("time_utc", F.lit(None).cast("timestamp"))

    issues.append(make_row_issues(sleep_issues, "sleep_nights", "placeholder_record", "dropped"))

    # nights without a REM value
    sleep_rem_issue = sleep_clean.filter(F.col("remSleepSeconds").isNull())
    sleep_rem_issue = sleep_rem_issue.withColumnRenamed("_record_index", "_message_index")

    issues.append(make_issues(sleep_rem_issue, "sleep_nights", "remSleepSeconds", "not_recorded", "set_null"))

    for bronze_name, time_column, silver_table, value_columns in READING_TABLES:
        readings = spark.read.format("delta").load(f"data/bronze/{bronze_name}")
        readings_local = add_local_time(readings, time_column, days)

        # readings that fit two days
        days_duplicate = readings_local.filter(F.col("day_count") > 1)
        issues.append(make_row_issues(days_duplicate, silver_table, "offset_overlap", "assigned_earlier_day"))

        readings_local = readings_local.drop("day_count")
        readings_numbered = number_copies(readings_local, "time_utc", file_id)

        # copies that will be dropped
        readings_marked = mark_identical(readings_numbered, "time_utc", value_columns)
        readings_copies = readings_marked.filter(F.col("copy_number") > 1)

        identical = readings_copies.filter(F.col("identical") == True)
        non_identical = readings_copies.filter(F.col("identical") == False)

        issues.append(make_row_issues(identical, silver_table, "duplicate_identical", "dropped"))
        issues.append(make_row_issues(non_identical, silver_table, "duplicate_conflict", "kept_later_file"))

        # keep one copy of each reading
        readings_unique = readings_numbered.filter(F.col("copy_number") == 1)
        readings_unique = readings_unique.drop("copy_number", "identical")
        # log invalid stress values before emptying them
        if bronze_name == "stress_level":
            readings_stress_issues = readings_unique.filter(F.col("stress_level_value") <= 0)
            issues.append(make_issues(readings_stress_issues, "stress", "stress_level_value", "no_valid_reading", "stored_as_status"))

            readings_unique = clean_stress(readings_unique)

        # log invalid respiration rate values before emptying them
        if bronze_name == "respiration_rate":
            readings_respiration_issues = readings_unique.filter(F.col("respiration_rate") <= 0)
            issues.append(make_issues(readings_respiration_issues, "respiration", "respiration_rate", "no_valid_reading", "stored_as_status"))

            readings_unique = clean_respiration(readings_unique)

        # log nights without an HRV average
        if bronze_name == "hrv_status_summary":
            hrv_night_issue = readings_unique.filter(F.col("last_night_average").isNull())
            issues.append(make_issues(hrv_night_issue, "hrv_summaries", "last_night_average", "not_recorded", "set_null"))

        readings_unique.write.format("delta").mode("overwrite").option("overwriteSchema", "true").save(f"data/silver/{silver_table}")

        # readings outside every day
        readings_offset_issue = readings_unique.filter(F.col("offset_minutes").isNull())
        issues.append(make_issues(readings_offset_issue, silver_table, "offset_minutes", "no_offset", "set_null"))

        saved = spark.read.format("delta").load(f"data/silver/{silver_table}")
        print(f"{silver_table}: {saved.count()}")

    # monitoring: the same steps, plus rebuilt times, kinds and empty rows
    monitoring = spark.read.format("delta").load("data/bronze/monitoring")
    monitoring = rebuild_monitoring_time(monitoring)
    monitoring_local = add_local_time(monitoring, "full_time", days)

    # readings that fit two days
    monitoring_days_duplicate = monitoring_local.filter(F.col("day_count") > 1)
    issues.append(make_row_issues(monitoring_days_duplicate, "monitoring", "offset_overlap", "assigned_earlier_day"))

    monitoring_local = monitoring_local.drop("day_count")
    monitoring_labeled = add_kind(monitoring_local, MONITORING_VALUES)

    # rows without any measurement
    monitoring_kind_issues = monitoring_labeled.filter(F.col("kind") == "")
    issues.append(make_row_issues(monitoring_kind_issues, "monitoring", "empty_record", "dropped"))

    monitoring_labeled = monitoring_labeled.filter(F.col("kind") != "")
    monitoring_numbered = number_copies(monitoring_labeled, ["time_utc", "activity_type", "kind"], file_id)

    # copies that will be dropped
    monitoring_marked = mark_identical(monitoring_numbered, ["time_utc", "activity_type", "kind"], MONITORING_VALUES)
    monitoring_copies = monitoring_marked.filter(F.col("copy_number") > 1)

    monitoring_identical = monitoring_copies.filter(F.col("identical") == True)
    monitoring_non_identical = monitoring_copies.filter(F.col("identical") == False)

    issues.append(make_row_issues(monitoring_identical, "monitoring", "duplicate_identical", "dropped"))
    issues.append(make_row_issues(monitoring_non_identical, "monitoring", "duplicate_conflict", "kept_later_file"))

    # keep one copy of each reading
    monitoring_unique = monitoring_numbered.filter(F.col("copy_number") == 1)
    monitoring_unique = monitoring_unique.drop("copy_number", "identical")

    # log missed heart rates before emptying them
    monitoring_hr_issues = monitoring_unique.filter(F.col("heart_rate") == 0)
    issues.append(make_issues(monitoring_hr_issues, "monitoring", "heart_rate", "missed_reading", "set_null"))

    # readings outside every day
    monitoring_offset_issue = monitoring_unique.filter(F.col("offset_minutes").isNull())
    issues.append(make_issues(monitoring_offset_issue, "monitoring", "offset_minutes", "no_offset", "set_null"))

    monitoring_unique = clean_heart_rate(monitoring_unique)

    # log heart rates that cannot be real before emptying them
    monitoring_hr_impossible = monitoring_unique.filter(heart_rate_impossible())
    issues.append(make_issues(monitoring_hr_impossible, "monitoring", "heart_rate", "impossible_value", "set_null"))

    monitoring_unique = set_null_where(monitoring_unique, "heart_rate", heart_rate_impossible())

    monitoring_unique.write.format("delta").mode("overwrite").option("overwriteSchema", "true").save("data/silver/monitoring")

    saved = spark.read.format("delta").load("data/silver/monitoring")
    print(f"monitoring: {saved.count()}")

    # Garmin's own estimates, which belong to a date and need no offset
    for table, date_column, key_columns, value_columns in PERFORMANCE_TABLES:
        readings = spark.read.format("delta").load(f"data/bronze/{table}")

        readings = readings.withColumnRenamed("_record_index", "_message_index")
        readings = readings.withColumn("time_utc", F.lit(None).cast("timestamp"))
        readings = readings.withColumn("date_local", F.to_date(date_column))

        readings_numbered = number_copies(readings, key_columns, file_id)
        readings_marked = mark_identical(readings_numbered, key_columns, value_columns)

        readings_copies = readings_marked.filter(F.col("copy_number") > 1)
        identical = readings_copies.filter(F.col("identical") == True)
        non_identical = readings_copies.filter(F.col("identical") == False)

        issues.append(make_row_issues(identical, table, "duplicate_identical", "dropped"))
        issues.append(make_row_issues(non_identical, table, "duplicate_conflict", "kept_later_file"))

        readings_clean = readings_marked.filter(F.col("copy_number") == 1)
        readings_clean = readings_clean.drop("copy_number", "identical", "time_utc")
        readings_clean = readings_clean.withColumnRenamed("_message_index", "_record_index")

        readings_clean.write.format("delta").mode("overwrite").option("overwriteSchema", "true").save(f"data/silver/{table}")
        saved = spark.read.format("delta").load(f"data/silver/{table}")
        print(f"{table}: {saved.count()}")

    # combine all problems into one table
    issues_table = issues[0]

    for table in issues[1:]:
        issues_table = issues_table.unionByName(table)

    issues_table.write.format("delta").mode("overwrite").option("overwriteSchema", "true").save("data/silver/quality_issues")

    saved = spark.read.format("delta").load(f"data/silver/quality_issues")
    print(f"quality_issues: {saved.count()}")

    spark.stop()
