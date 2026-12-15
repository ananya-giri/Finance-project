# FinIntel Dataset

This folder keeps the mentor dataset package in the same GitHub repository as the code.

## Contents
- `Financial_Performance_Modified_Colour_Rules.xlsx` — colour-rule workbook: orange = Y, yellow + green = X, non-coloured discarded from model features
- `master_financial_dataset.csv.gz` — reconstructed master dataset with identifiers/dates and quality flags
- `ml_features.csv.gz` — ML feature table
- `ml_targets.csv.gz` — ML target table

Large binary files are stored as base64 chunks under `chunks/` because the GitHub connector used for upload supports UTF-8 snapshot files. This is a transport encoding only; reassembly restores the exact original bytes and verifies SHA-256 hashes from `dataset_manifest.json`.

## Reassemble
```bash
python data/dataset/assemble_dataset.py
```

Outputs are written to `data/dataset/restored/`.

## Dataset version
`v1_2026-12-15`, 47,692 rows, 3,648 tickers. See `docs/data_audit.md`, `docs/dataset_dictionary.md`, and `data/processed/v1_2026-12-15/manifest.json`.
