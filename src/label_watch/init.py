from config.config import duckdb_path
import duckdb

db_path = duckdb_path.resolve()

con = duckdb.connect(str(db_path), read_only=False)

df = con.execute(f"""
select tracked_info from tracked_drugs
""").fetchdf()
print(df)
con.close()
