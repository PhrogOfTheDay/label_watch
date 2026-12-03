from pathlib import Path

top_level_dir = Path(__file__).resolve().parent.parent

data_dir = top_level_dir / "data"
root_duckdb = top_level_dir.parent / "fda.duckdb"
duckdb_path = root_duckdb if root_duckdb.exists() else (data_dir / "fda.duckdb")
csv_path = data_dir / "final" / "final_dataset.csv"
comparisons_folder = top_level_dir / "comparisons"
snapshot_template = top_level_dir / "templates" / "snapshot_template.md"
change_snapshot_template = top_level_dir.parent / "Change Snapshot Template.md"
if not change_snapshot_template.exists():
    change_snapshot_template = top_level_dir / "templates" / "change_snapshot_template.md"

