import sys

from pyspark.sql import functions as F
from pyspark.sql import Window

sys.path.insert(0,"src")
from spark_session import create_spark

FIT_EPOCH = 631065600

def add_wellness_offset(wellness):
    """Return the wellness days with UTC start, UTC end and offset in minutes.""" 

    wellness = wellness.withColumn("window_start_utc", F.to_timestamp("wellnessStartTimeGmt"))
    wellness = wellness.withColumn("window_start_local", F.to_timestamp("wellnessStartTimeLocal"))
    wellness = wellness.withColumn("window_end_utc", F.to_timestamp("wellnessEndTimeGmt"))
    
    local = F.unix_timestamp("window_start_local")
    utc = F.unix_timestamp("window_start_utc")
    wellness = wellness.withColumn("offset_minutes", ((local - utc)/60).cast("int"))
    
    return wellness
 
def add_local_time(readings, time_column, days):
    """Return the readings with UTC time, offset, local time and local date, using the wellness day each one falls in."""
    time = F.col(time_column)
    condition = (time >= F.col("window_start_utc")) & (time < F.col("window_end_utc"))
    days = days.select("window_start_utc", "window_end_utc", "offset_minutes")

    joined = readings.join(F.broadcast(days), condition, "left")
    matches = Window.partitionBy("_source_path", "_message_index").orderBy("window_start_utc")
    joined = joined.withColumn("match_number", F.row_number().over(matches))
    joined = joined.filter(F.col("match_number") == 1)

    joined = joined.withColumnRenamed(time_column, "time_utc")
    local_seconds = F.unix_timestamp("time_utc") + F.col("offset_minutes") * 60
    joined = joined.withColumn("time_local", F.timestamp_seconds(local_seconds))
    joined = joined.withColumn("date_local",  F.to_date("time_local"))
    
    joined = joined.drop("window_start_utc", "window_end_utc", "match_number")

    return joined    

def rebuild_monitoring_time(monitoring):
    """Return the monitoring rows with a full time for every row, and whether it was rebuilt."""
    in_file = Window.partitionBy("_source_path").orderBy("_message_index")

    fit_seconds = F.unix_timestamp("timestamp") - FIT_EPOCH
    low = F.coalesce(F.pmod(fit_seconds, F.lit(65536)), F.col("timestamp_16"))
    monitoring = monitoring.withColumn("low", low)
    step = F.pmod(F.col("low") - F.lag("low").over(in_file), F.lit(65536))
    monitoring = monitoring.withColumn("step", F.when(F.col("timestamp").isNull(), step).otherwise(0))
    block = F.count("timestamp").over(in_file)
    monitoring = monitoring.withColumn("block", block)

    in_block = Window.partitionBy("_source_path", "block").orderBy("_message_index")
    block_start = F.unix_timestamp(F.first("timestamp").over(in_block))
    steps_so_far = F.sum("step").over(in_block)
    monitoring = monitoring.withColumn("full_time", F.timestamp_seconds(block_start + steps_so_far))
    monitoring = monitoring.withColumn("time_source", F.when(F.col("timestamp").isNull(), F.lit("reconstructed")).otherwise(F.lit("device")))

    monitoring = monitoring.drop("low", "step", "block", "timestamp", "timestamp_16")

    return monitoring
