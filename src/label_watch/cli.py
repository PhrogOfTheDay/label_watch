from typing import Annotated

from InquirerPy import inquirer
import pandas as pd
import questionary
import typer

from label_watch.compare import run_comparisons
from label_watch.database_reader import (
    add_tracked_drug,
    add_tracked_drugs,
    create_option,
    fetch_tracked_field_values,
    filter_records_by_dosage_form,
    get_available_fields,
    read_all_brand_names,
    read_all_generic_names,
    read_all_manufacturers,
    read_all_options,
    read_dosage_forms,
    read_records,
)
from label_watch.file_handler import createNewFileUsingProductIds
from label_watch.gui import renderGrid
from label_watch.snapshots import generate_snapshot

app = typer.Typer(no_args_is_help=True)


@app.command()
def start():
    """
    START
    """
    typer.echo("Welcome to LabelWatch")


@app.command()
def select_labels():
    """
    Use this function to select the set id you want to monitor by searching by drug name and company name
    """
    selected = questionary.select(
        "How do you want to search for the drug of your interest ?",
        choices=["Brand Name", "Generic Drug Name"],
    ).ask()

    selected_drug, selected_generic_drug = None, None
    if selected == "Brand Name":
        brand_names = read_all_brand_names()
        selected_drug = inquirer.fuzzy(
            message="Search for a drug by its brand name: ", choices=brand_names
        ).execute()

    else:
        generic_drug_names = read_all_generic_names()
        selected_generic_drug = inquirer.fuzzy(
            message="Search for a drug by its generic name:", choices=generic_drug_names
        ).execute()

    company_names = read_all_manufacturers(
        brand_name=selected_drug,
        generic_name=selected_generic_drug,
    )
    if not company_names:
        typer.echo("No manufacturers found matching the selected drug.")
        return

    selected_company_name = inquirer.fuzzy(
        message="Select a manufacturer:", choices=company_names
    ).execute()

    select_labels_phase2(
        selected_company=selected_company_name,
        selected_drug=selected_drug,
        selected_generic_drug=selected_generic_drug,
    )


def select_labels_phase2(
    selected_company: str,
    selected_drug: str | None = None,
    selected_generic_drug: str | None = None,
):
    returned_records = read_records(
        manufacturer=selected_company,
        brand_name=selected_drug,
        generic_name=selected_generic_drug,
    )
    if not returned_records:
        typer.echo("No records found matching your query.")
        return

    if len(returned_records) == 1:
        typer.echo("Only one record found; adding to tracked set ids.")
        record = returned_records[0]

        # --- Pick or create a tracking option (mirrors the web GUI) ---
        options = read_all_options()
        option_names = [opt["name"] for opt in options]
        choice = questionary.select(
            "Select a tracking option:",
            choices=option_names + ["Create New Option"],
        ).ask()

        if choice == "Create New Option":
            new_name = questionary.text("Enter a name for the new option:").ask()
            available_fields = get_available_fields()
            chosen_fields = questionary.checkbox(
                "Select fields to track (space to toggle):",
                choices=available_fields,
            ).ask()
            if not chosen_fields:
                typer.echo("No fields selected, aborting.")
                return
            option_id = create_option(new_name, chosen_fields)
            tracked_fields = chosen_fields
        else:
            selected_option = next(o for o in options if o["name"] == choice)
            option_id = selected_option["id"]
            tracked_fields = selected_option["list_of_options"]

        product_id = add_tracked_drug(record=record, option_ids=[option_id])

        tracked_data = fetch_tracked_field_values(record["set_id"], tracked_fields)
        snapshot_path = generate_snapshot(record, tracked_data, product_id=product_id)
        typer.echo(f"Snapshot created at {snapshot_path}")
        return

    available_dosage_forms = read_dosage_forms(returned_records)
    if len(available_dosage_forms) > 1:
        selected_dosage_form = inquirer.fuzzy(
            message="Select the dosage form you want to monitor",
            choices=available_dosage_forms + ["All"],
        ).execute()
        if selected_dosage_form != "All":
            returned_records = filter_records_by_dosage_form(
                returned_records, selected_dosage_form
            )

    rows = []

    for record in returned_records:
        openfda = record.get("openfda", {})

        rows.append(
            {
                "set_id": record.get("set_id"),
                "id": record.get("id"),
                "version": record.get("version"),
                "effective_time": record.get("effective_time"),
                "brand_name": openfda.get("brand_name", []),
                "manufacturer": openfda.get("manufacturer_name", []),
                "generic_name": openfda.get("generic_name", []),
                "product_ndc": openfda.get("product_ndc", []),
                "package_ndc": openfda.get("package_ndc", []),
                "strength": openfda.get("strength", []),
                "dosage_form": openfda.get("dosage_form", []),
                "route": openfda.get("route", []),
                "product_type": openfda.get("product_type", []),
            }
        )

    df = pd.DataFrame(rows)

    records_by_set_id = {
        record["set_id"]: record for record in returned_records if record.get("set_id")
    }
    display_df = df[
        [
            "set_id",
            "brand_name",
            "generic_name",
            "manufacturer",
            "dosage_form",
            "route",
        ]
    ].copy()
    for column in display_df.columns:
        if column != "set_id":
            display_df[column] = display_df[column].map(
                lambda value: ", ".join(map(str, value)) if isinstance(value, list) else value
            )

    def save_selection(set_ids: list[str], option_ids: list[int]) -> list[int]:
        records = [records_by_set_id[set_id] for set_id in dict.fromkeys(set_ids)]
        return add_tracked_drugs(records, option_ids=option_ids)

    renderGrid(
        display_df,
        save_selection,
        get_options=read_all_options,
        create_snapshots=createNewFileUsingProductIds,
    )


@app.command(name="add_labels")
def add_labels_to_monitor(
    set_label: Annotated[str, "The set label you want the monitoring to be done on"],
):
    """
    Directly add new labels to add to your monitoring list
    If you are unsure about the set label of the drug report you want to monitor use the command select_labels instead
    """


@app.command(name="compare")
def compare_labels():
    """
    Check for changes in monitored labels by polling openFDA and generating comparison reports
    """
    run_comparisons()


def start():
    typer.echo("Welcome to LabelWatch !")
    typer.echo("This application was designed to assist in helping you monitor drug label changes")

    choice = inquirer.fuzzy(
        message="Select an option to proceed",
        choices=[
            "1. Add new labels to monitor",
            "2. Check for changes in monitored labels",
            "3. View monitored labels",
            "4. Go to options",
            "5. Refresh Internal Database (Reccomended on a weekly basis)",
            "5. Exit",
        ],
    ).execute()[0:1]
    if choice == "1":
        select_labels()
    elif choice == "2":
        run_comparisons()


if __name__ == "__main__":
    start()
