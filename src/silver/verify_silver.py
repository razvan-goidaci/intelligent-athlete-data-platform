import sys

sys.path.insert(0, "src")
from spark_session import create_spark

from pyspark.sql import functions as F

from impossible_values import heart_rate_impossible, foot_speed_impossible

VERIFY_TABLES = [
    # (Bronze table, Silver table, the columns that identify one row)
    ("summarized_activities", "activities", ["activityId"]),
    ("lap", "activity_laps", ["_source_path", "time_utc"]),
    ("record", "activity_records", ["_source_path", "time_utc"]),
    ("daily_wellness", "daily_wellness", ["calendarDate"]),
    ("sleep", "sleep_nights", ["calendarDate"]),
    ("stress_level", "stress", ["time_utc"]),
    ("respiration_rate", "respiration", ["time_utc"]),
    ("hrv_value", "hrv_values", ["time_utc"]),
    ("sleep_level", "sleep_levels", ["time_utc"]),
    ("hrv_status_summary", "hrv_summaries", ["time_utc"]),
    ("monitoring", "monitoring", ["time_utc", "activity_type", "kind"]),
    ("vo2_max", "vo2_max", ["activityId"]),
    ("max_met", "max_met", ["calendarDate", "updateTimestamp", "maxMetCategory"]),
    ("fitness_age", "fitness_age", ["asOfDateGmt"]),
]

if __name__ == "__main__":
    spark = create_spark()

    RULE_CHECKS = [
        # (Silver table, a condition that must match no row)
        ("activity_records", (F.col("heart_rate") == 0) | heart_rate_impossible()),
        ("monitoring", (F.col("heart_rate") == 0) | heart_rate_impossible()),
        ("activity_records", foot_speed_impossible("enhanced_speed") | foot_speed_impossible("speed")),
        ("stress", F.col("stress_level_value") <= 0),
        ("respiration", F.col("respiration_rate") <= 0),
    ]

    # rows that Silver removed on purpose, logged with the table they came from
    quality_issues = spark.read.format("delta").load("data/silver/quality_issues")
    removed_issues = quality_issues.filter(F.col("action").isin("dropped", "kept_later_file"))

    for bronze_table, silver_table, key_columns in VERIFY_TABLES:
        saved_bronze = spark.read.format("delta").load(f"data/bronze/{bronze_table}")
        saved_silver = spark.read.format("delta").load(f"data/silver/{silver_table}")
        bronze_rows = saved_bronze.count()
        silver_rows = saved_silver.count()

        saved_issues = removed_issues.filter(F.col("table_name") == silver_table)
        removed = saved_issues.count()

        # records that hold only naps are not nights, but they are not removed either
        if silver_table == "sleep_nights":
            removed += saved_bronze.filter((F.col("calendarDate").isNull()) & (F.col("napList").isNotNull())).count()

        # check 1: every Bronze row is in Silver or logged as removed
        rows_status = "OK" if bronze_rows == silver_rows + removed else "MISMATCH"

        # check 2: no two rows share the same key
        rows_grouped = saved_silver.groupBy(key_columns).count()
        duplicate_keys = rows_grouped.filter(F.col("count") > 1).count()

        duplicate_status = "OK" if duplicate_keys == 0 else "DUPLICATES"

        print(f"{bronze_table}: bronze={bronze_rows} silver={silver_rows} removed={removed} {rows_status}, duplicates={duplicate_keys} {duplicate_status}")

    # naps come from inside the napList of each sleep record, so they are counted separately
    silver_naps = spark.read.format("delta").load("data/silver/sleep_naps")
    bronze_sleep = spark.read.format("delta").load("data/bronze/sleep")

    # F.size gives -1 for a missing list, so only records with naps are summed
    sleep_with_naps = bronze_sleep.filter(F.col("napList").isNotNull())
    bronze_nap_count = sleep_with_naps.select(F.sum(F.size("napList"))).first()[0]
    silver_nap_count = silver_naps.count()

    nap_check = "OK" if bronze_nap_count == silver_nap_count else "MISMATCH"

    print(f"sleep_naps: bronze={bronze_nap_count} silver={silver_nap_count} {nap_check}")

    # every cleaning rule was applied: no value it should have emptied is left
    for number, (silver_table, condition) in enumerate(RULE_CHECKS, start=1):
        rows = spark.read.format("delta").load(f"data/silver/{silver_table}")

        left_over = rows.filter(condition).count()
        rule_status = "OK" if left_over == 0 else "LEFT OVER"

        print(f"rule {number} {silver_table}: left over={left_over} {rule_status}")

    spark.stop()
