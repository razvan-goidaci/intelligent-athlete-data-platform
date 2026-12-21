from pyspark.sql import functions as F

from time_model import add_local_columns

def prepare_nights(sleep):
    """Return one row per dated night, with its start in UTC and its wake-up time as time_utc."""
    sleep = sleep.filter(F.col("calendarDate").isNotNull())
    sleep = sleep.drop("napList")
    sleep = sleep.withColumn("sleep_start_utc", F.to_timestamp("sleepStartTimestampGMT"))
    sleep = sleep.withColumn("time_utc", F.to_timestamp("sleepEndTimestampGMT"))

    return sleep

def prepare_naps(sleep):
    """Return one row per nap, with its start as time_utc and its end in UTC."""
    nap = sleep.select(
        F.col("_source_path"),
        F.col("_record_index"),
        F.col("_export_sha256"),
        F.col("_loaded_at"),
        F.explode(F.col("napList")).alias("nap"),
    )

    nap = nap.select(
        F.col("_source_path"),
        F.col("_record_index"),
        F.col("_export_sha256"),
        F.col("_loaded_at"),
        F.col("nap.*")
    )

    nap = nap.withColumn("time_utc", F.to_timestamp("napStartTimestampGMT"))
    nap = nap.withColumn("nap_end_utc", F.to_timestamp("napEndTimestampGMT"))

    return nap

def add_days_offset(rows, days):
    """Return the nights or naps with offset, local time and local date, using the wellness day of their calendarDate."""
    days = days.select(F.col("calendarDate"), F.col("offset_minutes"))

    rows = rows.join(days, "calendarDate", "left")

    return add_local_columns(rows)
