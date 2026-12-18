import sys

sys.path.insert(0,"src")
from spark_session import create_spark

from pyspark.sql import functions as F

from time_model import add_local_time, add_wellness_offset, rebuild_monitoring_time
from duplicates import number_copies, add_kind

READING_TABLES = [
    # (Bronze table, its time column, Silver table)
    ("stress_level", "stress_level_time", "stress"),
    ("respiration_rate", "timestamp", "respiration"),
    ("hrv_value", "timestamp", "hrv_values"),
    ("sleep_level", "timestamp", "sleep_levels"),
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

if __name__ == "__main__":
    spark = create_spark()

    wellness = spark.read.format("delta").load("data/bronze/daily_wellness")
    days = add_wellness_offset(wellness)
    days.write.format("delta").mode("overwrite").save("data/silver/daily_wellness")

    saved = spark.read.format("delta").load("data/silver/daily_wellness")
    print(f"daily_wellness: {saved.count()}")

    file_id = spark.read.format("delta").load("data/bronze/file_id")

    for bronze_name, time_column, silver_table in READING_TABLES:
        readings = spark.read.format("delta").load(f"data/bronze/{bronze_name}")
        readings_local = add_local_time(readings, time_column, days)
        readings_numbered = number_copies(readings_local, "time_utc", file_id)
        readings_unique = readings_numbered.filter(F.col("copy_number") == 1)
        readings_unique = readings_unique.drop("copy_number")
        readings_unique.write.format("delta").mode("overwrite").save(f"data/silver/{silver_table}")

        saved = spark.read.format("delta").load(f"data/silver/{silver_table}")
        print(f"{silver_table}: {saved.count()}")
        
    monitoring = spark.read.format("delta").load("data/bronze/monitoring")
    monitoring = rebuild_monitoring_time(monitoring)
    monitoring_local = add_local_time(monitoring, "full_time", days)
    monitoring_labeled = add_kind(monitoring_local, MONITORING_VALUES)
    monitoring_labeled = monitoring_labeled.filter(F.col("kind") != "")
    monitoring_numbered = number_copies(monitoring_labeled, ["time_utc", "activity_type", "kind"], file_id)
    monitoring_unique = monitoring_numbered.filter(F.col("copy_number") == 1)
    monitoring_unique = monitoring_unique.drop("copy_number")
    monitoring_unique.write.format("delta").mode("overwrite").option("overwriteSchema", "true").save("data/silver/monitoring")

    saved = spark.read.format("delta").load("data/silver/monitoring")
    print(f"monitoring: {saved.count()}")

    spark.stop()
    