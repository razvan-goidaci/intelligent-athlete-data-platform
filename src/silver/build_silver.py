import sys

sys.path.insert(0,"src")
from spark_session import create_spark

from time_model import add_local_time, add_wellness_offset, rebuild_monitoring_time

READING_TABLES = [
    # (Bronze table, its time column, Silver table)
    ("stress_level", "stress_level_time", "stress"),
    ("respiration_rate", "timestamp", "respiration"),
    ("hrv_value", "timestamp", "hrv_values"),
    ("sleep_level", "timestamp", "sleep_levels"),
]

if __name__ == "__main__":
    spark = create_spark()

    wellness = spark.read.format("delta").load("data/bronze/daily_wellness")
    days = add_wellness_offset(wellness)
    days.write.format("delta").mode("overwrite").save("data/silver/daily_wellness")

    saved = spark.read.format("delta").load(f"data/silver/daily_wellness")
    print(f"daily_wellness: {saved.count()}")

    for bronze_name, time_column, silver_table in READING_TABLES:
        readings = spark.read.format("delta").load(f"data/bronze/{bronze_name}")
        readings_local = add_local_time(readings, time_column, days)
        readings_local.write.format("delta").mode("overwrite").save(f"data/silver/{silver_table}")

        saved = spark.read.format("delta").load(f"data/silver/{silver_table}")
        print(f"{silver_table}: {saved.count()}")
        
    monitoring = spark.read.format("delta").load("data/bronze/monitoring")
    monitoring = rebuild_monitoring_time(monitoring)
    monitoring_local = add_local_time(monitoring, "full_time", days)
    monitoring_local.write.format("delta").mode("overwrite").save("data/silver/monitoring")

    saved = spark.read.format("delta").load(f"data/silver/monitoring")
    print(f"monitoring: {saved.count()}")

    spark.stop()
    