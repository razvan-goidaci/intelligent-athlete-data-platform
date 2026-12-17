import sys

sys.path.insert(0, "src")
from spark_session import create_spark

from fit_to_rows import BRONZE_FIT_TABLES
from json_to_rows import JSON_TABLE_PATTERNS
from load_bronze import BRONZE_PATH

if __name__ == "__main__":
    spark = create_spark()

    for table_name in sorted([*BRONZE_FIT_TABLES, *JSON_TABLE_PATTERNS]):
        table = spark.read.format("delta").load(str(BRONZE_PATH / table_name))

        rows = table.count()

        index_column = "_message_index" if table_name in BRONZE_FIT_TABLES else "_record_index"
        keys = table.select("_export_sha256", "_source_path", index_column).distinct().count()
        
        status = "OK" if rows == keys else "DUPLICATES"
        
        print(f"{table_name}: rows={rows} keys={keys} {status}")

    spark.stop()