from datetime import datetime, timezone
import json
from pathlib import Path

from config.config import comparisons_folder, snapshot_template


def generate_snapshot(record: dict, tracked_data: dict, product_id: int) -> Path:
    template = snapshot_template.read_text(encoding="utf-8")
    openfda = record.get("openfda", {})

    metadata = {
        "brand_name": ", ".join(openfda.get("brand_name", [])),
        "generic_name": ", ".join(openfda.get("generic_name", [])),
        "manufacturer_name": ", ".join(openfda.get("manufacturer_name", [])),
        "set_id": record.get("set_id", ""),
        "id": record.get("id", ""),
        "version": record.get("version", ""),
        "effective_time": record.get("effective_time", ""),
        "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
    }

    tracked_json = json.dumps(tracked_data, indent=2, ensure_ascii=False)
    snapshot_content = template.format(
        **metadata,
        tracked_fields=tracked_json,
    )
    new_file_path = Path(comparisons_folder / f"{record['set_id']}_{record['id']}_{product_id}")
    new_file_path.mkdir(parents=True, exist_ok=True)
    new_file_path = new_file_path / f"{record['set_id']}_{record['id']}_{product_id}.md"
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    new_file_path.write_text(snapshot_content, encoding="utf-8")
    return new_file_path
