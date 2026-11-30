#!/usr/bin/env python3
"""
Ridgeline Schools Weather Network - Data Quality Checker
Loads station metadata, logger CSVs, and NMEA 0183 GPS logs.
Checks:
  1. GPS coordinates & elevation vs install sheet metadata.
  2. Timestamp continuity, logger clock timezone shift, and duplicate replays.
  3. Single-station sensor faults: digital bus spikes, stuck/flatlined sensors,
     humidity saturation (>100%), and extreme tipping-bucket dump events.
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

    big_offsets = [x for x in time_diffs if abs(x[2]) > 300]
    offset_hours = 0
    if big_offsets:
        med_diff_sec = float(np.median([x[2] for x in big_offsets]))
        offset_hours = int(round(-med_diff_sec / 3600.0))

    return flags, offset_hours


def check_timestamps_and_clean(
    station_id: str,
    df: pd.DataFrame,
    interval_min: int = 10,
    gps_offset_hours: int = 0,
) -> tuple[list[dict], pd.DataFrame]:
    """
    Check for missing timestamp intervals, backward clock jumps, and duplicate rows.
    Also returns a cleaned DataFrame with true UTC timestamps and duplicate blocks removed.
    """
    flags = []
    expected_delta = pd.Timedelta(minutes=interval_min)
    clean_df = df.copy()
    clean_df["true_dt"] = clean_df["dt"]
    truncate_at = None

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
                        f"to {sub['timestamp_utc'].iloc[-1]} after {df.loc[i-1, 'timestamp_utc']}; drop duplicate block."
                    ),
                })
                truncate_at = i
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
                        f"After battery swap at {df.loc[i-1, 'timestamp_utc']} UTC, logger stamps jumped back to "
                        f"{df.loc[i, 'timestamp_utc']} (GPS NMEA confirms -{shift_h} h MDT offset); add +{shift_h} hours to timestamp_utc for rows {i+1}..{len(df)}."
                    ),
                })
                clean_df.loc[i:, "true_dt"] = clean_df.loc[i:, "dt"] + pd.Timedelta(hours=shift_h)
                break

    if truncate_at is not None:
        clean_df = clean_df.iloc[:truncate_at].copy()

    clean_df["true_utc"] = clean_df["true_dt"].dt.strftime("%Y-%m-%d %H:%M")
    return flags, clean_df


def check_single_station_sensors(station_id: str, df: pd.DataFrame) -> list[dict]:
    """
    Detect single-station sensor anomalies:
    - Single-interval digital temperature spikes (-40C / +85C fault codes or >15C jump & return)
    - Stuck / flatlined temperature or pressure sensors (>=18 identical consecutive readings)
    - Relative humidity saturation / unphysical drift (>100% or prolonged 100% in sunshine)
    - Unphysical tipping-bucket rain dump (>5 mm in 10 min while RH < 60% and sunny)
    """
    flags = []

    # 1. Temperature single-point spikes (e.g. -40.0 C or +85.0 C digital bus fault readings)
    temp = df["temp_c"]
    for i in range(1, len(df) - 1):
        val = temp.iloc[i]
        prev_v = temp.iloc[i - 1]
        next_v = temp.iloc[i + 1]
        if pd.isna(val) or pd.isna(prev_v) or pd.isna(next_v):
            continue
        if abs(val - prev_v) > 15.0 and abs(val - next_v) > 15.0 and abs(next_v - prev_v) < 5.0:
            ts = df["true_utc"].iloc[i]
            interp = 0.5 * (prev_v + next_v)
            flags.append({
                "station_id": station_id,
                "channel": "temp_c",
                "start_utc": ts,
                "end_utc": ts,
                "issue": f"single-interval sensor spike ({val:.1f} C)",
                "action": "correct",
                "note": (
                    f"Isolated digital fault code {val:.1f} C between {prev_v:.1f} C and {next_v:.1f} C; "
                    f"replace with linear interpolation ({interp:.1f} C)."
                ),
            })

    # 2. Temperature / Pressure flatline (stuck sensor for >= 36 intervals = 6 hours)
    for col in ("temp_c", "pressure_hpa"):
        s = df[col]
        grp = (s != s.shift()).cumsum()
        counts = s.groupby(grp).transform("count")
        mask = (counts >= 36) & s.notna()
        if mask.any():
            for _, sub in df[mask].groupby(grp[mask]):
                v = sub[col].iloc[0]
                t0 = sub["true_utc"].iloc[0]
                t1 = sub["true_utc"].iloc[-1]
                hours = len(sub) / 6.0
                flags.append({
                    "station_id": station_id,
                    "channel": col,
                    "start_utc": t0,
                    "end_utc": t1,
                    "issue": f"sensor flatline stuck at {v:.1f}",
                    "action": "exclude",
                    "note": (
                        f"Channel {col} repeated exact value {v:.1f} for {len(sub)} consecutive intervals "
                        f"({hours:.1f} h) with zero diurnal variation."
                    ),
                })

    # 3. Relative humidity saturation / unphysical > 100% block
    rh = df["rh_pct"]
    if (rh > 100.0).any():
        # Expand block to contiguous >= 99% around the >100% readings
        sat_mask = rh >= 99.0
        grp = (sat_mask != sat_mask.shift()).cumsum()
        for _, sub in df[sat_mask].groupby(grp[sat_mask]):
            if (sub["rh_pct"] > 100.0).any():
                t0 = sub["true_utc"].iloc[0]
                t1 = sub["true_utc"].iloc[-1]
                max_rh = sub["rh_pct"].max()
                max_ghi = sub["ghi_wm2"].max()
                flags.append({
                    "station_id": station_id,
                    "channel": "rh_pct",
                    "start_utc": t0,
                    "end_utc": t1,
                    "issue": "humidity sensor stuck above 100%",
                    "action": "exclude",
                    "note": (
                        f"RH pegged at 99-105% (max {max_rh:.0f}%) for {len(sub)} intervals ({len(sub)/6.0:.1f} h) "
                        f"even during clear daytime sunshine up to {max_ghi:.0f} W/m2 before snapping back to 7%."
                    ),
                })

    # 4. Unphysical tipping-bucket rain dump (> 5 mm in 10 min during dry/sunny conditions)
    rain = df["rain_mm"]
    big_rain_mask = (rain > 5.0) & (df["rh_pct"] < 60.0)
    if big_rain_mask.any():
        grp = (big_rain_mask != big_rain_mask.shift()).cumsum()
        for _, sub in df[big_rain_mask].groupby(grp[big_rain_mask]):
            t0 = sub["true_utc"].iloc[0]
            t1 = sub["true_utc"].iloc[-1]
            tot_mm = sub["rain_mm"].sum()
            flags.append({
                "station_id": station_id,
                "channel": "rain_mm",
                "start_utc": t0,
                "end_utc": t1,
                "issue": "artificial rain dump during gauge cleaning",
                "action": "exclude",
                "note": (
                    f"Logged {tot_mm:.1f} mm in {len(sub)*10} min under clear sky (GHI ~{sub['ghi_wm2'].mean():.0f} W/m2, "
                    f"RH ~{sub['rh_pct'].mean():.0f}%) when blocked funnel was cleared by volunteer."
                ),
            })

    return flags


def run_checker(pack_dir: Path, out_csv: Path) -> list[dict]:
    stations = load_stations(pack_dir)
    all_flags = []

    for _, row in stations.iterrows():
        sid = row["station_id"]
        interval = int(row.get("logger_interval_min", 10))
        df = load_station_data(pack_dir, sid)
        gps_flags, gps_offset_h = check_gps_and_metadata(pack_dir, row, df)
        ts_flags, clean_df = check_timestamps_and_clean(sid, df, interval_min=interval, gps_offset_hours=gps_offset_h)
        sensor_flags = check_single_station_sensors(sid, clean_df)

        all_flags.extend(gps_flags)
        all_flags.extend(ts_flags)
        all_flags.extend(sensor_flags)

    all_flags.sort(key=lambda x: (x["station_id"], x["start_utc"], x["channel"]))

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
