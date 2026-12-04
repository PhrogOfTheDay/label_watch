import json
from pathlib import Path

from label_watch import compare, snapshots


def test_folder_naming_homogenized(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(snapshots, "comparisons_folder", tmp_path)

    template = tmp_path / "snapshot_template.md"
    template.write_text(
        "# {brand_name}\n{generic_name}\n{manufacturer_name}\n{set_id}\n{id}\n{version}\n{effective_time}\n{fetched_at}\n```json\n{tracked_fields}\n```\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(snapshots, "snapshot_template", template)

    record = {
        "brand_name": "Ibuprofen",
        "generic_name": "IBUPROFEN",
        "manufacturer_name": "BETTER LIVING BRANDS LLC.",
        "set_id": "set-123",
        "id": "doc-456",
        "version": "1",
        "effective_time": "20240101",
    }
    snap_path = snapshots.generate_snapshot(record, {"warnings": ["Test"]}, product_id=7)
    compare_folder = snapshots.get_drug_comparisons_folder(record, product_id=7)

    expected_name = "Ibuprofen_BETTER LIVING BRANDS LLC._set-123_doc-456_7"
    assert snap_path.parent == compare_folder
    assert compare_folder.name == expected_name
    assert snap_path.name == f"{expected_name}.md"


def test_run_comparisons_detects_changes_when_tracked_info_cleared(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(snapshots, "comparisons_folder", tmp_path)

    snap_tmpl = tmp_path / "snapshot_template.md"
    snap_tmpl.write_text(
        "# {brand_name}\n```json\n{tracked_fields}\n```\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(snapshots, "snapshot_template", snap_tmpl)

    change_tmpl = tmp_path / "change_template.md"
    change_tmpl.write_text(
        "# {brand_name}\n{what_changed_text}\n```json\n{snapshot_json}\n```\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(compare, "change_snapshot_template", change_tmpl)

    drug_state = {
        "product_id": 1,
        "set_id": "set-123",
        "brand_name": "Ibuprofen",
        "generic_name": "IBUPROFEN",
        "manufacturer_name": "ACME PHARMA",
        "id": "doc-456",
        "version": "1",
        "effective_time": "20240101",
        "tracked_info": [],  # Simulates init.py clearing tracked_info
    }

    # Pre-existing snapshot in the homogenized folder (as created when drug was added)
    snapshots.generate_snapshot(drug_state, {"warnings": ["Old warning"]}, product_id=1)

    monkeypatch.setattr(compare, "read_tracked_drugs", lambda: [dict(drug_state)])
    monkeypatch.setattr(
        compare,
        "get_drug_monitored_sections",
        lambda set_id=None, product_id=None: ["warnings", "boxed_warning"],
    )
    monkeypatch.setattr(compare, "read_record_by_set_id", lambda set_id: dict(drug_state))
    monkeypatch.setattr(compare, "get_preference_value", lambda name: "false")
    monkeypatch.setattr(
        compare,
        "poll_openfda_for_drug",
        lambda drug: {
            "set_id": "set-123",
            "id": "doc-456",
            "version": "2",
            "effective_time": "20240201",
            "warnings": ["New warning text"],
            "openfda": {
                "brand_name": ["Ibuprofen"],
                "generic_name": ["IBUPROFEN"],
                "manufacturer_name": ["ACME PHARMA"],
            },
        },
    )

    def fake_update(product_id, tracked_info, effective_time=None, id=None, version=None):
        drug_state["tracked_info"] = json.loads(json.dumps(tracked_info))
        drug_state["version"] = version
        return True

    monkeypatch.setattr(compare, "update_tracked_drug", fake_update)

    # First run after init.py: should detect "warnings" as added
    results = compare.run_comparisons()
    assert len(results) == 1
    assert results[0]["changes_count"] == 1

    expected_folder = tmp_path / "Ibuprofen_ACME PHARMA_set-123_doc-456_1"
    assert results[0]["report_path"].parent == expected_folder
    assert (expected_folder / f"{expected_folder.name}.md").exists()

    # Second run: tracked_info is now populated, should detect 0 changes
    results_second = compare.run_comparisons()
    assert len(results_second) == 1
    assert results_second[0]["changes_count"] == 0
