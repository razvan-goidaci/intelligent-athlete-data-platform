from pyspark.sql import functions as F

from time_model import add_local_columns

def add_activity_time(activities):
    """Return the activities with UTC time, offset in minutes, local time and local date."""
    time_utc = F.col("startTimeGmt").cast("long")
    time_local = F.col("startTimeLocal").cast("long")

    activities = activities.withColumn("time_utc", F.timestamp_millis(time_utc))
    activities = activities.withColumn("time_local", F.timestamp_millis(time_local))
    activities = activities.withColumn("date_local", F.to_date(F.col("time_local")))

    offset_minutes = (time_local - time_utc) / 60000
    activities = activities.withColumn("offset_minutes", offset_minutes.cast("int"))

    return activities

def link_sessions(activities, sessions):
    """Return the activities with the columns of their FIT session, named fit_..., or empty ones if no session starts within 60 seconds."""
    sessions = sessions.select([F.col(name).alias("fit_" + name) for name in sessions.columns])

    condition = F.abs(F.unix_timestamp(F.col("time_utc")) - F.unix_timestamp(F.col("fit_start_time"))) <= 60

    joined = activities.join(F.broadcast(sessions), condition, "left")

    return joined

def add_activity_id(rows, time_column, activities):
    """Return the laps or records with their activityId, UTC time, offset, local time and local date, linked by FIT file."""
    activities = activities.select(
        F.col("fit__source_path").alias("_source_path"),
        F.col("activityId"),
        F.col("offset_minutes"),
    )

    rows = rows.join(F.broadcast(activities), "_source_path", "left")
    rows = rows.withColumnRenamed(time_column, "time_utc")

    rows = add_local_columns(rows)

    return rows
