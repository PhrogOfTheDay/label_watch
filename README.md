# LabelWatch

A Python application for monitoring pharmaceutical drug label changes using publicly available FDA data.

LabelWatch allows users to search and track drug labels by `set_id`, monitor selected safety and clinical sections, compare historical snapshots against live openFDA records, and generate Markdown change reports (with optional local AI summarization via Ollama) through both a command-line interface and a NiceGUI web interface.

<img width="1567" height="857" alt="image" src="https://github.com/user-attachments/assets/0ac20420-a553-4482-ace2-afd205829455" />

## Why I Built This

I wanted to build a project that goes beyond working with clean, pre-processed datasets in Jupyter notebooks.

LabelWatch gave me an opportunity to work with live, messy, real-world pharmaceutical data from an external API while learning how to structure, develop, and maintain a complete Python application—handling inconsistent schemas, large datasets, persistent local storage, and both CLI and web interfaces.

## Features

- **Flexible Drug Discovery:** Search the local openFDA dataset cache by brand name or generic name, narrow down by manufacturer and dosage form, and track exact labels by `set_id`.
- **Customizable Monitoring Profiles:** Use the built-in `default_drug_info` profile (monitoring 15 key safety and clinical sections such as `boxed_warning`, `contraindications`, `warnings_and_cautions`, `adverse_reactions`, and `drug_interactions`) or create custom profiles selecting any available label fields.
- **Snapshot & Diff Engine:** Polls the live openFDA Drug Label API for monitored `set_id`s, compares current sections against stored DuckDB baselines using `difflib`, and generates structured Markdown comparison reports.
- **Optional Local AI Summaries:** Integrates with a local Ollama instance (`qwen3:0.6b` by default) to generate plain-English summaries of detected label changes when `Use-AI` is enabled in preferences.
- **Dual Interface (CLI + WebGUI):** Interactive terminal menus powered by Typer, InquirerPy, and Questionary, plus a browser-based NiceGUI dashboard (`Monitored Labels`, `Select Labels`, and `Tracking Options`).
- **Memory-Efficient Bulk Ingestion:** Streams openFDA bulk JSON ZIP partitions directly into CSV and caches metadata in DuckDB without exhausting RAM.

## How It Works

1. **Local Dataset Cache:** `unpacker.py` downloads openFDA bulk drug label ZIP files, streams JSON records with `ijson` without extracting archives to disk, and writes `final_dataset.csv`. On first run, `database_reader.py` indexes key metadata into a local DuckDB database (`fda.duckdb`).
2. **Label Selection:** Via the CLI or WebGUI, users search the local DuckDB cache by brand/generic name, manufacturer, and dosage form, assign a tracking profile, and save the label's `set_id` and baseline field values in `tracked_drugs`.
3. **Change Detection & Reporting:** Running a comparison polls `https://api.fda.gov/drug/label.json` for each monitored `set_id` (falling back to brand/generic name if needed), diffs the monitored fields against the stored baseline, updates the snapshot, and outputs a Markdown report in `src/comparisons/`.

```text
openFDA Bulk ZIPs ──▶ ijson stream (unpacker.py) ──▶ final_dataset.csv ──▶ DuckDB (fda.duckdb)
                                                                                  │
openFDA Live API  ──▶ poll & diff (compare.py)   ◀── tracked_drugs & options ─────┘
                            │
                            ├──▶ Markdown Snapshot / Change Report (src/comparisons/)
                            └──▶ Optional AI Summary (Ollama via summarizer.py)
```

## Tech Stack

| Technology | Purpose |
|---|---|
| Python (`>=3.10`) | Core application logic |
| uv | Dependency and environment management |
| DuckDB | Local analytical database for dataset caching, watchlist, options, and preferences |
| openFDA API | Live drug labeling endpoint and bulk dataset partitions |
| Typer | Command-line interface framework |
| InquirerPy & Questionary | Interactive fuzzy search and terminal prompts |
| NiceGUI | Web-based graphical user interface |
| pandas & ijson | Streaming JSON normalization and tabular data handling |
| Requests | HTTP client for openFDA API queries and bulk downloads |
| Ollama | Optional local LLM integration for summarizing label changes |
| Ruff & pytest | Code formatting, linting, and testing |

## Getting Started

### Prerequisites

- Python 3.10+
- [uv](https://docs.astral.sh/uv/)
- *(Optional)* [Ollama](https://ollama.com/) running locally on `http://127.0.0.1:11434` if you enable AI change summaries (`Use-AI = true`)

### Installation

1. Clone the repository and navigate to the project root:

   ```bash
   git clone <your-repo-url>
   cd label_watch
   ```

2. Create a virtual environment and install dependencies with `uv`:

   ```bash
   uv sync
   ```

   *(Alternatively, using the included `Makefile`: `make create_environment` followed by `make requirements`.)*

3. *(If `src/data/final/final_dataset.csv` is not yet built)* Populate the local openFDA dataset from bulk partitions:

   ```bash
   uv run python src/label_watch/unpacker.py
   ```

### Running the Application

Launch the interactive CLI menu (which also lets you open the WebGUI on port `8082`):

```bash
uv run python -m label_watch.cli
```

Available Typer CLI commands:

- `start` — Launch the interactive menu (add labels, run comparisons, view tracked labels, edit preferences, or open the WebGUI)
- `select-labels` — Search by brand or generic name and manufacturer to add labels
- `add_labels <set_id>` — Directly add a label by its `set_id`
- `tracked` — List all currently monitored drug labels
- `compare` — Poll openFDA for all monitored labels and generate comparison reports

## Screenshots

### Command-Line Interface
<img width="513" height="211" alt="image" src="https://github.com/user-attachments/assets/f10b965c-6256-483a-ad10-9d0499829e00" />

### Comparison Report

<img width="1125" height="832" alt="image" src="https://github.com/user-attachments/assets/15ec111f-57f4-4430-94c8-70f28bd36d33" />

## Project Structure

```text
label_watch/
├── src/
│   ├── config/
│   │   └── config.py               # Paths and AI template configuration
│   ├── data/                       # Local dataset ZIPs, CSV, and fda.duckdb
│   ├── label_watch/
│   │   ├── cli.py                  # Typer CLI and interactive menus
│   │   ├── gui.py                  # NiceGUI web interface
│   │   ├── compare.py              # openFDA polling, diffing, and report generation
│   │   ├── snapshots.py            # Markdown snapshot creation
│   │   ├── database_reader.py      # DuckDB schema, cache, watchlist, and preferences
│   │   ├── summarizer.py           # Optional Ollama LLM change summarizer
│   │   └── unpacker.py             # Streaming openFDA bulk ZIP-to-CSV ingestion
│   ├── models/                     # Data models (label_class, url_param_class)
│   ├── templates/                  # Markdown snapshot templates
│   ├── comparisons/                # Generated label comparison reports
│   └── tests/                      # Test suite
├── Change Snapshot Template.md
├── Change Snapshot Template With AI.md
├── Makefile
├── pyproject.toml
├── uv.lock
└── README.md
```

## Challenges and Lessons Learned

- **Working Around API Fetch Limits:** The openFDA API enforces a 1,000-record fetch limit per query and restricts `count` operations with pagination. Fetching tens of thousands of records repeatedly over HTTP was slow and impractical. Switching to a hybrid model—downloading the bulk dataset once into a local DuckDB cache for instant search and only hitting the live API for specific monitored `set_id`s—solved both latency and rate-limit issues.
- **Memory Management with Large JSON Datasets:** My first approach extracted every bulk ZIP file to disk, loaded each JSON file into pandas DataFrames, and concatenated them in memory. That quickly exhausted RAM and struggled with inconsistent columns across files. Rewriting the pipeline (`unpacker.py`) to stream records directly from ZIP archives with `ijson` in small batches made ingestion fast and memory-safe.
- **Drug Identification Complexity:** Tracking by drug name alone is unreliable because multiple manufacturers, strengths, dosage forms, and formulations share the same brand or generic name. Filtering by manufacturer and dosage form and anchoring the watchlist on openFDA's `set_id` (which stays constant across label revisions while `id` changes per version) made tracking deterministic. This was very difficult to handle, which taught me a lot about how to work with data that has no specific structure, and is viable to frequent structural discrepancies.

## Future Improvements

- Automated scheduled background checks (e.g., weekly polling aligned with openFDA's update cadence) instead of manual runs
- Email or desktop notifications when high-priority sections like `boxed_warning` change
- Automated periodic refresh of the local DuckDB dataset cache
- Expanded unit and integration test coverage across CLI, GUI, and comparison modules

## Limitations

- **No Automatic Background Daemon:** Label checks are triggered on demand via the CLI or WebGUI.
- **Inconsistent External Fields:** Not all FDA drug labels contain every section (for example, OTC products vs. prescription drugs); missing fields are expected and handled as empty/absent rather than errors.
- **Local AI Dependency:** AI-generated change summaries require a locally running Ollama server and a pulled model (configured via `preferences`).
- **Informational Only:** LabelWatch highlights textual differences in regulatory labeling and does not interpret clinical safety or provide medical advice.
- **Inaccuracy**: This solution tracks drugs based on user configured values like description and contraindictions. But the issue arises when drugs, especially those that are more niche or have unreliable suppliers have null values for most fields. Say the user wants to track Drug A, which has never published values for description, and instead puts all descriptive changes in description_table or other fields; the user should ideally be made aware of this, and be able to select a more suitable field, a feature that has sadly not been implemeneted yet, owing to the uncertainity of the dataset creating confusion as to how exactly it would be implemented in the first place

## Data Source

- [openFDA Drug Label API](https://open.fda.gov/apis/drug/label/)

## License
MIT
