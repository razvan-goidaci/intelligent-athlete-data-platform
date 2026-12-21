import sys

from pyspark.sql import functions as F
from pyspark.sql import Window

sys.path.insert(0,"src")
from spark_session import create_spark

FIT_EPOCH = 631065600

def add_local_columns(rows):
    """Return the rows with local time and local date, from their time_utc and offset_minutes."""
    local_seconds = F.unix_timestamp("time_utc") + F.col("offset_minutes") * 60
    rows = rows.withColumn("time_local", F.timestamp_seconds(local_seconds))
    rows = rows.withColumn("date_local",  F.to_date("time_local"))

    return rows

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
    """Return the readings with UTC time, offset, local time and local date, using the wellness day each one falls in, and a day_count of the days it matched."""
    time = F.col(time_column)
    # put each reading next to every day it fits in
    condition = (time >= F.col("window_start_utc")) & (time < F.col("window_end_utc"))
    days = days.select("window_start_utc", "window_end_utc", "offset_minutes")

    joined = readings.join(F.broadcast(days), condition, "left")
    # keep the earliest day, and count how many matched
    matches = Window.partitionBy("_source_path", "_message_index").orderBy("window_start_utc")
    all_matches = Window.partitionBy("_source_path", "_message_index")
    joined = joined.withColumn("match_number", F.row_number().over(matches))
    joined = joined.withColumn("day_count", F.max("match_number").over(all_matches))
    joined = joined.filter(F.col("match_number") == 1)

    # shift the UTC time by the day's offset
    joined = joined.withColumnRenamed(time_column, "time_utc")
    joined = add_local_columns(joined)
    
    joined = joined.drop("window_start_utc", "window_end_utc", "match_number")

    return joined    

def rebuild_monitoring_time(monitoring):
    """Return the monitoring rows with a full time for every row, and whether it was rebuilt."""
    in_file = Window.partitionBy("_source_path").orderBy("_message_index")

    # last 16 bits of the time, which every row has
    fit_seconds = F.unix_timestamp("timestamp") - FIT_EPOCH
    low = F.coalesce(F.pmod(fit_seconds, F.lit(65536)), F.col("timestamp_16"))
    monitoring = monitoring.withColumn("low", low)
    # seconds since the previous row, also when the 16 bits start again from 0
    step = F.pmod(F.col("low") - F.lag("low").over(in_file), F.lit(65536))
    monitoring = monitoring.withColumn("step", F.when(F.col("timestamp").isNull(), step).otherwise(0))
    # a block is one row with a full time and the rows after it without one
    block = F.count("timestamp").over(in_file)
    monitoring = monitoring.withColumn("block", block)

    # full time = start of the block plus the seconds since then
    in_block = Window.partitionBy("_source_path", "block").orderBy("_message_index")
    block_start = F.unix_timestamp(F.first("timestamp").over(in_block))
    steps_so_far = F.sum("step").over(in_block)
    monitoring = monitoring.withColumn("full_time", F.timestamp_seconds(block_start + steps_so_far))
    monitoring = monitoring.withColumn("time_source", F.when(F.col("timestamp").isNull(), F.lit("reconstructed")).otherwise(F.lit("device")))

    monitoring = monitoring.drop("low", "step", "block", "timestamp", "timestamp_16")

    return monitoring
