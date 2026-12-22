from pyspark.sql import functions as F

# heart rate limits from Anmella et al. 2023; speed limit just above the fastest measured human sprint
HEART_RATE_MIN = 25
HEART_RATE_MAX = 250
FOOT_SPEED_MAX = 13
FOOT_ACTIVITIES = ["running", "treadmill_running", "walking", "hiking"]

def heart_rate_impossible():
    """Return a condition that is true where the heart rate is outside the possible range."""
    return (F.col("heart_rate") < HEART_RATE_MIN) | (F.col("heart_rate") > HEART_RATE_MAX)

def foot_speed_impossible(column_name):
    """Return a condition that is true where an activity on foot has a speed above the possible maximum."""
    return (F.col("activityType").isin(FOOT_ACTIVITIES)) & (F.col(column_name) > FOOT_SPEED_MAX)

def set_null_where(rows, column_name, condition):
    """Return the rows with the column emptied where the condition is true, and kept where it is false or null."""
    rows = rows.withColumn(column_name, F.when(condition, None).otherwise(F.col(column_name)))

    return rows
