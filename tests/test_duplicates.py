from pyspark.sql import functions as F

from spark_session import create_spark
from duplicates import number_copies

readings = [
    ("2025-07-01 10:00:00", 35, "file_b", 1),
    ("2025-07-01 10:00:00", 38, "file_a", 1),
]

files = [
    ("file_b", "2025-07-01"),
    ("file_a", "2025-07-02"),
]

READING_COLUMNS = "time_utc string, stress_level_value int, _source_path string, _message_index int"
FILE_COLUMNS = "_source_path string, time_created string"

def test_keeps_the_copy_from_the_later_file():
    spark = create_spark()

    readings_table = spark.createDataFrame(readings, READING_COLUMNS)
    files_table = spark.createDataFrame(files, FILE_COLUMNS)

    numbered = number_copies(readings_table, "time_utc", files_table)
    kept = numbered.filter(F.col("copy_number") == 1).first()

    assert kept["stress_level_value"] == 38