import json
from collections import defaultdict
from pathlib import Path
from datetime import datetime, timezone

JSON_TABLE_PATTERNS = {
    "daily_wellness": "UDSFile_",
    "sleep": "_sleepData.json",
    "vo2_max": "ActivityVo2Max_",
    "max_met": "MetricsMaxMetData_",
    "fitness_age": "fitnessAgeData",
    "summarized_activities": "summarizedActivities",
}

def json_to_rows(path, export_sha256, loaded_at):
    """Return {table_name: [row, row, ...]} for one JSON file."""
    rows = defaultdict(list)
    table_name = ""

    # find the table from the file name
    for candidate_table in JSON_TABLE_PATTERNS:

        pattern = JSON_TABLE_PATTERNS[candidate_table]

        if pattern in path.name:
            table_name = candidate_table
            break

    if table_name == "":
        return rows
    
    with open(path) as file:
        data = json.load(file)

    # this file wraps its records in one extra level
    if table_name == "summarized_activities":
        data = data[0]["summarizedActivitiesExport"]

    for record_index, record in enumerate(data):

        # hydration is out of scope
        record.pop("hydration", None)

        defined_fields = {}

        # leave out empty objects, which have no fields to store
        for field_name, value in record.items():
            if value != {}:
                defined_fields[field_name] = value

        row = {
            **defined_fields,
            "_source_path": str(path.relative_to("data/raw")),
            "_record_index": record_index,
            "_loaded_at": loaded_at,
            "_export_sha256": export_sha256
        }

        rows[table_name].append(row)

    return rows

if __name__ == "__main__":

    table_rows_count = dict.fromkeys(JSON_TABLE_PATTERNS, 0)

    for json_file in sorted(Path("data/raw/json").glob("*.json")):

        rows = json_to_rows(json_file, export_sha256="test", loaded_at=datetime.now(timezone.utc))

        for table_name, table_rows in rows.items():
            table_rows_count[table_name] += len(table_rows)

    for table_name, count in table_rows_count.items():
        print(table_name, count)
