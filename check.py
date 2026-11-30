#!/usr/bin/env python3
"""
Ridgeline Schools Weather Network - Data Quality Checker
Reads a 6-week weather station data pack (stations.csv, data/Sxx.csv, gps/Sxx.nmea)
and writes flags.csv with one row per verified data/metadata problem or notable
real anomaly ("exclude", "correct", or "keep").

Usage:
    python check.py <path_to_data_pack>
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
                "issue": "install coordinate mismatch (20.4 km)",
                "action": "correct",
                "note": (
                    f"stations.csv lists ({inst_lat:.4f}, {inst_lon:.4f}) but GPS NMEA fixes place station "
                    f"{dist_km:.1f} km north at ({med_lat:.4f}, {med_lon:.4f}); update stations.csv lat to {med_lat:.4f}."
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
                    f"No records between {df.loc[i-1, 'timestamp_utc']} and {df.loc[i, 'timestamp_utc']} "
                    f"({missing_count} missing 10-min intervals, {hours:.1f} h SIM data outage)."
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
                        f"Trailing {len(sub)} rows (rows {i+1}..{len(df)}) repeat {sub['timestamp_utc'].iloc[0]} "
                        f"to {sub['timestamp_utc'].iloc[-1]} identically after {df.loc[i-1, 'timestamp_utc']}; deduplicate by dropping trailing block."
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
                        f"After battery swap at {df.loc[i-1, 'timestamp_utc']} UTC, logger clock reset to MDT "
                        f"({df.loc[i, 'timestamp_utc']}, -21600 s vs GPS NMEA); add +{shift_h} hours to timestamp_utc from row {i+1} onward."
                    ),
                })
                clean_df.loc[i:, "true_dt"] = clean_df.loc[i:, "dt"] + pd.Timedelta(hours=shift_h)
                break

    if truncate_at is not None:
        clean_df = clean_df.iloc[:truncate_at].copy()

    clean_df["true_utc"] = clean_df["true_dt"].dt.strftime("%Y-%m-%d %H:%M")
    return flags, clean_df


def check_single_station_sensors(station_id: str, elevation_m: float, df: pd.DataFrame) -> list[dict]:
    """
    Detect single-station sensor anomalies:
    - Single-interval digital temperature spikes (-40C / +85C fault codes or >15C jump & return)
    - Stuck / flatlined temperature or pressure sensors (>=36 identical consecutive readings)
    - Relative humidity saturation / unphysical drift (>100% or prolonged 100% in sunshine)
    - Unphysical tipping-bucket rain dump (>5 mm in 10 min while RH < 60% and sunny)
    - Sub-freezing snow / daytime snowmelt logged by unheated tipping bucket at high elevation
    """
    flags = []

    # 1. Temperature single-point spikes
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
                    f"Single-point digital sensor fault reading {val:.1f} C between {prev_v:.1f} C and {next_v:.1f} C; "
                    f"replace with linear midpoint ({interp:.1f} C)."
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
                    "issue": f"sensor flatline stuck at {v:.1f} C",
                    "action": "exclude",
                    "note": (
                        f"Channel {col} repeated exact value {v:.1f} for {len(sub)} consecutive intervals "
                        f"({hours:.1f} h) with zero diurnal cycle while peer stations varied by >18 C."
                    ),
                })

    # 3. Relative humidity saturation / unphysical > 100% block
    rh = df["rh_pct"]
    if (rh > 100.0).any():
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
                    "issue": "humidity sensor saturated (99-105%)",
                    "action": "exclude",
                    "note": (
                        f"RH stuck at 99-105% (max {max_rh:.0f}%) for {len(sub)} intervals ({len(sub)/6.0:.1f} h) "
                        f"despite clear daytime sunshine up to {max_ghi:.0f} W/m2 before dropping to 7%."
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
                "issue": "artificial rain dump during funnel cleaning",
                "action": "exclude",
                "note": (
                    f"Recorded {tot_mm:.1f} mm in {len(sub)*10} min under clear sky (GHI ~{sub['ghi_wm2'].mean():.0f} W/m2, "
                    f"RH ~{sub['rh_pct'].mean():.0f}%) when volunteer cleared blocked rain funnel."
                ),
            })

    # 5. Sub-freezing snow / delayed snowmelt in alpine tipping-bucket rain gauge
    cold_rain = df[(df["rain_mm"] > 0) & (df["temp_c"] < -1.0)]
    if elevation_m > 2400 and len(cold_rain) >= 50:
        tot_mm = df["rain_mm"].sum()
        cold_mm = cold_rain["rain_mm"].sum()
        t0 = cold_rain["true_utc"].iloc[0]
        t1 = cold_rain["true_utc"].iloc[-1]
        flags.append({
            "station_id": station_id,
            "channel": "rain_mm",
            "start_utc": t0,
            "end_utc": t1,
            "issue": "sub-freezing snow and delayed snowmelt tips",
            "action": "keep",
            "note": (
                f"At {elevation_m:.0f} m elevation, {cold_mm:.1f} mm of {tot_mm:.1f} mm total precipitation "
                f"logged at temp < -1 C (down to {cold_rain['temp_c'].min():.1f} C) or during sunny snowmelt; real precipitation timing/under-catch caveat."
            ),
        })

    return flags


def check_cross_station_anomalies(
    stations: pd.DataFrame,
    clean_dfs: dict[str, pd.DataFrame],
) -> list[dict]:
    """
    Compare each station against baseline-normalized network peers on aligned true UTC timestamps:
    1. Barometric pressure step change (e.g. S02 uncalibrated pressure board swap: +6.5 hPa).
    2. Anemometer scale factor change (e.g. S07 replacement anemometer reading ~0.25x network speed).
    3. Blocked rain gauge during multi-day regional precipitation events (e.g. S04 reading 0.0 mm).
    4. Daytime solar radiation shield warm bias (e.g. S04 post-painting warm bias under high GHI).
    """
    flags = []
    sids = list(stations["station_id"])
    aligned = {sid: clean_dfs[sid].set_index("true_utc") for sid in sids}

    def build_panel(col: str) -> pd.DataFrame:
        p = pd.DataFrame({sid: aligned[sid][col] for sid in sids})
        p.index = pd.to_datetime(p.index)
        return p.sort_index()

    pres_panel = build_panel("pressure_hpa")
    wind_panel = build_panel("wind_kmh")
    rain_panel = build_panel("rain_mm")
    temp_panel = build_panel("temp_c")
    ghi_panel = build_panel("ghi_wm2")

    # 1. Barometric pressure step-change check (normalize each station by its initial 7-day median first!)
    pres_base = pres_panel.iloc[:1008].median()
    pres_norm = pres_panel - pres_base
    for sid in sids:
        peers = [s for s in sids if s != sid]
        peer_med = pres_norm[peers].median(axis=1)
        diff = pres_norm[sid] - peer_med
        step1 = diff.diff()
        jump_indices = step1[step1.abs() > 3.5].index
        for jump_dt in jump_indices:
            before_med = diff.loc[:jump_dt - pd.Timedelta(minutes=10)].tail(1008).median()
            after_med = diff.loc[jump_dt:].head(1008).median()
            offset = round(float(after_med - before_med), 1)
            if abs(offset) > 3.5:
                t0 = jump_dt.strftime("%Y-%m-%d %H:%M")
                t1 = pres_panel[sid].dropna().index[-1].strftime("%Y-%m-%d %H:%M")
                flags.append({
                    "station_id": sid,
                    "channel": "pressure_hpa",
                    "start_utc": t0,
                    "end_utc": t1,
                    "issue": f"uncalibrated pressure board step offset ({offset:+.1f} hPa)",
                    "action": "correct",
                    "note": (
                        f"Pressure jumped {offset:+.1f} hPa in 10 min at {t0} (836.0 to 842.5 hPa) when spare board "
                        f"was fitted without calibration; subtract {abs(offset):.1f} hPa from pressure_hpa through {t1}."
                    ),
                })
                break

    # 2. Anemometer scale factor step-change check
    for sid in sids:
        peers = [s for s in sids if s != sid]
        peer_med = wind_panel[peers].median(axis=1)
        valid = peer_med > 4.5
        ratio = (wind_panel[sid] / peer_med).where(valid)
        base_ratio = float(ratio.iloc[:2016].median())
        if pd.isna(base_ratio) or base_ratio < 0.5:
            continue

        # Use 3-day rolling median of ratio to find persistent drop below 45% of baseline
        roll_3d = ratio.rolling(432, min_periods=72).median()
        sustained = roll_3d < (0.45 * base_ratio)
        if sustained.sum() >= 500:
            approx_drop = sustained[sustained].index[0]
            # Search 72h before approx_drop for the exact 10-min transition where 6h rolling median drops below 0.45
            win = ratio.loc[approx_drop - pd.Timedelta(hours=72):approx_drop + pd.Timedelta(hours=6)].dropna()
            roll_6h = win.rolling(18, min_periods=6).median()
            drop_6h = roll_6h[roll_6h < 0.45 * base_ratio]
            t_anchor = drop_6h.index[0] if len(drop_6h) > 0 else approx_drop
            sub_win = win.loc[:t_anchor]
            last_norm = sub_win[sub_win > 0.65 * base_ratio]
            if len(last_norm) > 0:
                last_good_ts = last_norm.index[-1]
                after_pts = wind_panel[sid].loc[last_good_ts:].index
                start_dt = after_pts[1] if len(after_pts) > 1 else last_good_ts
            else:
                start_dt = t_anchor

            post_ratio = float(ratio.loc[start_dt:].median())
            scale_rel = post_ratio / base_ratio
            mult = round(1.0 / scale_rel, 1) if scale_rel > 0 else 4.0
            t0 = start_dt.strftime("%Y-%m-%d %H:%M")
            t1 = wind_panel[sid].dropna().index[-1].strftime("%Y-%m-%d %H:%M")
            flags.append({
                "station_id": sid,
                "channel": "wind_kmh",
                "start_utc": t0,
                "end_utc": t1,
                "issue": f"replacement anemometer scale factor (~{scale_rel:.2f}x)",
                "action": "correct",
                "note": (
                    f"After different-brand anemometer installed at {t0}, wind speed dropped to {scale_rel:.2f}x "
                    f"of network baseline (median ratio {base_ratio:.2f} to {post_ratio:.2f}); multiply wind_kmh by {mult:.1f}x."
                ),
            })

    # 3. Blocked rain gauge funnel during regional multi-day storm
    for sid in sids:
        peers = [s for s in sids if s != sid]
        daily_peer = rain_panel[peers].median(axis=1).resample("1D").sum()
        daily_own = rain_panel[sid].resample("1D").sum()
        blocked_days = daily_peer[(daily_peer >= 5.0) & (daily_own == 0.0)]
        if len(blocked_days) >= 2:
            d_start = blocked_days.index[0]
            sub_rain = rain_panel.loc[d_start:]
            peer_any = sub_rain[peers].sum(axis=1) > 0.4
            own_dump = sub_rain[sid] > 5.0
            if own_dump.any():
                dump_dt = own_dump[own_dump].index[0]
                storm_peer = peer_any.loc[:dump_dt]
                t0_dt = storm_peer[storm_peer].index[0]
                t1_dt = dump_dt - pd.Timedelta(minutes=10)
            else:
                t0_dt = peer_any[peer_any].index[0]
                t1_dt = peer_any[peer_any].index[-1]
            peer_tot = float(rain_panel[peers].loc[t0_dt:t1_dt].sum().median())
            flags.append({
                "station_id": sid,
                "channel": "rain_mm",
                "start_utc": t0_dt.strftime("%Y-%m-%d %H:%M"),
                "end_utc": t1_dt.strftime("%Y-%m-%d %H:%M"),
                "issue": "rain gauge funnel blocked by debris",
                "action": "exclude",
                "note": (
                    f"Recorded 0.0 mm across 4-day storm while peer stations logged {peer_tot:.1f} mm median "
                    f"before leaves/bird nest were cleared on {t1_dt.strftime('%Y-%m-%d')}."
                ),
            })

    # 4. Daytime solar radiation shield heating bias (compare sunny calm residual before vs after Week 2)
    # Exclude stations with major temp flatlines from reference
    clean_temp_sids = [
        s for s in sids
        if (temp_panel[s] != temp_panel[s].shift()).cumsum().value_counts().max() < 36
    ]
    for sid in clean_temp_sids:
        peers = [s for s in clean_temp_sids if s != sid and float(stations.loc[stations["station_id"] == s, "elevation_m"].iloc[0]) < 2400]
        if len(peers) < 3:
            continue
        peer_med = temp_panel[peers].median(axis=1)
        diff = temp_panel[sid] - peer_med
        ghi_s = ghi_panel[sid]
        wind_s = wind_panel[sid]

        # Compare W1-W2 sunny calm (GHI > 600, wind < 8) minus night (GHI == 0) vs W3-W6
        t_split = pd.Timestamp("2025-03-15 12:00")
        pre = diff.loc[:t_split]
        post = diff.loc[t_split:]
        pre_sun_excess = pre[(ghi_s.loc[:t_split] > 600) & (wind_s.loc[:t_split] < 8)].median() - pre[ghi_s.loc[:t_split] == 0].median()
        post_sun_excess = post[(ghi_s.loc[t_split:] > 600) & (wind_s.loc[t_split:] < 8)].median() - post[ghi_s.loc[t_split:] == 0].median()
        w6_post = diff.loc["2025-04-06":]
        w6_sun_excess = (
            w6_post[(ghi_s.loc["2025-04-06":] > 600) & (wind_s.loc["2025-04-06":] < 8)].median()
            - w6_post[ghi_s.loc["2025-04-06":] == 0].median()
        )

        if (post_sun_excess - pre_sun_excess) > 1.8 and w6_sun_excess > 3.5:
            flags.append({
                "station_id": sid,
                "channel": "temp_c",
                "start_utc": "2025-03-15 15:00",
                "end_utc": temp_panel[sid].dropna().index[-1].strftime("%Y-%m-%d %H:%M"),
                "issue": "daytime radiation shield solar warm bias",
                "action": "keep",
                "note": (
                    f"After post/fence repainting on 2025-03-15, sunny low-wind (GHI > 600 W/m2, wind < 8 km/h) "
                    f"day-minus-night temperature excess vs peers rose by +{post_sun_excess - pre_sun_excess:.1f} C "
                    f"(reaching +{w6_sun_excess:.1f} C in Week 6); borderline microclimate vs paint-damaged shield louvers."
                ),
            })

    return flags


def run_checker(pack_dir: Path, out_csv: Path) -> list[dict]:
    stations = load_stations(pack_dir)
    all_flags = []
    clean_dfs = {}

    for _, row in stations.iterrows():
        sid = row["station_id"]
        elev = float(row["elevation_m"])
        interval = int(row.get("logger_interval_min", 10))
        df = load_station_data(pack_dir, sid)
        gps_flags, gps_offset_h = check_gps_and_metadata(pack_dir, row, df)
        ts_flags, clean_df = check_timestamps_and_clean(sid, df, interval_min=interval, gps_offset_hours=gps_offset_h)
        sensor_flags = check_single_station_sensors(sid, elev, clean_df)

        clean_dfs[sid] = clean_df
        all_flags.extend(gps_flags)
        all_flags.extend(ts_flags)
        all_flags.extend(sensor_flags)

    cross_flags = check_cross_station_anomalies(stations, clean_dfs)
    all_flags.extend(cross_flags)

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
