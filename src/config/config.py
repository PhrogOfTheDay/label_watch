from pathlib import Path

top_level_dir = Path(__file__).resolve().parent.parent

data_dir = top_level_dir / "data"
duckdb_path = data_dir / "fda.duckdb"
csv_path = data_dir / "final" / "final_dataset.csv"
comparisons_folder = top_level_dir / "comparisons"
snapshot_template = top_level_dir / "templates" / "snapshot_template.md"
