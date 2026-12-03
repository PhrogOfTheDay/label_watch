from pathlib import Path

from label_watch.snapshots import create_snapshots_for_product_ids, generate_snapshot


def createNewFileUsingProductIds(product_ids: list[int]) -> list[Path]:
    return create_snapshots_for_product_ids(product_ids)
