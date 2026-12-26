import sys

sys.path.insert(0, "src")
from spark_session import create_spark

from pyspark.sql import functions as F

from verify_silver import VERIFY_TABLES

if __name__ == "__main__":
    spark = create_spark()

    quality_issues = spark.read.format("delta").load("data/silver/quality_issues")

    # 1. how many of each problem, per table
    by_type = quality_issues.groupBy("table_name", "issue_type", "action").count()
    by_type.show(30)
    by_type.coalesce(1).write.mode("overwrite").option("header", True).csv("data/reports/by_type")

    # 2. how heavily each table is affected, compared with its number of Bronze rows
    by_table = quality_issues.groupBy("table_name").count().withColumnRenamed("count", "issues")

    # the Bronze row count of each table, under its Silver name
    bronze_counts = []
    for bronze_table, silver_table, key_columns in VERIFY_TABLES:
        bronze = spark.read.format("delta").load(f"data/bronze/{bronze_table}")
        bronze_counts.append((silver_table, bronze.count()))

    bronze_sizes = spark.createDataFrame(bronze_counts, "table_name string, bronze_rows long")

    by_table = by_table.join(bronze_sizes, "table_name", "left")
    by_table = by_table.withColumn("issues_per_100_rows", F.round(F.col("issues") / F.col("bronze_rows") * 100, 2))
    by_table = by_table.orderBy(F.desc("issues_per_100_rows"))

    by_table.show()
    by_table.coalesce(1).write.mode("overwrite").option("header", True).csv("data/reports/by_table")

    # 3. what Silver did with the data: removed, emptied, kept as a status or only flagged
    action = F.col("action")
    outcome = (
        F.when(action.isin("dropped", "kept_later_file"), "removed")
        .when(action == "set_null", "value_emptied")
        .when(action == "stored_as_status", "kept_as_status")
        .otherwise("kept_flagged")
    )
    with_outcome = quality_issues.withColumn("outcome", outcome)
    by_outcome = with_outcome.groupBy("outcome").count().orderBy(F.desc("count"))

    by_outcome.show()
    by_outcome.coalesce(1).write.mode("overwrite").option("header", True).csv("data/reports/by_outcome")

    # 4. problems over time, by month and type (stays local: it shows when the watch was worn)
    with_month = quality_issues.withColumn("month", F.date_format("event_time_utc", "yyyy-MM"))
    by_month = with_month.groupBy("month", "issue_type").count().orderBy("month", "issue_type")

    by_month.show(300)
    by_month.coalesce(1).write.mode("overwrite").option("header", True).csv("data/reports/by_month")

    spark.stop()