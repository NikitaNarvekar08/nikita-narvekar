# AI Assistant Chat Export — Ridgeline Weather Network Assignment

---

## Prompt 1: Exploratory Audit of GPS NMEA Files and Station Metadata
**User:**
> Write a Python script to parse `stations.csv` and all `gps/Sxx.nmea` files (`$GPRMC` and `$GPGGA` sentences) in the data pack. For each station S01..S08, compare the median GPS latitude, longitude, and altitude against `stations.csv`, and compare the logger timestamp prefix on each NMEA line against the UTC timestamp encoded inside `$GPRMC`.

**Assistant:**
Here is a script that parses NMEA `DDMM.MMMM` coordinates and `$GPRMC` UTC date/time fields (`HHMMSS.ss` and `DDMMYY`) and compares them against the logger timestamps and install sheet:

```python
def parse_nmea_coord(val, hemi):
    if not val or '.' not in val:
        return None
    dot = val.find('.')
    deg_len = dot - 2
    deg = float(val[:deg_len])
    mins = float(val[deg_len:])
    res = deg + mins / 60.0
    if hemi in ('S', 'W'):
        res = -res
    return res
```

**Output Summary & Findings:**
- `S01`–`S04`, `S06`–`S08`: Median GPS coordinates match `stations.csv` within `4.4 m – 6.8 m`, and `$GPGGA` altitude matches `elevation_m` within `0.5 m`.
- **`S05` coordinate mismatch**: `stations.csv` lists `lat = 39.5700, lon = -104.8957`, but `gps/S05.nmea` consistently fixes at `lat = 39.75395, lon = -104.89569` — a **20,418.6 m (20.4 km)** discrepancy due North.
- **`S06` clock offset**: Up to `2025-03-24 16:00:01`, `S06` logger timestamps match GPS UTC within `0–2 seconds`. Starting at logger timestamp `2025-03-24 11:00:01` (which corresponds to GPS UTC `2025-03-24 17:00:00`), the logger timestamp is `-21,599 seconds` (`-6.0 hours`, Mountain Daylight Time) behind UTC through the end of the file.

---

## Prompt 2: Timestamp Continuity, Gaps, and Duplicate Rows in `data/Sxx.csv`
**User:**
> Now check `data/S01.csv` through `data/S08.csv` for missing 10-minute intervals, non-monotonic jumps, NaNs, and duplicate timestamps.

**Assistant:**
Running a timestamp diff check (`df['dt'].diff() != pd.Timedelta(minutes=10)`) across all 8 files shows:
- `S01`, `S02`, `S03`, `S04`, `S05`, `S07`: Complete 6,048 rows (`2025-03-01 00:00` to `2025-04-11 23:50`), zero missing values, strictly monotonic 10-minute steps.
- **`S06` (6,048 rows)**: At row index `3409`, `timestamp_utc` jumps backward from `2025-03-24 16:00` to `2025-03-24 10:10` (`-5 hours 50 minutes`, i.e., a `-6 hour` clock shift on the next 10-minute tick). This creates 72 apparent duplicate timestamps (`10:10` to `16:00` on 24 March) and ends at `2025-04-11 17:50` logger time (`2025-04-11 23:50` true UTC).
- **`S08` (5,978 rows)**:
  1. At row `2244`, `timestamp_utc` jumps from `2025-03-16 13:50` to `2025-03-18 01:40` — **214 missing 10-minute intervals (35.7 hours)** corresponding to the mobile SIM data outage noted in `maintenance_log.md`.
  2. At row `5834` (immediately after `2025-04-11 23:50`), `timestamp_utc` jumps backward to `2025-04-05 00:00` and repeats all **144 rows** of `2025-04-05 00:00` through `2025-04-05 23:50` verbatim (`dup_part.equals(orig_part) == True`).

---

## Prompt 3: Single-Station Spike, Flatline, and Range Checks
**User:**
> Write checks for single-station sensor anomalies: spikes, flatlines (stuck identical values), out-of-range values like `rh_pct > 100`, and huge rain spikes.

**Assistant:**
Scanning all 7 weather channels per station reveals:
1. **`S03` (`temp_c`)**:
   - **4 single-interval digital fault spikes**:
     - `2025-03-05 14:20`: `-40.0 °C` (neighbors `-3.5 °C`, `-3.1 °C`)
     - `2025-03-12 03:40`: `+85.0 °C` (neighbors `7.3 °C`, `6.0 °C`)
     - `2025-04-02 22:10`: `-40.0 °C` (neighbors `8.6 °C`, `8.6 °C`)
     - `2025-04-08 09:50`: `+85.0 °C` (neighbors `0.7 °C`, `0.7 °C`)
   - **481-interval flatline**: Stuck at exact value `6.5 °C` from `2025-03-18 06:00` to `2025-03-21 14:00` (`80.2 hours`).
2. **`S05` (`rh_pct`)**:
   - Pegged at `99.0%` to `105.0%` for **505 consecutive intervals (`2025-03-07 12:00` to `2025-03-11 00:00`, 84.2 hours)**, including 451 intervals strictly above `100%` during sunny days (`ghi_wm2` up to `832 W/m²`), before snapping from `104.0%` at `2025-03-11 00:00` down to `7.0%` at `2025-03-11 00:10`.
3. **`S04` (`rain_mm`)**:
   - Three consecutive 10-minute intervals on `2025-04-02` (`16:10`, `16:20`, `16:30`) record `11.0 mm`, `11.2 mm`, and `11.2 mm` (**`33.4 mm` in 30 minutes**) under clear sky (`ghi_wm2 ~ 651 W/m²`, `rh_pct ~ 30%`) while every other station recorded `0.0 mm`. This matches the volunteer note on 2 April ("Rain gauge funnel was full of leaves and a bit of a bird nest. Cleaned it out around 10" — note `10:10 MDT = 16:10 UTC`).

---

## Prompt 4: Cross-Station Step Changes (Dead End & Fix on Pressure Normalization)
**User:**
> Add cross-station checks comparing each station against the median of the other stations for `pressure_hpa`, `wind_kmh`, `rain_mm`, and `temp_c`.

**Assistant (Initial Draft — Dead End):**
```python
for sid in sids:
    peers = [s for s in sids if s != sid]
    peer_med = pres_panel[peers].median(axis=1)
    diff = pres_panel[sid] - peer_med
    step1 = diff.diff()
```

**User:**
> Hold on — running that flagged `S01`, `S02`, `S04`, `S05`, and `S06` all at `2025-03-21 17:20`! Why did `peer_med` jump for the other stations when only `S02` had its pressure board swapped?

**Assistant (Diagnosis & Fix):**
Because station pressures are not reduced to sea level, each station sits at a very different baseline pressure depending on elevation (`S01` is around `709 hPa` at `2,913 m`, while `S08` is around `852 hPa` at `1,437 m`). Across the 7 peers of any station, the raw median is simply the middle-ranked station by elevation (`S02` at `835 hPa` or `S05` at `831 hPa`). When `S02` jumped by `+6.5 hPa` on `2025-03-21 17:20` (from `836.0` to `842.5 hPa`), `S02` overtook `S03`, shifting the raw across-station median!

To fix this properly, we must **subtract each station's initial baseline median** (`pres_base = pres_panel.iloc[:1008].median()`) before taking the peer median of pressure *anomalies*:
```python
pres_base = pres_panel.iloc[:1008].median()
pres_norm = pres_panel - pres_base
for sid in sids:
    peers = [s for s in sids if s != sid]
    peer_med = pres_norm[peers].median(axis=1)
    diff = pres_norm[sid] - peer_med
```
With baseline normalization, all four false positives vanish and only **`S02`** triggers at `2025-03-21 17:20` with a step offset of **`+6.7 hPa`** (`+6.5 hPa` vs `S03`).

---

## Prompt 5: Pinpointing `S07` Anemometer Scale Change & `S04` Daytime Warm Bias
**User:**
> When I used a 24-hour rolling median on `S07` wind speed ratio (`roll_24h = ratio.rolling(144, min_periods=24).median()`), it triggered on `2025-03-17 16:20` (`~0.36x`) instead of `2025-03-26` when the anemometer was swapped. Also check whether `S04` has a temperature bias after the fence/post painting on `2025-03-15`.

**Assistant:**
1. **Fixing the `S07` wind change-point detector:**
   On 17 March, a brief calm afternoon at `S07` (`min_periods=24`) caused the 24-hour rolling median to dip below `0.45`, even though `S07` returned to `~1.0x` from 18 March to 26 March. Using a 3-day rolling window (`432` intervals, `min_periods=72`) to detect a sustained regime change and then backtracking with a 6-hour rolling median (`18` intervals) pinpoints **`2025-03-26 15:00–15:40 UTC`**, where the median wind speed ratio drops from `1.00x` to **`0.25x`** (`4.0x` multiplier needed).
2. **`S04` post-painting daytime temperature analysis:**
   Comparing `S04` against low-elevation peers (`S02`, `S05`, `S07`) split by solar irradiance (`ghi_wm2 > 600 W/m²` and `wind_kmh < 8 km/h` vs nighttime `ghi_wm2 == 0`):
   - **Weeks 1–2 (1–14 March, before painting):** Daytime calm difference vs peers is `-0.65 °C`; nighttime difference is `-0.52 °C` (day-minus-night excess near `0.0 °C`).
   - **Weeks 3–5 (15 March – 4 April, after painting):** Nighttime difference remains unchanged (`-0.5 °C`), but sunny calm daytime temperatures run `+1.2 °C to +2.2 °C` warmer than peers.
   - **Week 6 (5–11 April, peak spring insolation `> 950 W/m²`):** Nighttime difference is still normal (`-1.1 °C`), while sunny afternoon temperatures run **`+3.8 °C to +5.4 °C` warmer** than peers (`S04` hits `31.0 °C` on 11 April while `S02` maxes at `27.6 °C`). Because it could be either white paint clogging the radiation shield louvers / reflected heat from the freshly painted fence or a genuine sheltered garden microclimate warming up in April, this is an ideal borderline anomaly to flag as `action: keep` with a clear warning note.
