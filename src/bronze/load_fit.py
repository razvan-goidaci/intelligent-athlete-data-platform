from pathlib import Path
from datetime import datetime, timezone
from collections import defaultdict

from delta import configure_spark_with_delta_pip
from pyspark.sql import SparkSession

from fit_to_rows import file_to_rows, BRONZE_FIT_TABLES

BATCH_SIZE = 100
FIT_DIR = Path("data/raw/fit")
BRONZE_PATH = Path("data/bronze")

def create_spark():
    """Start a local Spark session with Delta Lake enabled."""
    builder = (
        SparkSession.builder
        .appName("bronze_fit")
        .master("local[*]")
        .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension")
        .config("spark.sql.catalog.spark_catalog", "org.apache.spark.sql.delta.catalog.DeltaCatalog")
    )
    spark = configure_spark_with_delta_pip(builder).getOrCreate()
    spark.sparkContext.setLogLevel("ERROR")
    return spark


if __name__ == "__main__":

    spark = create_spark()
    load_time = datetime.now(timezone.utc)
    fit_files = sorted(FIT_DIR.glob("*.fit"))[::50]

    for start in range(0, len(fit_files), BATCH_SIZE):
        batch_files = fit_files[start: start + BATCH_SIZE]

        rows_by_table = defaultdict(list)

        for fit_file in batch_files:
            fit_rows = file_to_rows(fit_file, export_sha256="test", loaded_at=load_time)
            
            for table_name, table_rows in fit_rows.items():
                rows_by_table[table_name].extend(table_rows)

        for table_name in rows_by_table:
            df = spark.createDataFrame(rows_by_table[table_name])
            df.write.format("delta").mode("append").option("mergeSchema", "true").save(str(BRONZE_PATH / table_name))

        print(f"{start + len(batch_files)} / {len(fit_files)} files done", end="\r", flush=True)
        
    print()

    for table_name in sorted(BRONZE_FIT_TABLES):
        table = spark.read.format("delta").load(str(BRONZE_PATH / table_name))
        print(table_name, table.count())
    spark.stop()