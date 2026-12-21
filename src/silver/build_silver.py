import sys

sys.path.insert(0,"src")
from spark_session import create_spark

from pyspark.sql import functions as F

from time_model import add_local_time, add_wellness_offset, rebuild_monitoring_time
from duplicates import number_copies, add_kind, mark_identical
from missing_values import clean_heart_rate, clean_stress
from quality_issues import make_issues, make_row_issues
from activities import add_activity_time, link_sessions, add_activity_id

READING_TABLES = [
    # (Bronze table, its time column, Silver table, its value columns)
    ("stress_level", "stress_level_time", "stress", ["stress_level_value"]),
    ("respiration_rate", "timestamp", "respiration", ["respiration_rate"]),
    ("hrv_value", "timestamp", "hrv_values", ["value"]),
    ("sleep_level", "timestamp", "sleep_levels", ["sleep_level"]),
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
    monitoring_unique.write.format("delta").mode("overwrite").option("overwriteSchema", "true").save("data/silver/monitoring")

    saved = spark.read.format("delta").load("data/silver/monitoring")
    print(f"monitoring: {saved.count()}")

    # combine all problems into one table
    issues_table = issues[0]

    for table in issues[1:]:
        issues_table = issues_table.unionByName(table)

    issues_table.write.format("delta").mode("overwrite").option("overwriteSchema", "true").save("data/silver/quality_issues")

    saved = spark.read.format("delta").load(f"data/silver/quality_issues")
    print(f"quality_issues: {saved.count()}")

    spark.stop()
