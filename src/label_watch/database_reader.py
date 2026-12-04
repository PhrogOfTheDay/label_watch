from contextlib import contextmanager
import json
from pathlib import Path

from config.config import csv_path, data_dir, duckdb_path
import duckdb
import typer

_db_initialized = False


@contextmanager
def get_connection(write: bool = False):
    """Yield a short-lived DuckDB connection and checkpoint writes on exit."""
    ensure_initialized()
    con = duckdb.connect(duckdb_path.as_posix(), read_only=not write)
    try:
        yield con
        if write:
            con.execute("CHECKPOINT")
    finally:
        con.close()


def ensure_initialized() -> None:
    """Initialize database schema and dataset cache once per process."""
    global _db_initialized
    if _db_initialized:
        return
    _db_initialized = True
    db_existed = duckdb_path.exists()
    duckdb_path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(duckdb_path.as_posix())
    try:
        if not db_existed:
            typer.echo(f"Created new DuckDB database at: {duckdb_path}")
            initialize_db(con)
            typer.echo("Database initialized successfully, cache has been built !")
    finally:
        con.close()


def build_dataset_cache(con: duckdb.DuckDBPyConnection) -> None:
    if not csv_path.is_file():
        raise FileNotFoundError(f"FDA dataset not found: {csv_path}")

    existing = con.execute("""
        SELECT 1
        FROM information_schema.tables
        WHERE table_name = 'final_dataset_cache'
        LIMIT 1
    """).fetchone()

    if existing:
        return

    csv_sql = csv_path.as_posix().replace("'", "''")

    con.execute(f"""
        CREATE TABLE final_dataset_cache AS
        SELECT
            set_id,
            id,
            version,
            effective_time,
            "openfda.brand_name",
            "openfda.generic_name",
            "openfda.manufacturer_name",
            "openfda.product_ndc",
            "openfda.package_ndc",
            "openfda.route",
            "openfda.product_type",
            dosage_forms_and_strengths
        FROM read_csv_auto(
            '{csv_sql}',
            all_varchar=true
        )
    """)


def initialize_db(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(
        """
        CREATE SEQUENCE IF NOT EXISTS option_id_seq START 1;
        CREATE TABLE IF NOT EXISTS options (
            id INTEGER PRIMARY KEY DEFAULT nextval('option_id_seq'), 
            name VARCHAR NOT NULL,
            list_of_options VARCHAR[] NOT NULL
        );
        """
    )
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS preferences (
            option_id VARCHAR NOT NULL PRIMARY KEY,
            option_value VARCHAR NOT NULL,
            option_description VARCHAR,
        );
        """
    )
    con.execute("""
        insert into preferences values('Use-AI', 'false', 'Use AI for summarizing label changes. Can result in reduction in performance based on your computer specifications');
        insert into preferences values('llm_model', 'qwen3:0.6b', 'The language model to use for summarizing label changes.');
        insert into preferences values('explanation_length', '2048', 'The length of the explanation to generate.');
    """)
    con.execute("DELETE FROM options WHERE id NOT IN (SELECT MIN(id) FROM options GROUP BY name);")
    con.execute(
        """
        INSERT INTO options (name, list_of_options)
        SELECT 
            'default_drug_info', 
            ARRAY[
                'boxed_warning', 'contraindications', 'warnings_and_cautions',
                'warnings', 'adverse_reactions', 'drug_interactions',
                'recent_major_changes', 'indications_and_usage',
                'dosage_and_administration', 'dosage_forms_and_strengths',
                'use_in_specific_populations', 'pregnancy',
                'pregnancy_or_breast_feeding', 'pediatric_use', 'geriatric_use'
            ]
        WHERE NOT EXISTS (SELECT 1 FROM options WHERE name = 'default_drug_info');
        """
    )
    con.execute(
        """
        CREATE SEQUENCE IF NOT EXISTS drug_id_seq START 1;
        CREATE TABLE IF NOT EXISTS tracked_drugs (
            product_id INTEGER PRIMARY KEY DEFAULT nextval('drug_id_seq'),
            set_id VARCHAR UNIQUE,
            brand_name VARCHAR,
            generic_name VARCHAR,
            manufacturer_name VARCHAR,
            dosage_form VARCHAR,
            route VARCHAR,
            product_type VARCHAR,
            product_ndc VARCHAR,
            package_ndc VARCHAR,
            effective_time VARCHAR,
            tracked_info JSON,
            id VARCHAR,
            version VARCHAR
        );
        ALTER TABLE tracked_drugs ADD COLUMN IF NOT EXISTS id VARCHAR;
        ALTER TABLE tracked_drugs ADD COLUMN IF NOT EXISTS version VARCHAR;
        """
    )
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS options_drugs (
            option_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            PRIMARY KEY (option_id, product_id)
        );
        """
    )
    has_fk = con.execute(
        """
        SELECT 1
        FROM duckdb_constraints()
        WHERE table_name = 'options_drugs'
          AND constraint_type = 'FOREIGN KEY'
        LIMIT 1
        """
    ).fetchone()
    if has_fk:
        con.execute(
            """
            CREATE TABLE options_drugs_new (
                option_id INTEGER NOT NULL,
                product_id INTEGER NOT NULL,
                PRIMARY KEY (option_id, product_id)
            );
            INSERT INTO options_drugs_new SELECT option_id, product_id FROM options_drugs;
            DROP TABLE options_drugs;
            ALTER TABLE options_drugs_new RENAME TO options_drugs;
            """
        )
    build_dataset_cache(con)


def get_preferences() -> []:
    con = duckdb.connect(duckdb_path.as_posix())
    prefs = []
    try:
        result = con.execute("SELECT * FROM preferences").fetchall()
        for row in result:
            prefs.append(
                {"option_id": row[0], "option_value": row[1], "option_description": row[2]}
            )
    except Exception:
        pass
    return prefs


def get_preference_value(preference_name: str) -> dict | None:
    con = duckdb.connect(duckdb_path.as_posix())
    try:
        result = con.execute(
            "SELECT option_value FROM preferences WHERE option_id = ?", [preference_name]
        ).fetchone()
        if result:
            return result[0]
    except Exception:
        pass
    return None


def _parse_list_str(val: str | None) -> list[str]:
    """Parse a JSON list string into a Python list of strings."""
    if not val:
        return []
    try:
        data = json.loads(val)
        if isinstance(data, list):
            return [str(x).strip() for x in data if x is not None and str(x).strip()]
        return [str(data).strip()]
    except (json.JSONDecodeError, TypeError, ValueError):
        cleaned = str(val).strip()
        return [cleaned] if cleaned else []


def _format_str_val(val: str | list[str] | None) -> str | None:
    if val is None:
        return None
    if isinstance(val, list):
        items = [str(x).strip() for x in val if x is not None and str(x).strip()]
        return ", ".join(items) if items else None
    cleaned = str(val).strip()
    return cleaned if cleaned else None


def update_preference_value(preference_name: str, new_value: str) -> bool:
    con = duckdb.connect(duckdb_path.as_posix())
    try:
        con.execute(
            "UPDATE preferences SET option_value = ? WHERE option_id = ?",
            [new_value, preference_name],
        )
        return True
    except Exception:
        return False


def read_all_brand_names() -> list[str]:
    query = 'SELECT DISTINCT "openfda.brand_name" from final_dataset_cache WHERE "openfda.brand_name" IS NOT NULL'
    with get_connection() as con:
        result = con.execute(query).fetchall()
    names = set()
    for row in result:
        for name in _parse_list_str(row[0]):
            if name:
                names.add(name)
    return sorted(names)


def read_all_generic_names() -> list[str]:
    query = 'SELECT DISTINCT "openfda.generic_name" from final_dataset_cache WHERE "openfda.generic_name" IS NOT NULL'
    with get_connection() as con:
        result = con.execute(query).fetchall()
    names = set()
    for row in result:
        for name in _parse_list_str(row[0]):
            if name:
                names.add(name)
    return sorted(names)


def read_all_manufacturers(
    brand_name: str | None = None,
    generic_name: str | None = None,
) -> list[str]:
    conditions = ['"openfda.manufacturer_name" IS NOT NULL']
    params = []
    if brand_name:
        conditions.append('"openfda.brand_name" ILIKE ?')
        params.append(f"%{brand_name}%")
    if generic_name:
        conditions.append('"openfda.generic_name" ILIKE ?')
        params.append(f"%{generic_name}%")

    where_clause = " AND ".join(conditions)
    query = f'SELECT DISTINCT "openfda.manufacturer_name" from final_dataset_cache WHERE {where_clause}'
    with get_connection() as con:
        result = con.execute(query, params).fetchall()
    manufacturers = set()
    for row in result:
        for m in _parse_list_str(row[0]):
            if m:
                manufacturers.add(m)
    return sorted(manufacturers)


def read_records(
    manufacturer: str | None = None,
    brand_name: str | None = None,
    generic_name: str | None = None,
    set_id: str | None = None,
) -> list[dict]:
    conditions = []
    params = []
    if set_id:
        conditions.append("set_id = ?")
        params.append(set_id)
    if manufacturer:
        conditions.append('"openfda.manufacturer_name" ILIKE ?')
        params.append(f"%{manufacturer}%")
    if brand_name:
        conditions.append('"openfda.brand_name" ILIKE ?')
        params.append(f"%{brand_name}%")
    if generic_name:
        conditions.append('"openfda.generic_name" ILIKE ?')
        params.append(f"%{generic_name}%")

    where_clause = " WHERE " + " AND ".join(conditions) if conditions else ""
    query = f"""
    SELECT 
        set_id,
        id,
        version,
        effective_time,
        "openfda.brand_name",
        "openfda.generic_name",
        "openfda.manufacturer_name",
        "openfda.product_ndc",
        "openfda.package_ndc",
        "openfda.route",
        "openfda.product_type",
        dosage_forms_and_strengths
    from final_dataset_cache
    {where_clause}
    """
    with get_connection() as con:
        rows = con.execute(query, params).fetchall()
    records = []
    for r in rows:
        routes = _parse_list_str(r[9])
        strengths = _parse_list_str(r[11])
        records.append(
            {
                "set_id": r[0],
                "id": r[1],
                "version": r[2],
                "effective_time": r[3],
                "dosage_forms_and_strengths": strengths,
                "openfda": {
                    "brand_name": _parse_list_str(r[4]),
                    "generic_name": _parse_list_str(r[5]),
                    "manufacturer_name": _parse_list_str(r[6]),
                    "product_ndc": _parse_list_str(r[7]),
                    "package_ndc": _parse_list_str(r[8]),
                    "route": routes,
                    "product_type": _parse_list_str(r[10]),
                    "dosage_form": routes,
                    "strength": strengths,
                },
            }
        )
    return records


def read_record_by_set_id(set_id: str) -> dict | None:
    records = read_records(set_id=set_id)
    return records[0] if records else None


def read_dosage_forms(records_or_ndcs: list[dict] | list[str]) -> list[str]:
    forms = set()
    for item in records_or_ndcs:
        if isinstance(item, dict):
            openfda = item.get("openfda", {})
            for route in openfda.get("route", []):
                if route:
                    forms.add(route)
            for df in openfda.get("dosage_form", []):
                if df:
                    forms.add(df)
        elif isinstance(item, str):
            query = 'SELECT DISTINCT "openfda.route" from final_dataset_cache WHERE "openfda.product_ndc" ILIKE ?'
            with get_connection() as con:
                res = con.execute(query, [f"%{item}%"]).fetchall()
            for r in res:
                for route in _parse_list_str(r[0]):
                    if route:
                        forms.add(route)
    return sorted(forms)


def filter_records_by_dosage_form(records: list[dict], selected_form: str) -> list[dict]:
    if selected_form in ("All", "All Forms"):
        return records
    matched = []
    for rec in records:
        openfda = rec.get("openfda", {})
        routes = openfda.get("route", [])
        dosage_forms = openfda.get("dosage_form", [])
        strengths = rec.get("dosage_forms_and_strengths", [])
        if (
            selected_form in routes
            or selected_form in dosage_forms
            or any(selected_form.lower() in s.lower() for s in strengths)
        ):
            matched.append(rec)
    return matched or records


def add_tracked_drug(
    record: dict | str | list | None = None,
    set_id: str | None = None,
    option_name: str = "default_drug_info",
    option_ids: list[int] | None = None,
) -> int:
    if isinstance(record, list):
        pids = add_tracked_drugs(record, option_name=option_name)
        return pids[0] if pids else 0

    if isinstance(record, str) and set_id is None:
        set_id = record
        record = None

    if record is None and set_id is None:
        raise ValueError("Either record or set_id must be provided.")

    if record is None and set_id is not None:
        record = read_record_by_set_id(set_id)
        if not record:
            raise ValueError(f"No record found in dataset for set_id: {set_id}")

    target_set_id = (record.get("set_id") if isinstance(record, dict) else None) or set_id
    if not target_set_id:
        raise ValueError("Record does not have a valid set_id.")

    rec_dict = record if isinstance(record, dict) else {}
    openfda = rec_dict.get("openfda", {}) if isinstance(rec_dict.get("openfda"), dict) else {}

    brand_name = _format_str_val(openfda.get("brand_name") or rec_dict.get("brand_name"))
    generic_name = _format_str_val(openfda.get("generic_name") or rec_dict.get("generic_name"))
    manufacturer_name = _format_str_val(
        openfda.get("manufacturer_name")
        or rec_dict.get("manufacturer")
        or rec_dict.get("manufacturer_name")
    )
    dosage_form = _format_str_val(openfda.get("dosage_form") or rec_dict.get("dosage_form"))
    route = _format_str_val(openfda.get("route") or rec_dict.get("route"))
    product_type = _format_str_val(openfda.get("product_type") or rec_dict.get("product_type"))
    product_ndc = _format_str_val(openfda.get("product_ndc") or rec_dict.get("product_ndc"))
    package_ndc = _format_str_val(openfda.get("package_ndc") or rec_dict.get("package_ndc"))
    effective_time = _format_str_val(rec_dict.get("effective_time"))
    doc_id = _format_str_val(rec_dict.get("id"))
    version = _format_str_val(rec_dict.get("version"))

    if not doc_id or not version or not effective_time:
        with get_connection() as con:
            cache_row = con.execute(
                "SELECT id, version, effective_time FROM final_dataset_cache WHERE set_id = ? LIMIT 1",
                [target_set_id],
            ).fetchone()
        if cache_row:
            doc_id = doc_id or cache_row[0]
            version = version or cache_row[1]
            effective_time = effective_time or cache_row[2]

    upsert_query = """    
    INSERT INTO tracked_drugs (
        set_id, brand_name, generic_name, manufacturer_name,
        dosage_form, route, product_type, product_ndc,
        package_ndc, effective_time, id, version
    )
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT (set_id) DO UPDATE SET
        brand_name = EXCLUDED.brand_name,
        generic_name = EXCLUDED.generic_name,
        manufacturer_name = EXCLUDED.manufacturer_name,
        dosage_form = EXCLUDED.dosage_form,
        route = EXCLUDED.route,
        product_type = EXCLUDED.product_type,
        product_ndc = EXCLUDED.product_ndc,
        package_ndc = EXCLUDED.package_ndc,
        effective_time = COALESCE(EXCLUDED.effective_time, tracked_drugs.effective_time),
        id = COALESCE(EXCLUDED.id, tracked_drugs.id),
        version = COALESCE(EXCLUDED.version, tracked_drugs.version)
    RETURNING product_id
    """
    with get_connection(write=True) as con:
        res = con.execute(
            upsert_query,
            [
                target_set_id,
                brand_name,
                generic_name,
                manufacturer_name,
                dosage_form,
                route,
                product_type,
                product_ndc,
                package_ndc,
                effective_time,
                doc_id,
                version,
            ],
        ).fetchone()
        if res is not None:
            product_id = res[0]
        else:
            existing = con.execute(
                "SELECT product_id FROM tracked_drugs WHERE set_id = ?",
                [target_set_id],
            ).fetchone()

            if existing is None:
                raise RuntimeError(f"Unable to find tracked drug: {target_set_id}")

            product_id = existing[0]
    if option_ids is not None:
        for oid in option_ids:
            link_drug_option(product_id=product_id, option_id=oid)
    elif option_name:
        # Fall back to name-based lookup (CLI flow)
        opt = get_option_by_name(option_name)
        if opt:
            link_drug_option(product_id=product_id, option_id=opt["id"])

    # Retrieve monitored sections and fetch initial tracked data
    monitored_fields = get_drug_monitored_sections(set_id=target_set_id, product_id=product_id)
    initial_tracked_data = fetch_tracked_field_values(target_set_id, monitored_fields)
    update_tracked_drug(
        product_id=product_id,
        tracked_info=initial_tracked_data,
        effective_time=effective_time,
        id=doc_id,
        version=version,
    )

    # Automatically generate initial snapshot for newly tracked drug
    record_for_snap = rec_dict if rec_dict else (read_record_by_set_id(target_set_id) or {})
    snap_record = dict(record_for_snap)
    snap_record["set_id"] = target_set_id
    snap_record["id"] = doc_id
    snap_record["version"] = version
    snap_record["effective_time"] = effective_time
    if "openfda" not in snap_record:
        snap_record["openfda"] = {
            "brand_name": [brand_name] if brand_name else [],
            "generic_name": [generic_name] if generic_name else [],
            "manufacturer_name": [manufacturer_name] if manufacturer_name else [],
        }
    try:
        from label_watch.snapshots import generate_snapshot

        generate_snapshot(snap_record, initial_tracked_data, product_id=product_id)
    except Exception as exc:
        print(f"Warning: could not generate snapshot for {target_set_id}: {exc}")

    return product_id


def update_tracked_drug(
    product_id: int,
    tracked_info: dict,
    effective_time: str | None = None,
    id: str | None = None,
    version: str | None = None,
) -> bool:
    tracked_json = json.dumps(tracked_info, ensure_ascii=False)
    effective_time = effective_time or None
    id = id or None
    version = version or None
    query = """
    UPDATE tracked_drugs
    SET tracked_info = ?,
        effective_time = COALESCE(?, effective_time),
        id = COALESCE(?, id),
        version = COALESCE(?, version)
    WHERE product_id = ?
    RETURNING product_id
    """
    with get_connection(write=True) as con:
        row = con.execute(
            query, [tracked_json, effective_time, id, version, product_id]
        ).fetchone()
    return row is not None


def add_tracked_drugs(
    set_ids_or_records: list[str] | list[dict],
    option_name: str = "default_drug_info",
    option_ids: list[int] | None = None,
) -> list[int]:
    product_ids = []
    for item in set_ids_or_records:
        if isinstance(item, str):
            pid = add_tracked_drug(set_id=item, option_name=option_name, option_ids=option_ids)
            product_ids.append(pid)
        elif isinstance(item, dict):
            pid = add_tracked_drug(record=item, option_name=option_name, option_ids=option_ids)
            product_ids.append(pid)
    return product_ids


def remove_tracked_drug(
    set_id: str | None = None,
    product_id: int | None = None,
) -> bool:
    if set_id is None and product_id is None:
        raise ValueError("Either set_id or product_id must be provided.")

    with get_connection(write=True) as con:
        if product_id is None and set_id is not None:
            row = con.execute(
                "SELECT product_id FROM tracked_drugs WHERE set_id = ?", [set_id]
            ).fetchone()
            if not row:
                return False
            product_id = row[0]

        con.execute("DELETE FROM options_drugs WHERE product_id = ?", [product_id])
        con.execute("DELETE FROM tracked_drugs WHERE product_id = ?", [product_id])
    return True


def read_tracked_drugs() -> list[dict]:
    query = """
    SELECT 
        d.product_id,
        d.set_id,
        d.brand_name,
        d.generic_name,
        d.manufacturer_name,
        d.dosage_form,
        d.route,
        d.product_type,
        d.product_ndc,
        d.package_ndc,
        d.effective_time,
        o.id AS option_id,
        o.name AS option_name,
        o.list_of_options,
        d.tracked_info,
        d.id,
        d.version
    FROM tracked_drugs d
    LEFT JOIN options_drugs od ON d.product_id = od.product_id
    LEFT JOIN options o ON od.option_id = o.id
    ORDER BY d.product_id ASC
    """
    with get_connection() as con:
        rows = con.execute(query).fetchall()
        drugs_map = {}
        for r in rows:
            pid = r[0]
            if pid not in drugs_map:
                raw_info = r[14]
                tracked_info = None
                if raw_info:
                    if isinstance(raw_info, dict):
                        tracked_info = raw_info
                    else:
                        try:
                            tracked_info = json.loads(raw_info)
                        except Exception:
                            tracked_info = None

                doc_id = r[15]
                version = r[16]
                effective_time = r[10]

                if not doc_id or not version:
                    cache_row = con.execute(
                        "SELECT id, version, effective_time FROM final_dataset_cache WHERE set_id = ? LIMIT 1",
                        [r[1]],
                    ).fetchone()
                    if cache_row:
                        doc_id = doc_id or cache_row[0]
                        version = version or cache_row[1]
                        effective_time = effective_time or cache_row[2]

                drugs_map[pid] = {
                    "product_id": r[0],
                    "set_id": r[1],
                    "brand_name": r[2],
                    "generic_name": r[3],
                    "manufacturer_name": r[4],
                    "dosage_form": r[5],
                    "route": r[6],
                    "product_type": r[7],
                    "product_ndc": r[8],
                    "package_ndc": r[9],
                    "effective_time": effective_time,
                    "tracked_info": tracked_info,
                    "id": doc_id,
                    "version": version,
                    "options": [],
                    "monitored_sections": [],
                }
            if r[11] is not None:
                drugs_map[pid]["options"].append({"id": r[11], "name": r[12]})
                if r[13]:
                    for sec in r[13]:
                        if sec not in drugs_map[pid]["monitored_sections"]:
                            drugs_map[pid]["monitored_sections"].append(sec)

    return list(drugs_map.values())


def get_tracked_drug(
    set_id: str | None = None,
    product_id: int | None = None,
) -> dict | None:
    if set_id is None and product_id is None:
        raise ValueError("Either set_id or product_id must be provided.")

    all_tracked = read_tracked_drugs()
    for drug in all_tracked:
        if set_id and drug["set_id"] == set_id:
            return drug
        if product_id and int(drug["product_id"]) == product_id:
            return drug
    return None


def get_tracked_drug_metadata(
    set_id: str | None = None,
    product_id: int | None = None,
) -> dict | None:
    columns = [
        "set_id",
        "generic_name",
        "brand_name",
        "product_id",
        "id",
        "version",
        "effectiveTime",
        "fetched_at",
    ]
    if set_id is None and product_id is None:
        raise ValueError("Either set_id or product_id must be provided.")

    if set_id is None:
        drug = get_tracked_drug(product_id=product_id)
        return {col: drug.get(col) for col in columns}
    else:
        drug = get_tracked_drug(set_id=set_id)
        return {col: drug.get(col) for col in columns}


def read_tracked_set_ids() -> list[str]:
    with get_connection() as con:
        rows = con.execute("SELECT set_id FROM tracked_drugs WHERE set_id IS NOT NULL").fetchall()
    return [r[0] for r in rows if r[0]]


def is_drug_tracked(set_id: str) -> bool:
    with get_connection() as con:
        row = con.execute(
            "SELECT 1 FROM tracked_drugs WHERE set_id = ? LIMIT 1", [set_id]
        ).fetchone()
    return row is not None


def read_all_options() -> list[dict]:
    with get_connection() as con:
        rows = con.execute(
            "SELECT id, name, list_of_options FROM options ORDER BY id ASC"
        ).fetchall()
    return [{"id": r[0], "name": r[1], "list_of_options": r[2]} for r in rows]


def get_option_by_name(name: str) -> dict | None:
    with get_connection() as con:
        row = con.execute(
            "SELECT id, name, list_of_options FROM options WHERE name = ? LIMIT 1", [name]
        ).fetchone()
    if row:
        return {"id": row[0], "name": row[1], "list_of_options": row[2]}
    return None


def create_option(name: str, list_of_options: list[str]) -> int:
    existing = get_option_by_name(name)
    with get_connection(write=True) as con:
        if existing:
            con.execute(
                "UPDATE options SET list_of_options = ? WHERE name = ?",
                [list_of_options, name],
            )
            return existing["id"]
        res = con.execute(
            "INSERT INTO options (name, list_of_options) VALUES (?, ?) RETURNING id",
            [name, list_of_options],
        ).fetchone()
    return res[0]


def link_drug_option(product_id: int, option_id: int) -> None:
    with get_connection(write=True) as con:
        con.execute(
            "INSERT INTO options_drugs (option_id, product_id) VALUES (?, ?) ON CONFLICT (option_id, product_id) DO NOTHING",
            [option_id, product_id],
        )


def get_drug_monitored_sections(
    set_id: str | None = None,
    product_id: int | None = None,
) -> list[str]:
    drug = get_tracked_drug(set_id=set_id, product_id=product_id)

    if drug and drug.get("monitored_sections"):
        return drug["monitored_sections"]

    default_opt = get_option_by_name("default_drug_info")
    if default_opt and default_opt.get("list_of_options"):
        return default_opt["list_of_options"]

    return [
        "boxed_warning",
        "contraindications",
        "warnings_and_cautions",
        "warnings",
        "adverse_reactions",
        "drug_interactions",
    ]


def get_available_fields() -> list[str]:
    with get_connection() as con:
        list_of_cols = (
            con.execute(f"""
            SELECT column_name 
            FROM (DESCRIBE SELECT * FROM '{csv_path.as_posix()}');
            """)
            .fetchnumpy()["column_name"]
            .tolist()
        )
    excluced_cols = [
        "openfda.application_number",
        "openfda.generic_name",
        "openfda.brand_name",
        "openfda.manufacturer_name",
        "openfda.product_ndc",
        "openfda.package_ndc",
        "openfda.route",
        "dosage_forms_and_strengths",
    ]
    list_of_cols = [col for col in list_of_cols if col not in excluced_cols]
    return list_of_cols


def fetch_tracked_field_values(set_id: str, fields: list[str]) -> dict:
    """Query openFDA (fast) or the CSV dataset for specific field values of a drug by set_id."""
    try:
        import requests

        resp = requests.get(
            "https://api.fda.gov/drug/label.json",
            params={"search": f'set_id:"{set_id}"', "limit": 1},
            timeout=3,
        )
        if resp.status_code == 200:
            results = resp.json().get("results", [])
            if results:
                rec = results[0]
                openfda = rec.get("openfda", {}) if isinstance(rec.get("openfda"), dict) else {}
                data = {}
                for f in fields:
                    if f in rec:
                        data[f] = rec[f]
                    elif f.startswith("openfda.") and f.split(".", 1)[1] in openfda:
                        data[f] = openfda[f.split(".", 1)[1]]
                    elif f in openfda:
                        data[f] = openfda[f]
                    else:
                        data[f] = None
                return data
    except Exception:
        pass

    safe_cols = ", ".join(f'"{f}"' for f in fields)
    csv_sql = csv_path.as_posix().replace("'", "''")
    query = f"""
    SELECT {safe_cols}
    FROM read_csv_auto('{csv_sql}', all_varchar=true)
    WHERE set_id = ?
    LIMIT 1
    """
    with get_connection() as con:
        row = con.execute(query, [set_id]).fetchone()
    if row:
        return dict(zip(fields, row))
    return {f: None for f in fields}


def get_tracked_drugs(set_ids: list[str] = None, product_ids: list[int] = None) -> list[dict]:
    tracked_drugs = []
    if set_ids:
        for set_id in set_ids:
            drug = get_tracked_drug(set_id=set_id, product_id=None)
            if drug:
                tracked_drugs.append(drug)
    if product_ids:
        for product_id in product_ids:
            drug = get_tracked_drug(set_id=None, product_id=product_id)
            if drug:
                tracked_drugs.append(drug)
    return tracked_drugs


ensure_initialized()
