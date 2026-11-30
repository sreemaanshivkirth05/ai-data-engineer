import csv
import json
import os
import re
from decimal import Decimal, InvalidOperation
from dataclasses import dataclass, field
from typing import Any, Dict, List, Tuple

import pandas as pd
from engineer_runtime.cleaning_policy import is_identifier


SUPPORTED_FORMATS = {
    ".csv": "csv",
    ".tsv": "tsv",
    ".xlsx": "xlsx",
    ".xls": "xlsx",
    ".json": "json",
    ".jsonl": "jsonl",
    ".ndjson": "jsonl",
    ".parquet": "parquet",
}


@dataclass
class DatasetBundle:
    dataframe: pd.DataFrame
    source_path: str
    dataset_format: str
    warnings: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)


def infer_dataset_format(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext in SUPPORTED_FORMATS:
        return SUPPORTED_FORMATS[ext]
    raise ValueError(
        f"Unsupported dataset format: {ext}. "
        f"Supported formats: {sorted(SUPPORTED_FORMATS.keys())}"
    )


def _flatten_json_records(obj: Any) -> Tuple[pd.DataFrame, Dict[str, Any], List[str]]:
    warnings: List[str] = []
    metadata: Dict[str, Any] = {}

    if isinstance(obj, list):
        if all(isinstance(x, dict) for x in obj):
            df = pd.json_normalize(obj)
            metadata["json_root"] = "top_level_list"
            return df, metadata, warnings

    if isinstance(obj, dict):
        candidate_tables = []
        for key, value in obj.items():
            if isinstance(value, list) and value and all(isinstance(x, dict) for x in value):
                candidate_tables.append((key, value))

        if len(candidate_tables) == 1:
            key, value = candidate_tables[0]
            df = pd.json_normalize(value)
            metadata["json_root"] = key
            return df, metadata, warnings

        if len(candidate_tables) > 1:
            # Auto-selecting the largest list silently ignores other tables.
            names = ", ".join(str(key) for key, _ in candidate_tables)
            raise ValueError(
                f"JSON contains multiple record tables ({names}); "
                "choose a table explicitly before importing."
            )

        df = pd.json_normalize(obj)
        metadata["json_root"] = "top_level_object"
        warnings.append(
            "JSON did not contain a clear list-of-records table. Flattened top-level object into one row."
        )
        return df, metadata, warnings

    raise ValueError("Could not parse JSON into a tabular structure.")


def _check_column_labels(labels) -> None:
    if not labels:
        raise ValueError("Dataset must contain a header row.")
    text_labels = [str(x) for x in labels]
    if any(x.strip() == "" or x.lower().startswith("unnamed:") for x in text_labels):
        raise ValueError("Dataset contains an empty or unnamed column label.")
    # Avoid ambiguity in case-insensitive consumers or names differing only
    # by whitespace while retaining the original header spelling.
    normalized = [x.strip().casefold() for x in text_labels]
    if len(set(normalized)) != len(normalized):
        raise ValueError("Duplicate column labels require explicit resolution (including case variants).")


_NUMERIC_LEXEME = re.compile(r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$")
_CANONICAL_LEXEME = re.compile(r"^-?(?:0|[1-9][0-9]*)(?:\.[0-9]*[1-9])?$")


def _must_preserve_numeric_text(value: str) -> bool:
    """Detect values whose original lexical/decimal precision matters."""
    if value.strip().lower() in {"nan", "inf", "+inf", "-inf", "infinity", "+infinity", "-infinity"}:
        return True
    if not value or not _NUMERIC_LEXEME.fullmatch(value.strip()):
        return False
    if value != value.strip() or not _CANONICAL_LEXEME.fullmatch(value):
        return True
    try:
        precise = Decimal(value)
        if len(precise.as_tuple().digits) > 15:
            return True
        if "." in value and Decimal.from_float(float(value)) != precise:
            return True
    except (InvalidOperation, ValueError, OverflowError):
        return True
    return False


def _read_delimited_preserving_keys(path: str, sep: str) -> pd.DataFrame:
    # Strictly scan every record before pandas can mangle duplicate headers,
    # pad incomplete rows or coerce lexical values like 0012 and 10.50.
    with open(path, "r", encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(source, delimiter=sep, strict=True)
        try:
            headers = next(reader)
            _check_column_labels(headers)
            force_text = {name for name in headers if is_identifier(name)}
            for record_number, row in enumerate(reader, start=2):
                if not row:
                    continue
                if len(row) != len(headers):
                    raise ValueError(
                        f"Delimited record {record_number} has {len(row)} fields; "
                        f"expected {len(headers)}."
                    )
                for name, value in zip(headers, row):
                    if name not in force_text and _must_preserve_numeric_text(value):
                        force_text.add(name)
        except csv.Error as error:
            raise ValueError(f"Malformed delimited file: {error}") from error
        except StopIteration as error:
            raise ValueError("Dataset has no header row.") from error
    return pd.read_csv(
        path, sep=sep, dtype={name: "string" for name in force_text},
        encoding="utf-8-sig", keep_default_na=False, na_values=[""],
        on_bad_lines="error"
    )


def _guard_excel_formatted_identifiers(path, sheet_name, headers):
    """Reject Excel IDs whose visible leading zeros exist only as cell style.

    Pandas sees the stored number 123 rather than Excel's displayed 00123.
    Users must convert such identifiers to literal text in the workbook.
    """
    if not path.lower().endswith(".xlsx"):
        return
    from openpyxl import load_workbook

    protected_indices = [
        (index, label) for index, label in enumerate(headers, start=1)
        if is_identifier(label)
    ]
    if not protected_indices:
        return
    workbook = load_workbook(path, read_only=True, data_only=False)
    try:
        sheet = workbook[sheet_name]
        for index, label in protected_indices:
            for row in sheet.iter_rows(
                min_row=2, min_col=index, max_col=index
            ):
                cell = row[0]
                number_format = str(cell.number_format or "").split(";")[0].strip()
                if (
                    cell.data_type == "n"
                    and isinstance(cell.value, (int, float))
                    and re.fullmatch(r"0{2,}", number_format)
                ):
                    raise ValueError(
                        f"Excel identifier column '{label}' has numeric cells "
                        "with display-only leading zeros; convert IDs to stored "
                        "text before importing."
                    )
    finally:
        workbook.close()


def load_dataframe(path: str) -> pd.DataFrame:
    return load_dataset(path).dataframe


def load_dataset(path: str) -> DatasetBundle:
    dataset_format = infer_dataset_format(path)
    warnings: List[str] = []
    metadata: Dict[str, Any] = {}

    if dataset_format == "csv":
        df = _read_delimited_preserving_keys(path, ",")

    elif dataset_format == "tsv":
        df = _read_delimited_preserving_keys(path, "\t")

    elif dataset_format == "xlsx":
        # Explicit selection is required for multi-sheet workbooks. Use an
        # ExcelFile context so failed imports still close file handles.
        with pd.ExcelFile(path) as excel_file:
            metadata["sheet_names"] = excel_file.sheet_names
            if not excel_file.sheet_names:
                raise ValueError("Excel file does not contain any sheets.")
            if len(excel_file.sheet_names) > 1:
                raise ValueError(
                    "Workbook contains multiple sheets; select a sheet explicitly "
                    "before importing (automatic first-sheet selection is unsafe)."
                )
            selected_sheet = excel_file.sheet_names[0]
            first_row = pd.read_excel(
                excel_file, sheet_name=selected_sheet, header=None, nrows=1
            )
            if first_row.empty:
                raise ValueError("Excel sheet has no header row.")
            headers = [
                "" if pd.isna(v) else str(v) for v in first_row.iloc[0].tolist()
            ]
            _check_column_labels(headers)
            _guard_excel_formatted_identifiers(path, selected_sheet, headers)
            dtype = {name: "string" for name in headers if is_identifier(name)}
            df = pd.read_excel(excel_file, sheet_name=selected_sheet, dtype=dtype)
            metadata["selected_sheet"] = selected_sheet

    elif dataset_format == "json":
        with open(path, "r", encoding="utf-8") as f:
            obj = json.load(f)
        df, json_meta, json_warnings = _flatten_json_records(obj)
        metadata.update(json_meta)
        warnings.extend(json_warnings)

    elif dataset_format == "jsonl":
        records = []
        with open(path, "r", encoding="utf-8") as f:
            for line_no, line in enumerate(f, start=1):
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    record = json.loads(stripped)
                except json.JSONDecodeError as error:
                    raise ValueError(
                        f"Invalid JSONL at line {line_no}; import rejected without skipping records."
                    ) from error
                if not isinstance(record, dict):
                    raise ValueError(f"JSONL line {line_no} must contain an object.")
                records.append(record)
        if not records:
            raise ValueError("JSONL file did not contain any records.")
        df = pd.json_normalize(records)

    elif dataset_format == "parquet":
        df = pd.read_parquet(path)

    else:
        raise ValueError(f"Unsupported dataset format: {dataset_format}")

    if not isinstance(df, pd.DataFrame):
        raise ValueError("Loaded dataset is not a valid dataframe.")

    _check_column_labels(df.columns.tolist())
    if len(df) == 0:
        raise ValueError("Dataset has no records; no cleaning output was created.")

    metadata["row_count"] = int(len(df))
    metadata["column_count"] = int(len(df.columns))

    return DatasetBundle(
        dataframe=df,
        source_path=path,
        dataset_format=dataset_format,
        warnings=warnings,
        metadata=metadata,
    )


def save_dataframe(df: pd.DataFrame, output_path: str) -> str:
    ext = os.path.splitext(output_path)[1].lower()

    if ext == ".csv":
        df.to_csv(output_path, index=False)
        return output_path

    if ext in {".xlsx", ".xls"}:
        df.to_excel(output_path, index=False)
        return output_path

    if ext == ".json":
        df.to_json(output_path, orient="records", indent=2, double_precision=15)
        return output_path

    if ext in {".jsonl", ".ndjson"}:
        df.to_json(output_path, orient="records", lines=True, double_precision=15)
        return output_path

    if ext == ".parquet":
        df.to_parquet(output_path, index=False)
        return output_path

    fallback = output_path + ".csv"
    df.to_csv(fallback, index=False)
    return fallback