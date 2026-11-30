import json
from sqlite3 import Time
from zipfile import Path
from datetime import datetime

from config.config import comparisons_folder, snapshot_template
from label_watch.database_reader import get_drug_monitored_sections, get_tracked_drugs

comp_folder_path = comparisons_folder


def constructMetaDataIntoJson(
    set_id: str,
    generic_name: str,
    brand_name: str,
    product_id: str,
    id: str,
    effectiveTime: str,
    fetched_at: str,
):
    metadata = {
        "set_id": set_id,
        "generic_name": generic_name,
        "brand_name": brand_name,
        "product_id": product_id,
        "id": id,
        "effective_time": effectiveTime,
        "fetched_at": fetched_at,
    }
    return metadata


def createNewFile(
    set_id: str,
    generic_name: str,
    brand_name: str,
    product_id: str,
    id: str,
    effectiveTime: str,
    fetched_at: str,
    trackedFieldsAndValues: dict,
):
    new_file_path = comp_folder_path / f"{set_id}_{generic_name}_{brand_name}_{product_id}"
    new_file_path.mkdir(parents=True, exist_ok=True)
    new_file_path = (
        new_file_path / f"{set_id}_{generic_name}_{brand_name}_{product_id}_{fetched_at}.json"
    )

    template = Path(snapshot_template).read_text(encoding="utf-8")

    metadata = constructMetaDataIntoJson(
        set_id, generic_name, brand_name, product_id, id, effectiveTime, fetched_at
    )

    with open(new_file_path.__str__(), "ab") as f:
        content = template.format(
            **metadata,
            tracked_fields=json.dumps(trackedFieldsAndValues, indent=4, ensure_ascii=False),
        )
        f.write_text(content, encoding="utf-8")


def createNewFileUsingProductIds(product_ids: list[int]):
    for x in product_ids:
        drug_metadata = get_tracked_drugs(product_ids=[x])[0]
        get_json_data = get_drug_monitored_sections(product_id=x)

        createNewFile(
            drug_metadata["set_id"],
            drug_metadata["generic_name"],
            drug_metadata["brand_name"],
            drug_metadata["product_ndc"],
            drug_metadata["product_id"],
            drug_metadata["effective_time"],
            datetime.now().strftime("%Y-%m-%d_%H-%M-%S"),
            get_json_data,
        )
