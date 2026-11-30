Nikita Narvekar
moamee07@gmail.com
Video link:(https://drive.google.com/file/d/1b5HRWF_6PUS3xQeWv789JYeGrgkxNXNl/view?usp=drive_link)
Run: python check.py /path/to/ridgeline_data_pack

# Ridgeline Schools Weather Network — Data Quality Checker

Automated data quality checker and coordinator health brief for the 8-station Ridgeline Schools Weather Network. Given a 6-week station data pack (`stations.csv`, `data/Sxx.csv`, `gps/Sxx.nmea`), `check.py` audits every station against physical sensor bounds, GPS NMEA time/location references, and baseline-normalized network peers, writing `flags.csv` into the current working directory.

## How to Run

### Prerequisites
- Python 3.10+ with `pandas` and `numpy` (`pip install pandas numpy`)

### One-Command Execution
```bash
python check.py /path/to/ridgeline_data_pack
```
This reads the specified data pack directory and writes `flags.csv` into the directory from which you run the command.

## What Each Check Does

1. **NMEA 0183 GPS Coordinate, Elevation & Clock Verification (`check_gps_and_metadata`)**
   - Parses hourly `$GPRMC` and `$GPGGA` sentences in `gps/Sxx.nmea`.
   - Computes the median valid GPS latitude, longitude, and altitude for each station and flags discrepancies `> 250 m` horizontally or `> 25 m` vertically against `stations.csv` (catching **`S05`**'s `20.4 km` latitude discrepancy: `39.5700°N` on the install sheet vs `39.7540°N` in GPS).
   - Compares the logger timestamp prefix against true `$GPRMC` UTC date/time to measure exact timezone/clock offsets (confirming **`S06`**'s `-21,600 s` / `-6 h` Mountain Daylight Time clock shift after its 24 March battery swap).

2. **Timestamp Continuity, Clock Jumps & Duplicate Packet Replays (`check_timestamps_and_clean`)**
   - Checks `timestamp_utc` monotonicity against `logger_interval_min` (`10 min`).
   - Flags telemetry outages (`delta > 10 min`, catching **`S08`**'s 35.7-hour SIM outage from `2025-03-16 14:00` to `2025-03-18 01:30`).
   - Distinguishes backward clock shifts (**`S06`** jumping back 6 hours to local MDT at row 3410) from trailing duplicate replay blocks (**`S08`** repeating all 144 rows of `2025-04-05` after `2025-04-11 23:50`).
   - Reconstructs aligned true-UTC timestamps and strips duplicate trailing blocks before passing data to cross-station checks.

3. **Single-Station Sensor Faults (`check_single_station_sensors`)**
   - **Digital bus fault spikes:** Detects isolated 10-minute temperature excursions (`> 15 °C` jump and immediate return, such as **`S03`**'s `-40.0 °C` open-bus faults on 5 March & 2 April and `+85.0 °C` power-on reset values on 12 March & 8 April) and marks them `correct` via linear midpoint interpolation.
   - **Stuck / flatlined sensors:** Uses run-length encoding on consecutive identical readings (`>= 36` intervals / `6 hours`) to flag frozen sensors (**`S03`** `temp_c` stuck at `6.5 °C` for 481 intervals / 80.2 hours from 18 to 21 March).
   - **Humidity saturation (`> 100%`):** Flags contiguous high-humidity blocks (`>= 99%`) containing unphysical readings `> 100%` during sunny daytime intervals (**`S05`** `rh_pct` pegged at `99–105%` from 7 to 11 March despite `832 W/m²` solar irradiance).
   - **Artificial rain gauge cleaning dumps:** Flags extreme 10-minute rain rates (`> 5.0 mm` per 10 min) occurring under low relative humidity (`< 60%`) and sunshine (**`S04`** logging `33.4 mm` in 30 minutes on `2025-04-02 16:10–16:30` when volunteers cleared leaves and a bird nest from the funnel).
   - **Alpine snow / delayed snowmelt caveat:** At high-elevation stations (`> 2,400 m`, **`S01`** at `2,913 m`), flags substantial precipitation logged at sub-freezing air temperatures (`< -1.0 °C`) as `keep` with a snow/melt timing caveat.

4. **Cross-Station Spatial Consistency & Step-Change Detection (`check_cross_station_anomalies`)**
   - **Barometric pressure step-offset detector:** Subtracts each station's Week 1 baseline median pressure before computing the peer median residual, isolating abrupt calibration jumps (`> 3.5 hPa` in 10 min) such as **`S02`**'s `+6.7 hPa` step at `2025-03-21 17:20 UTC` after an uncalibrated spare board was fitted.
   - **Anemometer pulse-factor step detector:** Tracks each station's wind speed ratio against the peer median (when peer median `> 4.5 km/h`) using a 3-day rolling window and a 6-hour backtracking window to pinpoint hardware scale-factor changes (**`S07`** dropping to `0.25x` / `1/4.0` of network wind speed at `2025-03-26 15:00 UTC` after a different-brand spare anemometer was plugged in).
   - **Blocked rain gauge detector:** Compares daily station totals against the peer median during regional multi-day storms (`>= 5 mm/day` across peers while a station logs `0.0 mm`), catching **`S04`**'s 4-day funnel blockage (`2025-03-29 03:10` to `2025-04-02 16:00`, `31.0 mm` peer median).
   - **Daytime solar radiation shield warm-bias check:** Compares sunny low-wind (`ghi_wm2 > 600 W/m²`, `wind_kmh < 8 km/h`) day-minus-night temperature residuals before vs. after mid-March against lower-elevation peers, flagging **`S04`**'s progressive daytime warm bias (`+2.2 °C` post-15 March, reaching `+5.4 °C` in Week 6) after its post and fence were painted.

## What I Did Not Get To
- **Clear-sky solar irradiance (`ghi_wm2`) envelope model:** I checked nighttime zero offsets and clock phase shifts on `ghi_wm2` (which corroborated `S06`'s 6-hour MDT shift), but did not implement a full theoretical solar-zenith envelope to detect partial pyranometer shading or dust soiling across clear days.
- **Wind direction (`wind_dir_deg`) circular alignment drift:** I inspected circular differences across stations when `wind_kmh > 8 km/h` during exploratory analysis (finding topographic channeling in the mountain valleys rather than a rotated wind vane), so I did not add an automated vane-alignment flag to `check.py`.
- **Automated `maintenance_log.md` NLP parsing:** `check.py` detects all 16 flags purely from the numerical time series, `stations.csv`, and `gps/*.nmea` so that it generalizes reliably to unseen data packs even if volunteer notes are absent or phrased differently.
