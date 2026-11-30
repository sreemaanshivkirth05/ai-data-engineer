import pandas as pd
from typing import Dict, Any, Optional

from data_access.loaders import load_dataframe
from engineer_runtime.cleaning_policy import column_tokens
from engineer_runtime.column_semantics import classify_column, METRIC_TOKENS, ISO_DATE_RE


class DatasetProfilerAgent:
    def __init__(self, dataset_path: Optional[str] = None, df: Optional[pd.DataFrame] = None):
        self.dataset_path = dataset_path
        self.df = df

    def run(self) -> Dict[str, Any]:
        df = self._load_dataset()  # profiling does not mutate the input
        total_rows = max(len(df), 1)

        col_profiles = []
        for col in df.columns:
            series = df[col]
            non_null = series.dropna()
            unique_count = int(series.nunique(dropna=True))
            unique_ratio = round(float(unique_count / total_rows), 4)

            col_profile = {
                "name": str(col),
                "dtype": str(series.dtype),
                "null_count": int(series.isna().sum()),
                "null_pct": round(float(series.isna().mean() * 100), 2) if len(df) > 0 else 0.0,
                "non_null_pct": round(float(series.notna().mean() * 100), 2) if len(df) > 0 else 0.0,
                "unique_count": unique_count,
                "unique_ratio": unique_ratio,
                "sample_values": [self._safe_value(v) for v in non_null.head(5).tolist()],
                "is_candidate_key": False,
                "possible_pii": False,
                "semantic_type": "unknown",
                "stats": {
                    "min": None,
                    "max": None,
                    "mean": None,
                    "median": None
                }
            }

            col_profile["is_candidate_key"] = (
                col_profile["null_count"] == 0 and col_profile["unique_count"] == len(df)
            )

            classification = classify_column(col, series)
            col_profile.update(classification)
            # Count possible literal placeholders across all loaded values.
            # This is advisory: tokens are not silently converted to null.
            col_profile["placeholder_candidate_count"] = int(non_null.map(
                lambda value: isinstance(value, str) and value.strip().upper()
                in {"ERROR", "UNKNOWN", "N/A", "NULL", "?"}
            ).sum())
            # Do not present raw examples from protected or PII-like columns.
            if classification["protected"] or classification["possible_pii"]:
                col_profile["sample_values"] = []

            if classification["semantic_type"] in {"metric", "numeric"}:
                numeric_series = pd.to_numeric(series, errors="coerce").dropna()
                if len(numeric_series) > 0:
                    col_profile["stats"]["min"] = round(float(numeric_series.min()), 4)
                    col_profile["stats"]["max"] = round(float(numeric_series.max()), 4)
                    col_profile["stats"]["mean"] = round(float(numeric_series.mean()), 4)
                    col_profile["stats"]["median"] = round(float(numeric_series.median()), 4)

            col_profiles.append(col_profile)

        numeric_cols = [c for c in col_profiles if c["semantic_type"] in ("metric", "numeric")]
        cat_cols = [c for c in col_profiles if c["semantic_type"] == "categorical"]
        datetime_cols_list = [c for c in col_profiles if c["semantic_type"] == "datetime"]
        id_cols = [c for c in col_profiles if c["semantic_type"] == "id"]

        date_range_start = None
        date_range_end = None
        # Date coverage is computed only from native datetime columns or fully
        # ISO-like values. Ambiguous day/month text is NOT guessed for display.
        for column in df.columns:
            series = df[column]
            classification = next(c for c in col_profiles if c["name"] == str(column))
            if classification["semantic_type"] != "datetime":
                continue
            non_null = series.dropna()
            if non_null.empty:
                continue
            if not pd.api.types.is_datetime64_any_dtype(series):
                values = non_null.astype(str).str.strip()
                if not values.map(lambda value: bool(ISO_DATE_RE.fullmatch(value))).all():
                    continue
                parsed = pd.to_datetime(values, format="ISO8601", errors="coerce")
            else:
                parsed = series
            try:
                parsed = parsed.dropna()
                if len(parsed):
                    date_range_start = str(parsed.min().date())
                    date_range_end = str(parsed.max().date())
                    break
            except (AttributeError, TypeError, ValueError):
                continue

        metric_candidates = [
            column["name"] for column in col_profiles
            if column["semantic_type"] in {"metric", "numeric"}
            and set(column_tokens(column["name"])) & METRIC_TOKENS
        ]
        if not metric_candidates:
            metric_candidates = [column["name"] for column in numeric_cols[:3]]

        profile = {
            "row_count": int(len(df)),
            "column_count": int(len(df.columns)),
            "duplicate_rows": int(df.duplicated().sum()),
            "overall_missing_pct": self._safe_missing_pct(df),
            "numeric_column_count": len(numeric_cols),
            "categorical_column_count": len(cat_cols),
            "datetime_column_count": len(datetime_cols_list),
            "id_column_count": len(id_cols),
            "date_range_start": date_range_start,
            "date_range_end": date_range_end,
            "metric_candidates": metric_candidates[:6],
            "column_profiles": col_profiles,
            "columns": col_profiles,
        }

        return {
            "profile": profile,
            "markdown": self._to_markdown(profile)
        }

    def _load_dataset(self) -> pd.DataFrame:
        if self.df is not None:
            return self.df
        if not self.dataset_path:
            raise ValueError("Either dataset_path or df must be provided.")
        return load_dataframe(self.dataset_path)

    def _infer_semantic_type(
        self, col_name: str, dtype: str, is_candidate_key: bool,
        unique_ratio: float = 0.0, series: Optional[pd.Series] = None
    ) -> str:
        """Compatibility adapter for callers of the old inference helper."""
        if series is None:
            # Never infer a decisive semantic type from name alone.
            series = pd.Series([], dtype=dtype if dtype != "object" else "object")
        return classify_column(col_name, series)["semantic_type"]

    def _safe_missing_pct(self, df: pd.DataFrame) -> float:
        if len(df) == 0 or len(df.columns) == 0:
            return 0.0
        value = float(df.isna().mean().mean() * 100)
        return 0.0 if pd.isna(value) else round(value, 2)

    def _safe_value(self, value):
        if pd.isna(value):
            return None
        return str(value)

    def _to_markdown(self, profile: Dict[str, Any]) -> str:
        lines = []
        lines.append("# Dataset Profile Report\n")
        lines.append(f"- **Rows:** {profile['row_count']}")
        lines.append(f"- **Columns:** {profile['column_count']}")
        lines.append(f"- **Duplicate Rows:** {profile['duplicate_rows']}")
        lines.append(f"- **Overall Missing %:** {profile['overall_missing_pct']}")
        lines.append(f"- **Numeric columns:** {profile['numeric_column_count']}")
        lines.append(f"- **Categorical columns:** {profile['categorical_column_count']}")
        lines.append(f"- **Datetime columns:** {profile['datetime_column_count']}")
        if profile.get("date_range_start"):
            lines.append(f"- **Date range:** {profile['date_range_start']} → {profile['date_range_end']}")
        if profile.get("metric_candidates"):
            lines.append(f"- **Metric candidates:** {', '.join(profile['metric_candidates'])}")
        lines.append("\n## Columns Overview\n")

        for col in profile["columns"]:
            lines.append(f"### `{col['name']}`")
            lines.append(f"- Type: `{col['dtype']}`")
            lines.append(f"- Semantic Type: `{col['semantic_type']}`")
            lines.append(f"- Nulls: {col['null_count']} ({col['null_pct']:.2f}%)")
            lines.append(f"- Unique values: {col['unique_count']}")
            lines.append(f"- Candidate Key: {'Yes' if col['is_candidate_key'] else 'No'}")
            lines.append(f"- Possible PII: {'Yes' if col['possible_pii'] else 'No'}")

            stats = col.get("stats", {})
            if stats.get("min") is not None:
                lines.append(f"- Min: {stats['min']}")
                lines.append(f"- Max: {stats['max']}")
                lines.append(f"- Mean: {stats['mean']}")
                lines.append(f"- Median: {stats['median']}")

            if col.get("sample_values"):
                lines.append(f"- Sample Values: {', '.join(map(str, col['sample_values']))}")

            lines.append("")

        return "\n".join(lines)