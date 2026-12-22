from spark_session import create_spark
from impossible_values import set_null_where, foot_speed_impossible

records = [
    (1, "running", 20.0),
    (2, "running", 3.0),
    # unknown activity type: the condition is null, so the speed must be kept
    (3, None, 20.0),
]

RECORD_COLUMNS = "row int, activityType string, enhanced_speed double"

def test_empties_only_impossible_foot_speeds():
    spark = create_spark()

    records_table = spark.createDataFrame(records, RECORD_COLUMNS)
    cleaned = set_null_where(records_table, "enhanced_speed", foot_speed_impossible("enhanced_speed"))
    rows = cleaned.orderBy("row").collect()
    speeds = [row["enhanced_speed"] for row in rows]

    assert speeds == [None, 3.0, 20.0]
