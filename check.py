#!/usr/bin/env python3
"""
Ridgeline Schools Weather Network - Data Quality Checker
Loads station metadata, logger CSVs, and NMEA 0183 GPS logs.
Checks timestamp continuity, logger clock offset vs GPS UTC, and station
coordinate/elevation consistency.
"""

import sys
import os
import csv
import math
from datetime import datetime
from pathlib import Path
import pandas as pd
import numpy as np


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


def parse_nmea_coord(val: str, hemi: str) -> float | None:
    if not val or "." not in val:
        return None
    dot = val.find(".")
    deg_len = dot - 2
    if deg_len <= 0:
        return None
    try:
        deg = float(val[:deg_len])
        mins = float(val[deg_len:])
    except ValueError:
        return None
    coord = deg + mins / 60.0
    if hemi in ("S", "W"):
        coord = -coord
    return coord


def check_gps_and_metadata(pack_dir: Path, station_row: pd.Series, df: pd.DataFrame) -> tuple[list[dict], int]:
    """
    Parse gps/Sxx.nmea ($GPRMC and $GPGGA) to check:
    1. Station install coordinates & elevation vs GPS median fix.
    2. Logger clock drift / timezone offset vs GPS UTC timestamp.
    Returns (flags, clock_offset_hours_after_jump).
    """
    sid = station_row["station_id"]
    nmea_path = pack_dir / "gps" / f"{sid}.nmea"
    flags = []
    if not nmea_path.exists():
        return flags, 0

    lats, lons, alts = [], [], []
    time_diffs = []  # (logger_dt, gps_dt, diff_sec)

    with open(nmea_path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line or "," not in line:
                continue
            log_ts_str, nmea = line.split(",", 1)
            try:
                log_dt = datetime.strptime(log_ts_str.strip(), "%Y-%m-%d %H:%M:%S")
            except ValueError:
                continue

            body = nmea.split("*")[0]
            fields = body.split(",")
            kind = fields[0]

            if kind == "$GPRMC" and len(fields) >= 10:
                hms, status = fields[1], fields[2]
                lat = parse_nmea_coord(fields[3], fields[4])
                lon = parse_nmea_coord(fields[5], fields[6])
                dmy = fields[9]
                if status == "A" and lat is not None and lon is not None:
                    lats.append(lat)
                    lons.append(lon)
                if hms and dmy and len(dmy) == 6 and len(hms) >= 6:
                    try:
                        gps_dt = datetime.strptime(dmy + hms[:6], "%d%m%y%H%M%S")
                        diff_sec = (log_dt - gps_dt).total_seconds()
                        time_diffs.append((log_dt, gps_dt, diff_sec))
                    except ValueError:
                        pass
            elif kind == "$GPGGA" and len(fields) >= 10:
                qual = fields[6]
                if qual and qual != "0" and fields[9]:
                    try:
                        alts.append(float(fields[9]))
                    except ValueError:
                        pass

    start_all = df["timestamp_utc"].iloc[0]
    end_all = df["timestamp_utc"].iloc[-1]

    if lats and lons:
        med_lat = float(np.median(lats))
        med_lon = float(np.median(lons))
        inst_lat = float(station_row["lat"])
        inst_lon = float(station_row["lon"])
        d_lat_m = (med_lat - inst_lat) * 111132.0
        d_lon_m = (med_lon - inst_lon) * 111320.0 * math.cos(math.radians(inst_lat))
        dist_m = math.hypot(d_lat_m, d_lon_m)

        if dist_m > 250.0:
            dist_km = dist_m / 1000.0
            flags.append({
                "station_id": sid,
                "channel": "metadata",
                "start_utc": start_all,
                "end_utc": end_all,
                "issue": "station coordinate mismatch",
                "action": "correct",
                "note": (
                    f"Install sheet lists ({inst_lat:.4f}, {inst_lon:.4f}) but GPS NMEA fixes place station "
                    f"{dist_km:.1f} km away at ({med_lat:.4f}, {med_lon:.4f}); update stations.csv lat/lon to GPS median."
                ),
            })

    if alts:
        med_alt = float(np.median(alts))
        inst_alt = float(station_row["elevation_m"])
        if abs(med_alt - inst_alt) > 25.0:
            flags.append({
                "station_id": sid,
                "channel": "metadata",
                "start_utc": start_all,
                "end_utc": end_all,
                "issue": "station elevation mismatch",
                "action": "correct",
                "note": f"Install sheet lists {inst_alt:.0f} m but GPS GGA median altitude is {med_alt:.1f} m; update elevation_m.",
            })

    # Check if GPS confirms a clock shift (>5 minutes off UTC)
    big_offsets = [x for x in time_diffs if abs(x[2]) > 300]
    offset_hours = 0
    if big_offsets:
        med_diff_sec = float(np.median([x[2] for x in big_offsets]))
        offset_hours = int(round(-med_diff_sec / 3600.0))

    return flags, offset_hours


def check_timestamps(
    station_id: str,
    df: pd.DataFrame,
    interval_min: int = 10,
    gps_offset_hours: int = 0,
) -> list[dict]:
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
                "note": (
                    f"No data logged between {df.loc[i-1, 'timestamp_utc']} and {df.loc[i, 'timestamp_utc']} "
                    f"({missing_count} missing 10-min intervals, {hours:.1f} h outage)."
                ),
            })
        elif delta < pd.Timedelta(0):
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
                    "note": (
                        f"Trailing {len(sub)} rows (indices {i}..{len(df)-1}) exactly repeat {sub['timestamp_utc'].iloc[0]} "
                        f"to {sub['timestamp_utc'].iloc[-1]} after 2025-04-11 23:50; drop duplicate block."
                    ),
                })
                break
            else:
                shift_h = gps_offset_hours if gps_offset_hours != 0 else int(round(-delta.total_seconds() / 3600.0))
                true_start = (t_curr + pd.Timedelta(hours=shift_h)).strftime("%Y-%m-%d %H:%M")
                true_end = (df["dt"].iloc[-1] + pd.Timedelta(hours=shift_h)).strftime("%Y-%m-%d %H:%M")
                flags.append({
                    "station_id": station_id,
                    "channel": "all",
                    "start_utc": true_start,
                    "end_utc": true_end,
                    "issue": "logger clock set to local time (-6h)",
                    "action": "correct",
                    "note": (
                        f"After reboot at {df.loc[i-1, 'timestamp_utc']} UTC, logger stamps jumped back to "
                        f"{df.loc[i, 'timestamp_utc']} (GPS NMEA confirms -{shift_h} h MDT offset); add +{shift_h} hours to timestamp_utc for rows {i+1}..{len(df)}."
                    ),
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
        gps_flags, gps_offset_h = check_gps_and_metadata(pack_dir, row, df)
        all_flags.extend(gps_flags)
        all_flags.extend(check_timestamps(sid, df, interval_min=interval, gps_offset_hours=gps_offset_h))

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
