"""
analysis.py - GUI-free data helpers for AI Data Analyst.

Everything here is plain pandas / numpy so it can be tested without a window.
Data is kept as an all-object DataFrame where missing values are the empty
string "" (same convention as the original web app), and types are *inferred*
per column rather than stored.
"""
from __future__ import annotations

import json
import math
import warnings
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

# ------------------------------------------------------------------ loading


def _normalise(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df.columns = [str(c) for c in df.columns]
    df = df.astype(object)
    df = df.where(df.notna(), "")
    for col in df.columns:
        # nested JSON values -> text so every cell is a scalar
        df[col] = df[col].map(
            lambda v: json.dumps(v) if isinstance(v, (dict, list)) else v
        )
    return df.astype(object).reset_index(drop=True)


def load_file(path: str) -> pd.DataFrame:
    """Load CSV / TSV / JSON / XLSX / XLS into a normalised DataFrame."""
    p = Path(path)
    name = p.name.lower()

    if name.endswith((".csv", ".tsv")):
        sep = "\t" if name.endswith(".tsv") else ","
        last_err = None
        for enc in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                df = pd.read_csv(
                    p, sep=sep, dtype=str, keep_default_na=False, encoding=enc,
                    skip_blank_lines=True,
                )
                break
            except UnicodeDecodeError as e:
                last_err = e
        else:
            raise ValueError(f"Couldn't read that file: {last_err}")
    elif name.endswith(".json"):
        try:
            parsed = json.loads(p.read_text(encoding="utf-8-sig"))
        except Exception:
            raise ValueError("That JSON file couldn't be parsed.")
        if isinstance(parsed, dict):
            for key in ("data", "rows", "records"):
                if key in parsed:
                    parsed = parsed[key]
                    break
            else:
                parsed = next(iter(parsed.values()), [])
        if not isinstance(parsed, list) or not parsed:
            raise ValueError("Couldn't find any rows in that file.")
        if not all(isinstance(r, dict) for r in parsed):
            raise ValueError("JSON must be a list of objects (records).")
        df = pd.DataFrame(parsed)
    elif name.endswith((".xlsx", ".xls")):
        try:
            df = pd.read_excel(p, sheet_name=0, dtype=object)
        except Exception:
            raise ValueError("That Excel file couldn't be read.")
    else:
        raise ValueError(
            "Supported formats: CSV, TSV, JSON, XLS, XLSX. "
            "For a SQL export, download it as CSV first."
        )

    if df is None or len(df) == 0:
        raise ValueError("Couldn't find any rows in that file.")
    return _normalise(df)


# ----------------------------------------------------------- type inference


def empty_mask(s: pd.Series) -> pd.Series:
    return s.isna() | s.astype(str).str.strip().eq("")


def to_num_series(s: pd.Series) -> pd.Series:
    out = pd.to_numeric(s.astype(str).str.strip(), errors="coerce")
    return out.where(np.isfinite(out))


def to_num(v) -> float:
    return float(to_num_series(pd.Series([v])).iloc[0])


def _date_ratio(values: pd.Series) -> float:
    sample = values.astype(str)
    if len(sample) > 1000:
        sample = sample.sample(1000, random_state=0)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            dt = pd.to_datetime(sample, errors="coerce", format="mixed")
        except Exception:
            try:
                dt = pd.to_datetime(sample, errors="coerce")
            except Exception:
                return 0.0
    not_numeric = to_num_series(sample).isna()
    return float((dt.notna() & not_numeric).mean())


def infer_type(s: pd.Series) -> str:
    ne = s[~empty_mask(s)]
    if len(ne) == 0:
        return "empty"
    nums = to_num_series(ne)
    if nums.notna().mean() > 0.9:
        return "numeric"
    if _date_ratio(ne) > 0.9:
        return "date"
    uniq = ne.astype(str).nunique()
    if uniq <= 30 or uniq / len(ne) < 0.5:
        return "categorical"
    return "text"


# --------------------------------------------------------------- formatting


def fmt(n) -> str:
    if n is None:
        return "—"
    try:
        if isinstance(n, float) and math.isnan(n):
            return "—"
        if abs(n) >= 1000:
            s = f"{n:,.1f}"
            return s[:-2] if s.endswith(".0") else s
        return f"{round(float(n), 3):g}"
    except (TypeError, ValueError):
        return str(n)


# ----------------------------------------------------------------- profiling


def iqr_bounds(arr: np.ndarray) -> tuple[float, float]:
    q1, q3 = np.percentile(arr, [25, 75])
    iqr = q3 - q1
    return q1 - 1.5 * iqr, q3 + 1.5 * iqr


def compute_profile(df: pd.DataFrame) -> dict | None:
    if df is None or len(df) == 0:
        return None
    n = len(df)
    duplicates = int(df.astype(str).duplicated().sum())
    total_missing = 0
    cols = []
    for name in df.columns:
        s = df[name]
        miss_mask = empty_mask(s)
        missing = int(miss_mask.sum())
        total_missing += missing
        ctype = infer_type(s)
        ne = s[~miss_mask]
        col = {
            "name": name, "type": ctype, "missing": missing,
            "missing_pct": missing / n * 100,
            "unique": int(ne.astype(str).nunique()),
        }
        if ctype == "numeric":
            nums = to_num_series(ne).dropna().to_numpy(dtype=float)
            if len(nums) > 3:
                low, high = iqr_bounds(nums)
            else:
                low, high = -math.inf, math.inf
            col.update(
                min=float(nums.min()), max=float(nums.max()),
                mean=float(nums.mean()), median=float(np.median(nums)),
                std=float(nums.std(ddof=1)) if len(nums) > 1 else math.nan,
                outliers=int(((nums < low) | (nums > high)).sum()),
                bounds=(low, high),
            )
        elif ctype == "categorical":
            counts = Counter(ne.astype(str))
            col["top"] = counts.most_common(8)
        cols.append(col)

    numeric_cols = [c for c in cols if c["type"] == "numeric"]
    corr = []
    if len(numeric_cols) >= 2:
        num_df = pd.DataFrame({c["name"]: to_num_series(df[c["name"]]) for c in numeric_cols})
        corr = num_df.corr().fillna(0).to_numpy().tolist()
    return {
        "columns": cols, "row_count": n, "col_count": len(df.columns),
        "duplicates": duplicates, "total_missing": total_missing,
        "numeric_cols": numeric_cols, "corr": corr,
    }


def build_summary(profile: dict, file_name: str) -> str:
    if not profile:
        return ""
    lines = []
    for c in profile["columns"]:
        if c["type"] == "numeric":
            lines.append(
                f"- {c['name']} (numeric): min={fmt(c['min'])}, max={fmt(c['max'])}, "
                f"mean={fmt(c['mean'])}, median={fmt(c['median'])}, std={fmt(c['std'])}, "
                f"missing={c['missing']}, outliers={c['outliers']}"
            )
        elif c["type"] == "categorical":
            top = ", ".join(f"{v}({k})" for v, k in c["top"])
            lines.append(
                f"- {c['name']} (categorical): {c['unique']} unique, top values: {top}, "
                f"missing={c['missing']}"
            )
        else:
            lines.append(f"- {c['name']} ({c['type']}): {c['unique']} unique, missing={c['missing']}")
    corr_lines = ""
    nc = profile["numeric_cols"]
    if len(nc) >= 2:
        pairs = [
            f"{nc[i]['name']} vs {nc[j]['name']}: r={fmt(profile['corr'][i][j])}"
            for i in range(len(nc)) for j in range(i + 1, len(nc))
        ]
        corr_lines = "\nCorrelations:\n" + "\n".join(pairs)
    return (
        f'Dataset "{file_name}": {profile["row_count"]} rows, {profile["col_count"]} columns, '
        f'{profile["duplicates"]} duplicate rows, {profile["total_missing"]} missing values total.'
        f"\n\nColumns:\n" + "\n".join(lines) + corr_lines
    )


# ------------------------------------------------------------------ cleaning


def fill_missing(df, col, method, custom="", profile_col=None):
    mask = empty_mask(df[col])
    if method in ("mean", "median"):
        fill = round(profile_col[method], 3)
    elif method == "mode":
        ne = df[col][~mask]
        fill = Counter(ne).most_common(1)[0][0] if len(ne) else ""
    else:
        fill = custom
    out = df.copy()
    out[col] = out[col].astype(object)
    out.loc[mask, col] = fill
    return out


def drop_missing(df, col):
    return df[~empty_mask(df[col])].reset_index(drop=True)


def remove_duplicates(df):
    return df.loc[~df.astype(str).duplicated()].reset_index(drop=True)


def remove_outliers(df, col, bounds):
    nums = to_num_series(df[col])
    keep = nums.isna() | ((nums >= bounds[0]) & (nums <= bounds[1]))
    return df[keep].reset_index(drop=True)


def convert_type(df, col, to):
    out = df.copy()
    if to == "number":
        nums = to_num_series(out[col])
        out[col] = nums.astype(object).where(nums.notna(), "")
    else:
        out[col] = out[col].astype(str).astype(object)
    return out


# -------------------------------------------------------------------- charts


def histogram(df, col, bins=12):
    nums = to_num_series(df[col]).dropna().to_numpy(dtype=float)
    if len(nums) == 0:
        return [], []
    lo, hi = nums.min(), nums.max()
    width = (hi - lo) / bins or 1
    counts = [0] * bins
    for n in nums:
        i = min(max(int((n - lo) // width), 0), bins - 1)
        counts[i] += 1
    return [fmt(lo + i * width) for i in range(bins)], counts


def scatter_points(df, x, y):
    xs, ys = to_num_series(df[x]), to_num_series(df[y])
    ok = xs.notna() & ys.notna()
    return xs[ok].tolist(), ys[ok].tolist()


# ------------------------------------------------------------------- reports


def build_report(profile, file_name, log, insights) -> str:
    parts = []
    for c in profile["columns"]:
        if c["type"] == "numeric":
            body = (
                f"- min: {fmt(c['min'])}, max: {fmt(c['max'])}, mean: {fmt(c['mean'])}, "
                f"median: {fmt(c['median'])}, std: {fmt(c['std'])}\n- outliers (IQR): {c['outliers']}"
            )
        elif c["type"] == "categorical":
            body = (
                f"- unique values: {c['unique']}\n- top values: "
                + ", ".join(f"{v} ({k})" for v, k in c["top"])
            )
        else:
            body = f"- unique values: {c['unique']}"
        parts.append(
            f"### {c['name']} ({c['type']})\n{body}\n- missing: {c['missing']} ({fmt(c['missing_pct'])}%)\n"
        )
    actions = "\n".join(f"- {l}" for l in log) if log else "- none"
    return (
        f"# Data Analysis Report\n\n**Dataset:** {file_name}\n"
        f"**Rows:** {profile['row_count']}  **Columns:** {profile['col_count']}  "
        f"**Duplicates:** {profile['duplicates']}  **Missing values:** {profile['total_missing']}\n\n"
        f"## Column Profile\n\n" + "\n".join(parts) +
        f"\n\n## Cleaning Actions Applied\n{actions}\n\n## AI-Generated Insights\n"
        f"{insights or '_Not generated yet — visit the Insights tab._'}\n"
    )
