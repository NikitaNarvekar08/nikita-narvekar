#!/usr/bin/env python3
"""
Ridgeline Schools Weather Network - Data Quality Checker
Initial skeleton: loads station metadata and logger CSVs, checks timestamp
monotonicity, missing intervals, and duplicate records.
"""

import sys
import os
import csv
from pathlib import Path
import pandas as pd


FLAG_COLUMNS = [
    "station_id",
    "channel",
    "start_utc",
    "end_utc",
    "issue",
    "action",
    "note",
]


def load_stations(pack_dir: Path) -> pd.DataFrame:
    stations_path = pack_dir / "stations.csv"
    if not stations_path.exists():
        raise FileNotFoundError(f"Missing stations.csv in {pack_dir}")
    df = pd.read_csv(stations_path)
    return df.sort_values("station_id").reset_index(drop=True)


def load_station_data(pack_dir: Path, station_id: str) -> pd.DataFrame:
    csv_path = pack_dir / "data" / f"{station_id}.csv"
    if not csv_path.exists():
        raise FileNotFoundError(f"Missing data file {csv_path}")
    df = pd.read_csv(csv_path)
    df["dt"] = pd.to_datetime(df["timestamp_utc"], format="%Y-%m-%d %H:%M", errors="coerce")
    return df


def check_timestamps(station_id: str, df: pd.DataFrame, interval_min: int = 10) -> list[dict]:
    """Check for missing timestamp intervals, backward clock jumps, and duplicate rows."""
    flags = []
    expected_delta = pd.Timedelta(minutes=interval_min)

    for i in range(1, len(df)):
        t_prev = df.loc[i - 1, "dt"]
        t_curr = df.loc[i, "dt"]
        if pd.isna(t_prev) or pd.isna(t_curr):
            continue

        delta = t_curr - t_prev
        if delta > expected_delta:
            gap_start = (t_prev + expected_delta).strftime("%Y-%m-%d %H:%M")
            gap_end = (t_curr - expected_delta).strftime("%Y-%m-%d %H:%M")
            missing_count = int(delta / expected_delta) - 1
            hours = (missing_count * interval_min) / 60.0
            flags.append({
                "station_id": station_id,
                "channel": "all",
                "start_utc": gap_start,
                "end_utc": gap_end,
                "issue": "missing telemetry gap",
                "action": "exclude",
                "note": f"Logger record jumps from {df.loc[i-1, 'timestamp_utc']} to {df.loc[i, 'timestamp_utc']} ({missing_count} missing intervals, ~{hours:.1f} h).",
            })
        elif delta < pd.Timedelta(0):
            # Check if this backward jump is a duplicate replay block at the end of the file
            sub = df.iloc[i:]
            prev_ts_set = set(df.iloc[:i]["timestamp_utc"])
            if all(ts in prev_ts_set for ts in sub["timestamp_utc"]):
                flags.append({
                    "station_id": station_id,
                    "channel": "all",
                    "start_utc": sub["timestamp_utc"].iloc[0],
                    "end_utc": sub["timestamp_utc"].iloc[-1],
                    "issue": "duplicate day replay",
                    "action": "exclude",
                    "note": f"Rows {i+1}..{len(df)} repeat {len(sub)} intervals ({sub['timestamp_utc'].iloc[0]} to {sub['timestamp_utc'].iloc[-1]}) already logged earlier; drop duplicate rows.",
                })
                break
            else:
                flags.append({
                    "station_id": station_id,
                    "channel": "all",
                    "start_utc": df.loc[i, "timestamp_utc"],
                    "end_utc": df["timestamp_utc"].iloc[-1],
                    "issue": "backward clock jump",
                    "action": "correct",
                    "note": f"Logger clock jumped backward from {df.loc[i-1, 'timestamp_utc']} to {df.loc[i, 'timestamp_utc']}.",
                })
                break

    return flags


def run_checker(pack_dir: Path, out_csv: Path) -> list[dict]:
    stations = load_stations(pack_dir)
    all_flags = []

    for _, row in stations.iterrows():
        sid = row["station_id"]
        interval = int(row.get("logger_interval_min", 10))
        df = load_station_data(pack_dir, sid)
        all_flags.extend(check_timestamps(sid, df, interval_min=interval))

    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FLAG_COLUMNS)
        writer.writeheader()
        writer.writerows(all_flags)

    return all_flags


def main():
    if len(sys.argv) < 2:
        print("Usage: python check.py <path_to_data_pack>", file=sys.stderr)
        sys.exit(1)

    pack_dir = Path(sys.argv[1])
    out_csv = Path("flags.csv")
    flags = run_checker(pack_dir, out_csv)
    print(f"Wrote {len(flags)} flags to {out_csv}")


if __name__ == "__main__":
    main()
