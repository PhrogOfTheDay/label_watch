from datetime import datetime, timezone
import json
from pathlib import Path

from config.config import comparisons_folder, snapshot_template


def _to_str(val) -> str:
    if isinstance(val, list):
        return ", ".join(str(x) for x in val if x is not None and str(x).strip())
    return str(val or "")


def get_drug_comparisons_folder(
    record: dict, product_id: int | None = None, doc_id: str | None = None
) -> Path:
    openfda = record.get("openfda", {}) if isinstance(record.get("openfda"), dict) else {}
    brand_name = _to_str(openfda.get("brand_name")) or _to_str(record.get("brand_name"))
    manufacturer_name = (
        _to_str(openfda.get("manufacturer_name"))
        or _to_str(record.get("manufacturer_name"))
        or _to_str(record.get("manufacturer"))
    )
    set_id = str(record.get("set_id") or "")
    resolved_doc_id = str(doc_id or record.get("id") or "unknown")
    pid = product_id if product_id is not None else record.get("product_id")

    folder_name = f"{brand_name}_{manufacturer_name}_{set_id}_{resolved_doc_id}_{pid}"
    folder_path = comparisons_folder / folder_name
    folder_path.mkdir(parents=True, exist_ok=True)
    return folder_path


def generate_snapshot(record: dict, tracked_data: dict, product_id: int) -> Path:
    template = snapshot_template.read_text(encoding="utf-8")
    openfda = record.get("openfda", {}) if isinstance(record.get("openfda"), dict) else {}

    brand_name = _to_str(openfda.get("brand_name")) or _to_str(record.get("brand_name"))
    generic_name = _to_str(openfda.get("generic_name")) or _to_str(record.get("generic_name"))
    manufacturer_name = (
        _to_str(openfda.get("manufacturer_name"))
        or _to_str(record.get("manufacturer_name"))
        or _to_str(record.get("manufacturer"))
    )
    set_id = str(record.get("set_id") or "")
    doc_id = str(record.get("id") or "unknown")
    version = str(record.get("version") or "")
    effective_time = str(record.get("effective_time") or "")

    metadata = {
        "brand_name": brand_name,
        "generic_name": generic_name,
        "manufacturer_name": manufacturer_name,
        "set_id": set_id,
        "id": doc_id,
        "version": version,
        "effective_time": effective_time,
        "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
    }

    tracked_json = json.dumps(tracked_data, indent=2, ensure_ascii=False)
    snapshot_content = template.format(
        **metadata,
        tracked_fields=tracked_json,
    )

    folder_path = get_drug_comparisons_folder(record, product_id=product_id, doc_id=doc_id)
    snapshot_file = folder_path / f"{folder_path.name}.md"
    snapshot_file.write_text(snapshot_content, encoding="utf-8")
    return snapshot_file


def create_snapshots_for_product_ids(product_ids: list[int]) -> list[Path]:
    from label_watch.database_reader import (
        fetch_tracked_field_values,
        get_drug_monitored_sections,
        get_tracked_drug,
        read_record_by_set_id,
        update_tracked_drug,
    )

    created_paths = []
    for pid in product_ids:
        drug = get_tracked_drug(product_id=pid)
        if not drug:
            continue
        set_id = drug["set_id"]
        monitored_fields = get_drug_monitored_sections(product_id=pid)
        tracked_data = fetch_tracked_field_values(set_id, monitored_fields)

        record = read_record_by_set_id(set_id) or drug
        doc_id = record.get("id") or drug.get("id") or "unknown"
        version = record.get("version") or drug.get("version") or ""
        effective_time = record.get("effective_time") or drug.get("effective_time") or ""

        update_tracked_drug(
            product_id=pid,
            tracked_info=tracked_data,
            effective_time=effective_time,
            id=doc_id,
            version=version,
        )

        record_with_id = dict(record)
        record_with_id["id"] = doc_id
        record_with_id["version"] = version
        record_with_id["effective_time"] = effective_time

        snap_path = generate_snapshot(record_with_id, tracked_data, product_id=pid)
        created_paths.append(snap_path)

    return created_paths
