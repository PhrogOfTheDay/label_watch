from multiprocessing import get_context
from typing import Annotated

from InquirerPy import inquirer
import questionary
import typer

from label_watch.compare import run_comparisons
from label_watch.database_reader import (
    add_tracked_drug,
    create_option,
    fetch_tracked_field_values,
    filter_records_by_dosage_form,
    get_available_fields,
    get_preferences,
    read_all_brand_names,
    read_all_generic_names,
    read_all_manufacturers,
    read_all_options,
    read_dosage_forms,
    read_records,
    read_tracked_drugs,
    update_preference_value,
)
from label_watch.gui import launch_gui
from label_watch.snapshots import generate_snapshot


def open_gui(initial_records=None):
    ctx = get_context("spawn")

    process = ctx.Process(
        name="MainProcess",  # Important change
        target=launch_gui,
        kwargs={
            "port": 8082,
            "initial_records": initial_records,
        },
    )

    process.start()
    process.join()

    if process.exitcode != 0:
        typer.echo(f"GUI exited with code {process.exitcode}")


app = typer.Typer(no_args_is_help=True)


@app.command()
def select_labels():
    """Search for drug labels by brand/generic name and manufacturer to track."""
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

    typer.echo(f"Opening WebGUI for {len(returned_records)} matching record(s)...")
    open_gui(initial_records=returned_records)
    start()


@app.command(name="add_labels")
def add_labels_to_monitor(
    set_label: Annotated[str, "The set_id of the label you want to monitor"],
):
    """Directly add a label by set_id to your monitoring list."""
    product_id = add_tracked_drug(set_id=set_label)
    typer.echo(f"Added label {set_label} as tracked drug #{product_id}.")


@app.command()
def tracked():
    """List all currently monitored drug labels."""
    drugs = read_tracked_drugs()
    if not drugs:
        typer.echo("No tracked drugs found.")
        return
    for d in drugs:
        typer.echo(
            f"#{d['product_id']} | {d.get('brand_name') or 'Unknown'} "
            f"({d.get('generic_name') or 'N/A'}) | set_id={d['set_id']} | "
            f"v{d.get('version') or '-'} | effective={d.get('effective_time') or '-'}"
        )


@app.command(name="compare")
def compare_labels():
    """Check for changes in monitored labels by polling openFDA and generating comparison reports."""
    run_comparisons()


def change_preferences():
    typer.echo("Current Preferences:")
    preferences = get_preferences()

    for pref in preferences:
        typer.echo(
            f"- {pref['option_id']}: {pref['option_value']}\n Description: {pref.get('option_description', 'No description available')}\n"
        )
    typer.echo("What preference value should you like to change?")
    while True:
        choice = inquirer.fuzzy(
            message="Select a preference to change:",
            choices=[pref["option_id"] for pref in preferences] + ["Exit"],
        ).execute()
        if choice == "Exit":
            break
        else:
            selected_pref = next(
                (pref for pref in preferences if pref["option_id"] == choice), None
            )
            if selected_pref:
                new_value = questionary.text(
                    f"Enter new value for {selected_pref['option_id']} (current: {selected_pref['option_value']}):"
                ).ask()
                if new_value:
                    update_preference_value(selected_pref["option_id"], new_value)
                    typer.echo(f"Updated {selected_pref['option_id']} to {new_value}.")
                else:
                    typer.echo("No value entered, preference not changed.")
            else:
                typer.echo("Selected preference not found.")
    start()


@app.command()
def start():
    typer.echo("Welcome to LabelWatch!")
    typer.echo("Monitor pharmaceutical drug label changes via CLI or WebGUI.\n")

    while True:
        choice = inquirer.fuzzy(
            message="Select an option to proceed",
            choices=[
                "1. Add new labels to monitor",
                "2. Check for changes in monitored labels",
                "3. View monitored labels",
                "4. Change Preferences",
                "5. Launch WebGUI",
                "6. Exit",
            ],
        ).execute()[:1]

        if choice == "1":
            select_labels()
        elif choice == "2":
            run_comparisons()
        elif choice == "3":
            tracked()
        elif choice == "4":
            change_preferences()
        elif choice == "5":
            open_gui()
            pass
        elif choice == "6":
            break


if __name__ == "__main__":
    start()
