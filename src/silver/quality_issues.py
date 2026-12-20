from pyspark.sql import functions as F

def make_issues(bad_rows, table_name, column_name, issue_type, action):
    """Return one quality_issues row for each bad row, with the original value of the column that has the problem."""
    selected = bad_rows.select(
        F.lit(table_name).alias("table_name"),
        F.col("_source_path").alias("source_path"),
        F.col("_message_index").alias("source_index"),
        F.lit(column_name).alias("column_name"),
        F.lit(issue_type).alias("issue_type"),
        F.lit(action).alias("action"),
        F.col(column_name).cast("string").alias("original_value"),
        F.col("time_utc").alias("event_time_utc"),
        F.col("_export_sha256").alias("export_sha256"),
    )

    return selected

def make_row_issues(bad_rows, table_name, issue_type, action):
    """Return one quality_issues row for each bad row, for problems with the whole row instead of one column."""
    selected = bad_rows.select(
        F.lit(table_name).alias("table_name"),
        F.col("_source_path").alias("source_path"),
        F.col("_message_index").alias("source_index"),
        F.lit(None).cast("string").alias("column_name"),
        F.lit(issue_type).alias("issue_type"),
        F.lit(action).alias("action"),
        F.lit(None).cast("string").alias("original_value"),
        F.col("time_utc").alias("event_time_utc"),
        F.col("_export_sha256").alias("export_sha256"),
    )

    return selected
