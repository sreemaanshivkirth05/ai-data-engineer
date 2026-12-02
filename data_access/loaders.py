import csv
import json
import os
import re
from decimal import Decimal, InvalidOperation
from dataclasses import dataclass, field
from typing import Any, Dict, List, Tuple

import pandas as pd
from engineer_runtime.cleaning_policy import is_identifier
from engineer_runtime.output_safety import assert_safe_spreadsheet_export
from engineer_runtime.resource_limits import check_shape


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


def _is_nested_value(value) -> bool:
    """Detect container cells that cannot survive a flat export.

    Parquet list columns arrive as numpy arrays rather than Python lists, so a
    type-only check against list/dict/tuple/set lets them through and they are
    later written to CSV as an unrecoverable repr such as "[1 2]".
    """
    if isinstance(value, (list, dict, tuple, set)):
        return True
    return hasattr(value, "__len__") and not isinstance(value, (str, bytes, bytearray))


def _check_column_labels(labels) -> None:
    if not labels:
        raise ValueError("Dataset must contain a header row.")
    text_labels = [str(x) for x in labels]
    blank = [str(i + 1) for i, x in enumerate(text_labels)
             if x.strip() == "" or x.lower().startswith("unnamed:")]
    if blank:
        raise ValueError(
            "Dataset contains an empty or unnamed column label at position "
            + ", ".join(blank)
            + ". Give the column a name, or drop it — pandas writes this when a "
              "DataFrame is saved with to_csv() without index=False."
        )
    # Avoid ambiguity in case-insensitive consumers or names differing only
    # by whitespace while retaining the original header spelling.
    normalized = [x.strip().casefold() for x in text_labels]
    if len(set(normalized)) != len(normalized):
        seen, repeated = set(), []
        for label in normalized:
            if label in seen and label not in repeated:
                repeated.append(label)
            seen.add(label)
        raise ValueError(
            "Duplicate column labels require explicit resolution (including case "
            "variants): " + ", ".join(repeated[:5])
            + ". Rename each to a distinct name before importing."
        )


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


def _delimited_separator(path: str, fallback: str, encoding: str) -> str:
    """Recognize common CSV delimiters, rejecting ambiguous input rather than guessing."""
    if fallback == "\t":  # TSV is a format contract, not autodetection.
        return fallback
    with open(path, "r", encoding=encoding, newline="") as handle:
        sample = handle.read(32768)
    if not sample.strip():
        raise ValueError("Dataset is empty")
    try:
        detected = csv.Sniffer().sniff(sample, delimiters=",;|\t").delimiter
    except csv.Error:
        detected = fallback
    return detected


def _guard_excel_formulas(path: str, sheet_name: str) -> None:
    """Excel formulas without evaluated cached values must never be silently loaded."""
    if not path.lower().endswith(".xlsx"):
        raise ValueError("Legacy .xls is not safely supported; save as .xlsx or CSV")
    from openpyxl import load_workbook
    workbook = load_workbook(path, read_only=True, data_only=False)
    try:
        sheet = workbook[sheet_name]
        for row in sheet.iter_rows():
            if any(cell.data_type == "f" for cell in row):
                raise ValueError(
                    "Workbook contains Excel formula cells; import evaluated values "
                    "as static data before cleaning."
                )
    finally:
        workbook.close()


def _read_delimited_preserving_keys(path: str, sep: str, encoding: str = "utf-8-sig", budget=None) -> pd.DataFrame:
    # Strictly scan every record before pandas can mangle duplicate headers,
    # pad incomplete rows or coerce lexical values like 0012 and 10.50.
    sep = _delimited_separator(path, sep, encoding)
    with open(path, "r", encoding=encoding, newline="") as source:
        reader = csv.reader(source, delimiter=sep, strict=True)
        try:
            headers = next(reader)
            _check_column_labels(headers)
            if budget:
                check_shape(0, len(headers), budget)
            records_seen = 0
            force_text = {name for name in headers if is_identifier(name)}
            # Preserve integer dtype with missing entries instead of float 10.0.
            nullable_int = {name: True for name in headers}
            missing_int = {name: False for name in headers}
            for record_number, row in enumerate(reader, start=2):
                if not row:
                    raise ValueError(
                        f"Delimited record {record_number} is blank; remove it or "
                        "provide explicit empty fields before importing."
                    )
                records_seen += 1
                if budget:
                    check_shape(records_seen, len(headers), budget)
                if len(row) != len(headers):
                    raise ValueError(
                        f"Delimited record {record_number} has {len(row)} fields; "
                        f"expected {len(headers)}."
                    )
                for name, value in zip(headers, row):
                    if value == "":
                        missing_int[name] = True
                    elif nullable_int[name]:
                        try:
                            candidate = int(value)
                            if (not re.fullmatch(r"-?(?:0|[1-9][0-9]*)", value)
                                    or candidate < -(2**63) or candidate > 2**63 - 1):
                                nullable_int[name] = False
                        except ValueError:
                            nullable_int[name] = False
                    if name not in force_text and _must_preserve_numeric_text(value):
                        force_text.add(name)
        except csv.Error as error:
            raise ValueError(f"Malformed delimited file: {error}") from error
        except StopIteration as error:
            raise ValueError("Dataset has no header row.") from error
    column_types = {name: "string" for name in force_text}
    for name in headers:
        if name not in force_text and nullable_int[name] and missing_int[name]:
            column_types[name] = "Int64"
    return pd.read_csv(
        path, sep=sep, dtype=column_types, encoding=encoding,
        keep_default_na=False, na_values=[""], on_bad_lines="error"
    )


def _guard_excel_formatted_identifiers(path, sheet_name, headers):
    """Reject Excel IDs whose visible leading zeros exist only as cell style.

    Pandas sees the stored number 123 rather than Excel's displayed 00123.
    Users must convert such identifiers to literal text in the workbook.
    """
    if not path.lower().endswith(".xlsx"):
        return
    from openpyxl import load_workbook

    columns = list(enumerate(headers, start=1))
    if not columns:
        return
    workbook = load_workbook(path, read_only=True, data_only=False)
    try:
        sheet = workbook[sheet_name]
        for index, label in columns:
            identifier = is_identifier(label)
            for row in sheet.iter_rows(min_row=2, min_col=index, max_col=index):
                cell = row[0]
                if cell.data_type != "n" or not isinstance(cell.value, (int, float)):
                    continue
                number_format = str(cell.number_format or "").split(";")[0].strip()
                # Leading zeros that live only in the cell style are lost in any
                # column, not just one whose name looks like an identifier.
                if re.fullmatch(r"0{2,}", number_format):
                    raise ValueError(
                        f"Excel column '{label}' has numeric cells with "
                        "display-only leading zeros; convert these values to "
                        "stored text before importing."
                    )
                # Above 2**53 a stored double cannot hold every integer, so
                # rendering it as text invents digits that were never in the
                # source while presenting them as exact.
                if identifier and abs(cell.value) > 2 ** 53:
                    raise ValueError(
                        f"Excel identifier column '{label}' stores values too "
                        "large to keep every digit as a number; convert IDs to "
                        "stored text before importing."
                    )
    finally:
        workbook.close()


def load_dataframe(path: str) -> pd.DataFrame:
    return load_dataset(path).dataframe


def load_dataset(path: str, text_encoding: str = "utf-8-sig", budget=None) -> DatasetBundle:
    if text_encoding not in {"utf-8-sig", "latin-1"}:
        raise ValueError("Unsupported text encoding: select UTF-8 or Latin-1")
    dataset_format = infer_dataset_format(path)
    if os.path.splitext(path)[1].lower() == ".xls":
        raise ValueError("Legacy .xls requires converting to .xlsx or CSV before import")
    warnings: List[str] = []
    metadata: Dict[str, Any] = {}

    if dataset_format == "csv":
        df = _read_delimited_preserving_keys(path, ",", text_encoding, budget)

    elif dataset_format == "tsv":
        df = _read_delimited_preserving_keys(path, "\t", text_encoding, budget)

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
            _guard_excel_formulas(path, selected_sheet)
            _guard_excel_formatted_identifiers(path, selected_sheet, headers)
            dtype = {name: "string" for name in headers if is_identifier(name)}
            df = pd.read_excel(excel_file, sheet_name=selected_sheet, dtype=dtype)
            metadata["selected_sheet"] = selected_sheet

    elif dataset_format == "json":
        with open(path, "r", encoding=text_encoding) as f:
            obj = json.load(f)
        df, json_meta, json_warnings = _flatten_json_records(obj)
        metadata.update(json_meta)
        warnings.extend(json_warnings)

    elif dataset_format == "jsonl":
        records = []
        keys = set()
        with open(path, "r", encoding=text_encoding) as f:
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
                if budget:
                    keys.update(record)
                    check_shape(len(records) + 1, len(keys), budget)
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
    # pandas cannot reliably deduplicate or profile nested list/dict cells.
    for column in df.columns:
        series = df[column]
        if pd.api.types.is_object_dtype(series):
            if series.map(_is_nested_value).any():
                raise ValueError(
                    f"Nested objects or arrays in column '{column}' are not supported; "
                    "flatten source records explicitly before importing."
                )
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
        assert_safe_spreadsheet_export(df)
        df.to_csv(output_path, index=False)
        return output_path

    if ext in {".xlsx", ".xls"}:
        assert_safe_spreadsheet_export(df)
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
    assert_safe_spreadsheet_export(df)
    df.to_csv(fallback, index=False)
    return fallback
