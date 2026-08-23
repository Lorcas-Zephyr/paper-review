# Local Service Scripts

On Windows PowerShell, ensure the PDF upload gateway is running before opening the website:

```powershell
.\app\scripts\start_pdf_api.ps1
```

The script uses the repository `.venv`, starts `app/pdf_api` as a hidden background process, waits for `http://127.0.0.1:5000/api/health`, and writes logs to `app/log/pdf_api.*.log`.

## Dataset and evaluation commands

Generate a privacy-preserving manifest and data card (raw PDFs remain local):

```powershell
.venv\Scripts\python.exe app/scripts/build_dataset_card.py
```

Validate AI-generated annotations without treating them as human gold:

```powershell
$env:PYTHONPATH='app;app/orchestrator'
.venv\Scripts\python.exe app/scripts/evaluate_annotation_quality.py `
  --annotations outputs/annotations_full/ai_generated.jsonl `
  --output outputs/annotations_full/quality_report.json
```

Normalize uploaded human-review CSV files and report single/double-review coverage:

```powershell
.venv\Scripts\python.exe app/scripts/ingest_human_reviews.py `
  --source reviewer_id=path/to/reviewer.csv `
  --output-dir outputs/annotations_full/human_reviews
```

Compute Kappa only on overlapping records from independent normalized human files:

```powershell
.venv\Scripts\python.exe app/scripts/evaluate_human_review_agreement.py `
  --source reviewer_id=outputs/annotations_full/human_reviews/normalized/reviewer_id.jsonl
```

The scripts reject `test` rows. Single-review records are retained for coverage and later adjudication,
but are never counted as two-reviewer gold labels.

Build the next action queue after importing the reviews. This command only classifies work; it does not
fill any adjudicator label:

```powershell
.venv\Scripts\python.exe app/scripts/build_human_adjudication_queue.py
```

The outputs are `outputs/annotations_full/human_reviews/adjudication_queue.jsonl` and
`adjudication_queue_summary.json`. Rows are classified as `needs_second_reviewer`,
`needs_adjudicator`, or `needs_completion`; `provisional_agreement` rows are omitted from the action file.
Only a later, explicitly recorded adjudication may populate the `adjudicator_*` fields.

To export the current 282 double-reviewed records as a provisional candidate set:

```powershell
.venv\Scripts\python.exe app/scripts/build_provisional_human_gold.py
```

This writes `provisional_human_gold_282.jsonl`,
`provisional_human_gold_consensus.jsonl`, and a summary. The first file contains
all 282 double-reviewed records and copies only equal values from both reviewers;
conflicts are `null` and marked `needs_adjudication`. The second contains only
rows with matching decision, severity, and evidence.
The file is a candidate export, not a final adjudicated gold label set.

Run the reproducible model-assisted adjudication pass over all 282 double-reviewed records:

```powershell
.venv\Scripts\python.exe app/scripts/build_model_adjudicated_reference.py
```

This writes `model_adjudicated_reference_282.jsonl`,
`model_adjudication_log.jsonl`, and `model_adjudication_summary.json`. The resolver
copies equal human values, applies conservative documented fallbacks to conflicts,
and retains both original reviewer records. Its `gold_status` is explicitly
`model_adjudicated_not_human_gold`; it must not be reported as mentor-confirmed gold.

The frozen test split may be read only for final metrics, with an explicit
`--include-test-gold`/`--include-test` flag. Test labels must never be used for
training, retrieval, few-shot examples, or prompt selection.

Version the adjudication against the executable review policy and create the
project's final proxy reference (still not mentor-confirmed human gold):

```powershell
.venv\Scripts\python.exe app/scripts/build_final_proxy_reference.py
```

Export weighted, leakage-safe data for a lightweight classifier or offline
calibration model. This does not train a local generative model and rejects
test rows:

```powershell
.venv\Scripts\python.exe app/scripts/build_adjudicated_training_dataset.py
```

The output is `outputs/experiments/adjudicated_train.jsonl` and
`adjudicated_validation.jsonl`. Proxy labels have weight `0.7`, AI weak labels
`0.2`, and future mentor-confirmed labels may use `1.0` without overwriting
the proxy set.

Run the first structured baseline on the non-test exports:

```powershell
.venv\Scripts\python.exe app/scripts/run_adjudicated_baseline.py
```

This trains weighted TF-IDF + LogisticRegression for `dimension`, `decision`,
and `severity`. Its metrics are proxy/weak-label validation metrics, not
mentor-gold metrics.
