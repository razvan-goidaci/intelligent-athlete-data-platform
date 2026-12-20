from pyspark.sql import functions as F

def clean_heart_rate(readings):
    """Return the readings with heart rate 0, which means a missed reading, replaced by null."""
    heart_rate = F.col("heart_rate")
    readings_clean = readings.withColumn("heart_rate", F.when(heart_rate != 0, heart_rate))

    return readings_clean

def clean_stress(stress):
    """Return the stress readings with a stress_status column, and with values that are not a stress level (-1, -2 and 0) replaced by null."""
    stress_level = F.col("stress_level_value")
    stress_labeled = stress.withColumn("stress_status", F.when(stress_level == -1, "off_wrist").when(stress_level == -2, "excess_motion").when(stress_level == 0, "no_reading").otherwise("valid"))
    stress_clean = stress_labeled.withColumn("stress_level_value", F.when(stress_level > 0, stress_level))

    return stress_clean