from collections.abc import Callable

from nicegui import app, run, ui
import pandas as pd

from label_watch.compare import run_comparisons
from label_watch.database_reader import (
    add_tracked_drugs,
    create_option,
    get_available_fields,
    read_all_options,
    read_records,
    read_tracked_drugs,
    remove_tracked_drug,
)
from label_watch.snapshots import create_snapshots_for_product_ids

_initial_selection_df: pd.DataFrame | None = None
_initial_records_by_set_id: dict[str, dict] = {}
_open_select_on_start: bool = False


def records_to_dataframe(records: list[dict]) -> pd.DataFrame:
    """Convert raw dataset records into a display DataFrame for the selection grid."""
    rows = []
    for record in records:
        openfda = record.get("openfda", {}) if isinstance(record.get("openfda"), dict) else {}

        def _fmt(val) -> str:
            if isinstance(val, list):
                return ", ".join(str(x) for x in val if x is not None and str(x).strip())
            return str(val or "")

        rows.append(
            {
                "set_id": record.get("set_id", ""),
                "brand_name": _fmt(openfda.get("brand_name") or record.get("brand_name")),
                "generic_name": _fmt(openfda.get("generic_name") or record.get("generic_name")),
                "manufacturer": _fmt(
                    openfda.get("manufacturer_name") or record.get("manufacturer")
                ),
                "dosage_form": _fmt(openfda.get("dosage_form") or record.get("dosage_form")),
                "route": _fmt(openfda.get("route") or record.get("route")),
            }
        )
    return pd.DataFrame(rows)


def _render_nav(active: str) -> None:
    """Render shared navigation header across all WebGUI routes."""
    with ui.header().classes("items-center justify-between bg-slate-800 text-white px-6 py-3"):
        ui.label("LabelWatch").classes("text-lg font-bold tracking-wide")
        with ui.row().classes("gap-2"):
            for label, path in [
                ("Monitored Labels", "/"),
                ("Select Labels", "/select"),
                ("Tracking Options", "/options"),
                ("Exit to CLI", "/exit"),
            ]:
                btn = ui.button(label, on_click=lambda p=path: ui.navigate.to(p)).props("flat")
                if active == path:
                    btn.classes("bg-slate-600 text-white")
                else:
                    btn.classes("text-slate-200")


async def add_new_option(on_saved: Callable | None = None) -> None:
    with ui.dialog() as new_option_dialog, ui.card().classes("min-w-[28rem]"):
        ui.label("Create New Option").classes("text-xl font-bold mb-1")
        ui.label("Choose a name and select the fields you want to monitor for changes.").classes(
            "text-sm text-gray-500 mb-3"
        )

        option_name = ui.input(
            "Option Name",
            placeholder="Enter a name for the new option",
        ).classes("w-full")

        selection = (
            ui.select(
                options=get_available_fields(),
                label="Select sections to monitor",
                multiple=True,
                with_input=True,
                value=[],
            )
            .props("use-chips")
            .classes("w-full")
        )

        def on_create_option() -> None:
            name = (option_name.value or "").strip()
            selected_fields = list(selection.value or [])

            if not name:
                ui.notify("Please enter an option name.", type="warning")
                return
            if not selected_fields:
                ui.notify("Please select at least one field.", type="warning")
                return

            create_option(name, selected_fields)
            new_option_dialog.close()
            ui.notify(f"Saved option '{name}'.", type="positive")
            if on_saved:
                on_saved()

        with ui.row().classes("gap-2 mt-4"):
            ui.button("Confirm", on_click=on_create_option)
            ui.button("Cancel", on_click=new_option_dialog.close).props("flat")

    new_option_dialog.open()


async def show_selected(
    grid: ui.aggrid,
    save_selected: Callable,
    get_options: Callable,
    create_snapshots: Callable,
) -> None:
    rows = await grid.get_selected_rows()
    selected_set_ids = list(dict.fromkeys(row["set_id"] for row in rows if row.get("set_id")))

    if not selected_set_ids:
        ui.notify("Please select at least one drug.", type="warning")
        return

    options = get_options()
    checkbox_map: dict[int, ui.checkbox] = {}

    def on_checkbox_change(option_id: int, checked: bool) -> None:
        if checked:
            for other_id, checkbox in checkbox_map.items():
                if other_id != option_id:
                    checkbox.value = False
        elif not any(cb.value for cb in checkbox_map.values()):
            checkbox_map[option_id].value = True

    with ui.dialog() as tracking_dialog, ui.card().classes("min-w-[28rem]"):
        ui.label("Select Fields to Track").classes("text-xl font-bold mb-1")
        ui.label(f"{len(selected_set_ids)} drug(s) selected. Choose tracking options:").classes(
            "text-sm text-gray-500 mb-3"
        )

        if not options:
            ui.label("No tracking options found. Create a new option first.")

        for index, opt in enumerate(options):
            fields = opt.get("list_of_options") or []
            preview = ", ".join(fields[:8])
            if len(fields) > 8:
                preview += f" ... (+{len(fields) - 8} more)"

            with ui.row().classes("items-start gap-3 w-full py-1"):
                cb = ui.checkbox(
                    value=(index == 0),
                    on_change=lambda e, oid=opt["id"]: on_checkbox_change(oid, e.value),
                )
                checkbox_map[opt["id"]] = cb
                with ui.column().classes("gap-0 flex-1"):
                    ui.label(opt["name"]).classes("font-semibold")
                    ui.label(preview).classes("text-xs text-gray-500")

        def on_confirm() -> None:
            selected_option_ids = [
                option_id for option_id, checkbox in checkbox_map.items() if checkbox.value
            ]
            if not selected_option_ids:
                ui.notify("Please select at least one tracking option.", type="warning")
                return

            try:
                product_ids = save_selected(selected_set_ids, selected_option_ids)
                create_snapshots(product_ids)
            except Exception as exc:
                ui.notify(f"Failed to save drugs: {exc}", type="negative")
                raise

            tracking_dialog.close()
            ui.notify(
                f"Successfully tracked {len(product_ids)} drug(s). Snapshots created!",
                type="positive",
            )

        with ui.row().classes("mt-4 gap-2"):
            ui.button("Confirm", on_click=on_confirm)
            ui.button("Add New Option", on_click=lambda: add_new_option()).props("flat")
            ui.button("Cancel", on_click=tracking_dialog.close).props("flat")

    tracking_dialog.open()


@ui.page("/")
def monitored_labels_page() -> None:
    global _open_select_on_start
    if _open_select_on_start:
        _open_select_on_start = False
        ui.navigate.to("/select")
        return

    _render_nav("/")
    with ui.column().classes("w-full max-w-6xl mx-auto p-6 gap-4"):
        with ui.row().classes("w-full items-center justify-between"):
            ui.label("Monitored Labels").classes("text-2xl font-bold")
            with ui.row().classes("gap-2"):
                compare_btn = ui.button("Run Comparison Now", icon="sync")
                ui.button(
                    "Add Labels", icon="add", on_click=lambda: ui.navigate.to("/select")
                ).props("outline")

        status_label = ui.label("").classes("text-sm text-gray-600")
        list_container = ui.column().classes("w-full gap-2")

        def refresh_list() -> None:
            list_container.clear()
            drugs = read_tracked_drugs()
            with list_container:
                if not drugs:
                    ui.label("No tracked drugs yet. Go to 'Select Labels' to add some.").classes(
                        "text-gray-500 italic"
                    )
                    return

                for drug in drugs:
                    pid = drug["product_id"]
                    sections = ", ".join(drug.get("monitored_sections") or [])
                    with ui.card().classes("w-full"):
                        with ui.row().classes("w-full items-center justify-between"):
                            with ui.column().classes("gap-1"):
                                ui.label(
                                    f"#{pid} — {drug.get('brand_name') or 'Unknown'} "
                                    f"({drug.get('generic_name') or 'N/A'})"
                                ).classes("font-semibold text-base")
                                ui.label(
                                    f"Set ID: {drug['set_id']} | Version: {drug.get('version') or '-'} | "
                                    f"Effective: {drug.get('effective_time') or '-'}"
                                ).classes("text-xs text-gray-500")
                                ui.label(f"Sections: {sections}").classes("text-xs text-gray-600")

                            def on_remove(product_id: int = pid) -> None:
                                remove_tracked_drug(product_id=product_id)
                                ui.notify(f"Removed drug #{product_id}", type="info")
                                refresh_list()

                            ui.button("Remove", color="negative", on_click=on_remove).props(
                                "flat dense"
                            )

        async def on_compare() -> None:
            compare_btn.disable()
            status_label.text = "Polling openFDA and comparing monitored labels..."
            try:
                results = await run.io_bound(run_comparisons)
                changed = sum(1 for r in results if r["changes_count"] > 0)
                status_label.text = (
                    f"Compared {len(results)} drug(s); {changed} had label changes."
                )
                ui.notify("Comparison complete and database updated.", type="positive")
                refresh_list()
            except Exception as exc:
                status_label.text = f"Comparison failed: {exc}"
                ui.notify(f"Comparison failed: {exc}", type="negative")
            finally:
                compare_btn.enable()

        compare_btn.on_click(on_compare)
        refresh_list()


@ui.page("/exit")
def exit_page() -> None:
    app.shutdown()


@ui.page("/select")
def select_labels_page() -> None:
    _render_nav("/select")
    with ui.column().classes("w-full max-w-6xl mx-auto p-6 gap-4"):
        ui.label("Select Labels to Track").classes("text-2xl font-bold")

        with ui.row().classes("w-full gap-3 items-end"):
            brand_input = ui.input("Brand Name", placeholder="e.g. Ibuprofen").classes("flex-1")
            generic_input = ui.input("Generic Name", placeholder="e.g. IBUPROFEN").classes(
                "flex-1"
            )
            mfr_input = ui.input("Manufacturer", placeholder="Optional").classes("flex-1")
            search_btn = ui.button("Search", icon="search")

        initial_df = (
            _initial_selection_df
            if _initial_selection_df is not None
            else pd.DataFrame(
                columns=[
                    "set_id",
                    "brand_name",
                    "generic_name",
                    "manufacturer",
                    "dosage_form",
                    "route",
                ]
            )
        )
        records_cache: dict[str, dict] = dict(_initial_records_by_set_id)

        grid = ui.aggrid.from_pandas(initial_df).classes("w-full h-96")
        grid.options["rowSelection"] = "multiple"
        if grid.options.get("columnDefs"):
            grid.options["columnDefs"][0]["checkboxSelection"] = True
            grid.options["columnDefs"][0]["headerCheckboxSelection"] = True
        grid.update()

        def on_search() -> None:
            brand = (brand_input.value or "").strip() or None
            generic = (generic_input.value or "").strip() or None
            mfr = (mfr_input.value or "").strip() or None
            if not any([brand, generic, mfr]):
                ui.notify("Enter at least one search filter.", type="warning")
                return
            records = read_records(manufacturer=mfr, brand_name=brand, generic_name=generic)
            records_cache.clear()
            for r in records:
                if r.get("set_id"):
                    records_cache[r["set_id"]] = r
            df = records_to_dataframe(records)
            grid.options["rowData"] = df.to_dict("records")
            grid.update()
            ui.notify(f"Found {len(records)} record(s).", type="info")

        search_btn.on_click(on_search)

        def save_selected_records(set_ids: list[str], option_ids: list[int]) -> list[int]:
            items = [
                records_cache[sid] if sid in records_cache else sid
                for sid in dict.fromkeys(set_ids)
            ]
            return add_tracked_drugs(items, option_ids=option_ids)

        async def on_track_click() -> None:
            await show_selected(
                grid,
                save_selected_records,
                read_all_options,
                create_snapshots_for_product_ids,
            )

        ui.button("Track Selected", on_click=on_track_click).classes("mt-2")


@ui.page("/options")
def options_page() -> None:
    _render_nav("/options")
    with ui.column().classes("w-full max-w-4xl mx-auto p-6 gap-4"):
        with ui.row().classes("w-full items-center justify-between"):
            ui.label("Tracking Options").classes("text-2xl font-bold")
            new_btn = ui.button("New Option", icon="add")

        options_container = ui.column().classes("w-full gap-2")

        def refresh_options() -> None:
            options_container.clear()
            with options_container:
                for opt in read_all_options():
                    with ui.card().classes("w-full"):
                        ui.label(opt["name"]).classes("font-semibold")
                        ui.label(", ".join(opt.get("list_of_options") or [])).classes(
                            "text-xs text-gray-600"
                        )

        new_btn.on_click(lambda: add_new_option(on_saved=refresh_options))
        refresh_options()


@app.get("/api/tracked")
def api_tracked() -> list[dict]:
    return read_tracked_drugs()


@app.post("/api/compare")
def api_compare() -> list[dict]:
    results = run_comparisons()
    return [{**r, "report_path": str(r["report_path"])} for r in results]


def launch_gui(
    port: int = 8082,
    initial_records: list[dict] | None = None,
) -> None:
    """Launch the unified NiceGUI application with full routing."""
    global _initial_selection_df, _initial_records_by_set_id, _open_select_on_start
    if initial_records is not None:
        _initial_records_by_set_id = {r["set_id"]: r for r in initial_records if r.get("set_id")}
        _initial_selection_df = records_to_dataframe(initial_records)
        _open_select_on_start = True
    else:
        _initial_records_by_set_id = {}
        _initial_selection_df = None
        _open_select_on_start = False
    ui.run(port=port, reload=False, title="LabelWatch")


def renderGrid(
    df: pd.DataFrame,
    save_selected: Callable | None = None,
    get_options: Callable | None = None,
    create_snapshots: Callable | None = None,
    port: int = 8082,
) -> None:
    """Backwards-compatible wrapper that opens the routed WebGUI on /select."""
    global _initial_selection_df
    _initial_selection_df = df
    ui.run(port=port, reload=False, title="LabelWatch")
