from datetime import datetime, timezone
import difflib
import json
from pathlib import Path
import re

from config.config import change_snapshot_template, comparisons_folder, snapshot_template
import requests
import typer

from label_watch.database_reader import (
    fetch_tracked_field_values,
    get_drug_monitored_sections,
    get_preference_value,
    read_record_by_set_id,
    read_tracked_drugs,
    update_tracked_drug,
)
from label_watch.snapshots import generate_snapshot
from label_watch.summarizer import summarize_changes


def poll_openfda_for_drug(drug: dict) -> dict | None:
    """
    Polls the openFDA API using identifiers (set_id, route, brand_name, generic_name).
    Returns the first matching drug label record or None if not found.
    """
    base_url = "https://api.fda.gov/drug/label.json"
    set_id = drug.get("set_id")
    route = drug.get("route")
    brand_name = drug.get("brand_name")
    generic_name = drug.get("generic_name")

    # Strategy 1: set_id + route if available
    if set_id and route:
        clean_route = route.split(",")[0].strip()
        if clean_route:
            search_q = f'set_id:"{set_id}" AND openfda.route:"{clean_route}"'
            try:
                resp = requests.get(base_url, params={"search": search_q, "limit": 1}, timeout=15)
                if resp.status_code == 200:
                    results = resp.json().get("results", [])
                    if results:
                        return results[0]
            except Exception:
                pass

    if set_id:
        try:
            resp = requests.get(
                base_url, params={"search": f'set_id:"{set_id}"', "limit": 1}, timeout=15
            )
            if resp.status_code == 200:
                results = resp.json().get("results", [])
                if results:
                    return results[0]
        except Exception:
            pass

    conditions = []
    if brand_name:
        conditions.append(f'openfda.brand_name:"{brand_name}"')
    if generic_name:
        conditions.append(f'openfda.generic_name:"{generic_name}"')
    if conditions:
        search_q = " AND ".join(conditions)
        try:
            resp = requests.get(base_url, params={"search": search_q, "limit": 1}, timeout=15)
            if resp.status_code == 200:
                results = resp.json().get("results", [])
                if results:
                    return results[0]
        except Exception:
            pass

    return None


def extract_tracked_fields_from_label(label_record: dict, monitored_fields: list[str]) -> dict:
    """
    Retrieves values from the openFDA label record ONLY for the monitored fields.
    """
    tracked_data = {}
    openfda = (
        label_record.get("openfda", {}) if isinstance(label_record.get("openfda"), dict) else {}
    )
    for field in monitored_fields:
        if field in label_record:
            tracked_data[field] = label_record[field]
        elif field.startswith("openfda."):
            subfield = field.split(".", 1)[1]
            tracked_data[field] = openfda.get(subfield)
        elif field in openfda:
            tracked_data[field] = openfda.get(field)
        else:
            tracked_data[field] = None
    return tracked_data


def normalize_text_value(val) -> str:
    """
    Normalize field content into text for clean comparisons and diffing.
    Avoids false positives from JSON array serialization vs Python lists.
    """
    if val is None:
        return ""
    if isinstance(val, list):
        return "\n".join(str(x).strip() for x in val if x is not None and str(x).strip())
    if isinstance(val, str):
        v = val.strip()
        if v.startswith("[") and v.endswith("]"):
            try:
                parsed = json.loads(v)
                if isinstance(parsed, list):
                    return "\n".join(
                        str(x).strip() for x in parsed if x is not None and str(x).strip()
                    )
            except Exception:
                pass
        return v
    return str(val).strip()


def detect_field_change(
    field_name: str,
    old_val: any,
    new_val: any,
    prev_version: str,
    curr_version: str,
) -> dict | None:
    norm_old = normalize_text_value(old_val)
    norm_new = normalize_text_value(new_val)

    if norm_old == norm_new:
        return None

    if not norm_old and norm_new:
        change_type = "added"
    elif norm_old and not norm_new:
        change_type = "removed"
    else:
        change_type = "modified"

    old_lines = norm_old.splitlines(keepends=True)
    new_lines = norm_new.splitlines(keepends=True)
    diff = list(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=f"v{prev_version}",
            tofile=f"v{curr_version}",
            lineterm="",
        )
    )
    diff_text = "\n".join(diff) if diff else f"- {norm_old}\n+ {norm_new}"
    formatted_diff = f"```diff\n{diff_text}\n```"

    return {
        "field_name": field_name,
        "change_type": change_type,
        "old_value": norm_old if norm_old else "None",
        "new_value": norm_new if norm_new else "None",
        "formatted_diff": formatted_diff,
    }


def get_drug_comparisons_folder(drug: dict, doc_id: str | None = None) -> Path:
    set_id = drug.get("set_id")
    pid = drug.get("product_id")

    # Look for existing folder matching set_id and product_id
    if comparisons_folder.exists():
        for p in comparisons_folder.iterdir():
            if p.is_dir() and p.name.endswith(f"_{pid}"):
                return p

    # Otherwise create standard folder
    folder_id = doc_id or drug.get("id") or "unknown"
    target = comparisons_folder / f"{set_id}_{folder_id}_{pid}"
    target.mkdir(parents=True, exist_ok=True)
    return target


def extract_json_from_snapshot(snapshot_path: Path) -> dict | None:
    try:
        text = snapshot_path.read_text(encoding="utf-8")
        match = re.search(r"```json\s*(\{.*?\})\s*```", text, re.DOTALL)
        if match:
            return json.loads(match.group(1))
    except Exception:  # noqa: S110
        pass
    return None


def ensure_baseline_snapshot(
    drug: dict, folder: Path, monitored_fields: list[str]
) -> tuple[Path, dict]:
    existing_snaps = sorted(
        [f for f in folder.glob("*.md") if not f.name.startswith("comparison_report_")],
        key=lambda f: f.stat().st_mtime,
    )
    all_reports = sorted(
        folder.glob("comparison_report_*.md"),
        key=lambda f: f.stat().st_mtime,
    )
    set_id = drug["set_id"]
    pid = drug["product_id"]

    # Prefer latest persisted state from database
    if drug.get("tracked_info"):
        if all_reports:
            ref_file = all_reports[-1]
        elif existing_snaps:
            ref_file = existing_snaps[-1]
        else:
            doc_id = drug.get("id") or "unknown"
            record = read_record_by_set_id(set_id) or drug
            record_dict = dict(record)
            record_dict["id"] = doc_id
            record_dict["version"] = drug.get("version") or ""
            record_dict["effective_time"] = drug.get("effective_time") or ""
            ref_file = generate_snapshot(record_dict, drug["tracked_info"], product_id=pid)
        return ref_file, drug["tracked_info"]

    if existing_snaps:
        snap_file = existing_snaps[-1]
        data = extract_json_from_snapshot(snap_file)
        if data:
            return snap_file, data

    # Check root comparisons folder for legacy snapshot files
    root_snaps = sorted(
        comparisons_folder.glob(f"snapshot_{set_id}_*.md"),
        key=lambda f: f.stat().st_mtime,
    )
    if root_snaps:
        root_snap = root_snaps[-1]
        data = extract_json_from_snapshot(root_snap)
        if data:
            doc_id = drug.get("id") or "unknown"
            dest_file = folder / f"{set_id}_{doc_id}_{pid}.md"
            dest_file.write_text(root_snap.read_text(encoding="utf-8"), encoding="utf-8")
            return dest_file, data

    # Query openFDA for initial baseline values (faster than scanning 8GB CSV)
    label_record = poll_openfda_for_drug(drug)
    if label_record:
        tracked_data = extract_tracked_fields_from_label(label_record, monitored_fields)
        doc_id = label_record.get("id") or drug.get("id") or "unknown"
        version = label_record.get("version") or drug.get("version") or ""
        effective_time = label_record.get("effective_time") or drug.get("effective_time") or ""
    else:
        tracked_data = fetch_tracked_field_values(set_id, monitored_fields)
        doc_id = drug.get("id") or "unknown"
        version = drug.get("version") or ""
        effective_time = drug.get("effective_time") or ""

    record = read_record_by_set_id(set_id) or drug
    record_dict = dict(record)
    record_dict["id"] = doc_id
    record_dict["version"] = version
    record_dict["effective_time"] = effective_time

    update_tracked_drug(
        product_id=pid,
        tracked_info=tracked_data,
        effective_time=effective_time,
        id=doc_id,
        version=version,
    )
    snap_file = generate_snapshot(record_dict, tracked_data, product_id=pid)
    return snap_file, tracked_data


def build_comparison_report(
    drug: dict,
    label_record: dict,
    changes: list[dict],
    new_tracked_data: dict,
    prev_version: str,
    curr_version: str,
    prev_snapshot_ref: str,
    curr_snapshot_ref: str,
    monitored_fields: list[str],
) -> str:
    openfda = (
        label_record.get("openfda", {}) if isinstance(label_record.get("openfda"), dict) else {}
    )

    def _join_val(val, fallback=""):
        if isinstance(val, list):
            return ", ".join(str(x) for x in val if x)
        return str(val or fallback)

    brand_name = _join_val(openfda.get("brand_name"), drug.get("brand_name"))
    generic_name = _join_val(openfda.get("generic_name"), drug.get("generic_name"))
    manufacturer_name = _join_val(openfda.get("manufacturer_name"), drug.get("manufacturer_name"))
    set_id = drug.get("set_id") or label_record.get("set_id", "")
    doc_id = label_record.get("id") or drug.get("id", "")
    effective_time = label_record.get("effective_time") or drug.get("effective_time", "")
    fetched_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    # Build What Changed section
    what_changed_parts = [f"**Comparison:** Version {prev_version} → {curr_version}\n"]
    if changes:
        for c in changes:
            what_changed_parts.append(
                f"**Changed Section:** {c['field_name']}\n\n"
                f"**Change Type:** {c['change_type']}\n\n"
                f"**Old Value:** {c['old_value']}\n\n"
                f"**New Value:** {c['new_value']}\n\n"
                f"**Textual Difference:** {c['formatted_diff']}\n"
            )
    else:
        what_changed_parts.append("No changes detected across monitored sections.\n")

    what_changed_text = "\n".join(what_changed_parts)

    snapshot_json = json.dumps(new_tracked_data, indent=2, ensure_ascii=False)
    monitored_text = ", ".join(monitored_fields)
    template = change_snapshot_template.read_text(encoding="utf-8")
    if get_preference_value("Use-AI") == "true":
        report_content = template.format(
            brand_name=brand_name,
            generic_name=generic_name,
            ai_overview=summarize_changes(changes),
            manufacturer_name=manufacturer_name,
            set_id=set_id,
            doc_id=doc_id,
            curr_version=curr_version,
            effective_time=effective_time,
            fetched_at=fetched_at,
            snapshot_json=snapshot_json,
            monitored_text=monitored_text,
            prev_snapshot_ref=prev_snapshot_ref,
            curr_snapshot_ref=curr_snapshot_ref,
            what_changed_text=what_changed_text,
        )
    else:
        report_content = template.format(
            brand_name=brand_name,
            generic_name=generic_name,
            manufacturer_name=manufacturer_name,
            set_id=set_id,
            doc_id=doc_id,
            curr_version=curr_version,
            effective_time=effective_time,
            fetched_at=fetched_at,
            snapshot_json=snapshot_json,
            monitored_text=monitored_text,
            prev_snapshot_ref=prev_snapshot_ref,
            curr_snapshot_ref=curr_snapshot_ref,
            what_changed_text=what_changed_text,
        )
    return report_content


def run_comparisons() -> list[dict]:
    """
    Executes comparison for all tracked drugs in the database:
    1. Fetches all tracked drugs from database.
    2. Polls openFDA for each drug using identifiers (set_id, route, brand_name, generic_name).
    3. Retrieves values ONLY for the fields chosen to track for each drug.
    4. Compares against previous values and produces a report under each drug's folder in comparisons.
    5. Replaces old values in database with updated values from openFDA.
    """
    tracked_drugs = read_tracked_drugs()
    if not tracked_drugs:
        typer.echo("No tracked drugs found in database. Add labels to monitor first.")
        return []

    typer.echo(f"Found {len(tracked_drugs)} tracked drug(s) to compare against openFDA.\n")
    results = []

    for drug in tracked_drugs:
        pid = drug["product_id"]
        set_id = drug["set_id"]
        brand = drug.get("brand_name") or "Unknown Drug"
        monitored_fields = get_drug_monitored_sections(set_id=set_id, product_id=pid)

        typer.echo(f"Checking drug #{pid}: {brand} (set_id: {set_id})")

        # 1. Ensure folder and initial baseline snapshot exist
        folder = get_drug_comparisons_folder(drug)
        baseline_snap_path, old_tracked_data = ensure_baseline_snapshot(
            drug, folder, monitored_fields
        )
        prev_snap_ref = baseline_snap_path.name

        # 2. Identify previous metadata
        prev_version = str(drug.get("version") or "1")

        # 3. Poll openFDA
        label_record = poll_openfda_for_drug(drug)
        if not label_record:
            typer.secho(
                f"  Warning: No matching record returned from openFDA for {brand}.",
                fg=typer.colors.YELLOW,
            )
            continue

        # 4. Retrieve values ONLY for monitored fields
        new_tracked_data = extract_tracked_fields_from_label(label_record, monitored_fields)

        curr_version = str(label_record.get("version") or prev_version)
        new_doc_id = str(label_record.get("id") or drug.get("id") or "") or None
        new_effective_time = (
            str(label_record.get("effective_time") or drug.get("effective_time") or "") or None
        )

        # 5. Detect changes across monitored sections
        changes = []
        for field in monitored_fields:
            old_val = old_tracked_data.get(field)
            new_val = new_tracked_data.get(field)
            diff_result = detect_field_change(field, old_val, new_val, prev_version, curr_version)
            if diff_result:
                changes.append(diff_result)

        # 6. Generate comparison report in drug's folder
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        report_filename = f"comparison_report_{timestamp}.md"
        report_path = folder / report_filename

        report_content = build_comparison_report(
            drug=drug,
            label_record=label_record,
            changes=changes,
            new_tracked_data=new_tracked_data,
            prev_version=prev_version,
            curr_version=curr_version,
            prev_snapshot_ref=prev_snap_ref,
            curr_snapshot_ref=report_filename,
            monitored_fields=monitored_fields,
        )
        report_path.write_text(report_content, encoding="utf-8")

        updated = update_tracked_drug(
            product_id=pid,
            tracked_info=new_tracked_data,
            effective_time=new_effective_time,
            id=new_doc_id,
            version=curr_version,
        )

        if changes:
            typer.secho(
                f"  Differences detected in {len(changes)} section(s)!",
                fg=typer.colors.BRIGHT_YELLOW,
            )
            for c in changes:
                typer.echo(f"    - {c['field_name']} ({c['change_type']})")
        else:
            typer.secho("  No changes detected across monitored sections.", fg=typer.colors.GREEN)

        typer.echo(f"  Comparison report: {report_path}")
        if updated:
            typer.echo("  Database updated with latest values from openFDA.\n")
        else:
            typer.secho(
                f"  Warning: Database row for product_id={pid} was not updated.",
                fg=typer.colors.RED,
            )

        results.append(
            {
                "product_id": pid,
                "set_id": set_id,
                "brand_name": brand,
                "changes_count": len(changes),
                "report_path": report_path,
            }
        )

    typer.secho(
        f"Comparison completed for {len(results)} drug(s).",
        fg=typer.colors.BRIGHT_GREEN,
        bold=True,
    )
    return results


if __name__ == "__main__":
    run_comparisons()
