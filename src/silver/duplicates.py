from pyspark.sql import functions as F
from pyspark.sql import Window

def number_copies(readings, key_columns, files):
    """Return the readings with a copy_number column, where 1 is the copy to keep: the one from the file written last."""
    files = files.select("_source_path", "time_created")

    joined = readings.join(files, "_source_path", "left")
    matches = Window.partitionBy(key_columns).orderBy(F.col("time_created").desc(), F.col("_source_path").desc(), F.col("_message_index").desc())
    joined = joined.withColumn("copy_number", F.row_number().over(matches))

    joined = joined.drop("time_created")

    return joined

def add_kind(monitoring, value_columns):
    """Return the monitoring rows with a kind column, naming the value columns that are filled in, such as ascent+descent."""
    labels = []
    for column_name in value_columns:
        column = F.col(column_name)
        labels.append(F.when(column.isNotNull(), F.lit(column_name)))

    kind = F.concat_ws("+", *labels)
    monitoring = monitoring.withColumn("kind", kind)

    return monitoring
