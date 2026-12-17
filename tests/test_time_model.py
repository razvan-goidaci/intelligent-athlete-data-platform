from spark_session import create_spark
from time_model import add_wellness_offset

COLUMNS = "wellnessStartTimeGmt string, wellnessStartTimeLocal string, wellnessEndTimeGmt string"


def test_romania_summer_is_plus_180():
    spark = create_spark()
    days = spark.createDataFrame(
        [("2025-06-30T21:00:00.0", "2025-07-01T00:00:00.0", "2025-07-01T21:00:00.0")],
        COLUMNS,
    )

    result = add_wellness_offset(days).first()

    assert result["offset_minutes"] == 180

def test_NY_in_summer():
    spark = create_spark()
    days = spark.createDataFrame(
        [("2025-07-01T04:00:00.0", "2025-07-01T00:00:00.0", "2025-07-02T04:00:00.0")],
        COLUMNS,
    )

    result = add_wellness_offset(days).first()

    assert result["offset_minutes"] == -240

def test_day_with_no_time():
    spark = create_spark()
    days = spark.createDataFrame(
        [(None, None, None)],
        COLUMNS,
    )

    result = add_wellness_offset(days).first()

    assert result["offset_minutes"] is None