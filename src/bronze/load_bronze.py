from pathlib import Path
from datetime import datetime, timezone
from collections import defaultdict
import hashlib
import sys

from delta import configure_spark_with_delta_pip
from delta.tables import DeltaTable
from pyspark.sql import SparkSession

from fit_to_rows import file_to_rows, BRONZE_FIT_TABLES
from json_to_rows import json_to_rows, JSON_TABLE_PATTERNS


BATCH_SIZE = 1000
FIT_DIR = Path("data/raw/fit")
JSON_DIR = Path("data/raw/json")
BRONZE_PATH = Path("data/bronze")
EXPORT_ZIP = Path("data/raw/GarminExport.zip")
LOAD_LOG_PATH = str(BRONZE_PATH / "load_log")

def file_sha256(path):
    """Return the SHA-256 hash of a file as text."""
    with open(path, "rb") as file:
        digest = hashlib.file_digest(file, "sha256")

    return digest.hexdigest()

def create_spark():
    """Start a local Spark session with Delta Lake enabled."""
    builder = (
        SparkSession.builder
        .appName("bronze")
        .master("local[*]")
        .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension")
        .config("spark.sql.catalog.spark_catalog", "org.apache.spark.sql.delta.catalog.DeltaCatalog")
        .config("spark.sql.pyspark.inferNestedDictAsStruct.enabled", "true")
    )
    spark = configure_spark_with_delta_pip(builder).getOrCreate()
    spark.sparkContext.setLogLevel("ERROR")
    return spark

def append_tables(spark, rows_by_table):
    """Append each table's rows to its Bronze Delta table.""" 
    for table_name in rows_by_table:
        df = spark.createDataFrame(rows_by_table[table_name])
        df.write.format("delta").mode("append").option("mergeSchema", "true").save(str(BRONZE_PATH / table_name))

if __name__ == "__main__":

    all_tables = [*BRONZE_FIT_TABLES, *JSON_TABLE_PATTERNS, "decode_errors"]
    spark = create_spark()
    load_time = datetime.now(timezone.utc)
    fit_files = sorted(FIT_DIR.glob("*.fit"))
    json_files = sorted(JSON_DIR.glob("*.json"))
    export_sha256 = file_sha256(EXPORT_ZIP)

    if DeltaTable.isDeltaTable(spark, LOAD_LOG_PATH):

        log = spark.read.format("delta").load(LOAD_LOG_PATH)
        matching_loads = log.filter(log.export_sha256 == export_sha256)

        if matching_loads.count() > 0:
            print("The export is already loaded.")
            spark.stop()
            sys.exit()

    for table_name in all_tables:
        table_path = str(BRONZE_PATH / table_name)

        if DeltaTable.isDeltaTable(spark, table_path):
            DeltaTable.forPath(spark, table_path).delete(f"_export_sha256 = '{export_sha256}'")    

    files_with_errors = 0

    for start in range(0, len(fit_files), BATCH_SIZE):
        batch_files = fit_files[start: start + BATCH_SIZE]

        rows_by_table = defaultdict(list)

        for fit_file in batch_files:
            fit_rows = file_to_rows(fit_file, export_sha256 , loaded_at=load_time)

            if "decode_errors" in fit_rows:
                files_with_errors += 1
            
            for table_name, table_rows in fit_rows.items():
                rows_by_table[table_name].extend(table_rows)

        append_tables(spark, rows_by_table)

        print(f"{start + len(batch_files)} / {len(fit_files)} fit files done", end="\r", flush=True)

    print()

    rows_by_table = defaultdict(list)
    json_files_count = 0

    for json_file in json_files:
        json_files_count += 1
        json_rows = json_to_rows(json_file, export_sha256 , loaded_at=load_time)

        for table_name, table_rows in json_rows.items():
                rows_by_table[table_name].extend(table_rows)

        print(f"{json_files_count} / {len(json_files)} json files done", end="\r", flush=True)

    print()   
    append_tables(spark, rows_by_table)


    log_row = {
        "export_sha256": export_sha256,
        "loaded_at": load_time,
        "files_read": len(fit_files) + len(json_files),
        "fit_files_with_errors": files_with_errors
    }

    log_df = spark.createDataFrame([log_row])
    log_df.write.format("delta").mode("append").save(LOAD_LOG_PATH)

    for table_name in sorted([*BRONZE_FIT_TABLES, *JSON_TABLE_PATTERNS]):
        table = spark.read.format("delta").load(str(BRONZE_PATH / table_name))
        print(table_name, table.count())

    spark.read.format("delta").load(LOAD_LOG_PATH).show()

    spark.stop()