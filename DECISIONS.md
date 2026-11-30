# DECISIONS.md

## 01. The visit
Send the technician to **S03 (Valley Library)** for the one-hour visit next week.

- **Why S03 is the top priority:** Almost every other problem in the network is either already over (`S05`'s 7–11 March humidity saturation, `S04`'s 2 April rain funnel blockage, `S08`'s SIM outage) or cleanly fixable in software without losing data (`S06`'s `-6 h` MDT clock offset, `S02`'s constant `+6.7 hPa` pressure board offset, and `S07`'s `0.25x` anemometer pulse scale factor). By contrast, **`S03` has an active, intermittent hardware fault on its digital temperature bus**: it threw `-40.0 °C` (disconnected data line / all-zeros fault value) on 5 March and 2 April, `+85.0 °C` (the standard power-on reset register value for digital temperature probes like the DS18B20/SHT series) on 12 March and 8 April, and locked its output buffer at `6.5 °C` for 80.2 hours (18–21 March). Because the most recent reset spike happened on **8 April** (Week 6), the connection is still failing and can freeze again at any moment, permanently destroying future temperature data.
- **What they check first (first 15 minutes):** Open the logger box and tug-test the 3-wire temperature probe terminal block (`VCC`, `DATA`, `GND`) and the pull-up resistor before touching the probe head. A loose `VCC` wire causes the sensor to brown out and return `+85.0 °C` on reboot, while a loose `DATA` line produces `-40.0 °C` and bus lockups.
- **What exactly they do in the remaining 45 minutes:** Clean and re-terminate the wiring block (or swap in a spare temperature probe if corrosion is inside the cable), cycle the logger's polling routine to confirm live 10-minute reads without `85 °C` resets, inspect the radiation shield plates after the March spider-web brushing, and verify the desiccant pack inside the enclosure.
- **Why not the second-best station (`S04` Foothills Community Garden, or `S07` Riverbend Farm)?** `S04` is a close runner-up because its daytime sunny temperatures drifted warmer after the garden committee painted the post on 15 March, and its rain funnel was clogged until 2 April. However, any local garden volunteer can walk over and visually check whether white paint splattered onto the radiation shield louvers without using our specialist technician's only hour. Similarly, `S07`'s replacement anemometer spins linearly at exactly `0.25x` (`1 / 4.0`) of true wind speed; multiplying `wind_kmh` by `4.0` in software (or updating the logger multiplier remotely) recovers the data without a site visit.

---

## 02. Your least certain call
My least certain call in `flags.csv` is keeping **`S04` (`temp_c`, `2025-03-15 15:00` to `2025-04-11 23:50`, `action: keep`)** for the daytime radiation-shield warm bias after the fence and mounting post were repainted on 15 March.

- **Evidence for `exclude` (hardware/installation fault):** The maintenance log notes on 15 March: *"Garden committee repainted the fence and the post the shield is on. Looks great, nice and white."* Before 15 March, on sunny calm afternoons (`ghi_wm2 > 600 W/m²` and `wind_kmh < 8 km/h`), `S04`'s temperature matched its peers (`S02`, `S05`, `S07`) within `-0.6 °C` during the day and `-0.5 °C` at night. After 15 March, nighttime temperatures still match peers within `-0.5 °C`, but sunny low-wind afternoon temperatures run **`+2.2 °C` warmer** overall and reach **`+3.8 °C to +5.4 °C` warmer** in Week 6 (6–11 April, peaking at `31.0 °C` on 11 April while `S02` and `S05` peaked at `27.6 °C` and `27.1 °C`). If volunteers clogged the radiation shield's louver vents with thick paint—or moved the shield flush against a newly painted south-facing fence that blocks airflow and reflects solar radiation—then daytime highs are contaminated by radiative heating.
- **Evidence for `keep` (real local microclimate):** First, white paint has *higher* albedo than weathered wood, which by itself would reflect rather than absorb heat unless airflow was obstructed. Second, the warm excess grows gradually from late March into early April as solar elevation increases and a sheltered community garden bed warms up faster than open schoolyards (`S02`) or breezy ridges (`S06`), and no individual 10-minute reading breaks physical bounds or fails a spike/flatline test.
- **Single piece of information that would settle it:** **A close-up photo of `S04`'s radiation shield and post taken by a garden volunteer** (specifically showing whether the shield louvers themselves were painted shut or remounted directly against the fence board).

---

## 03. Where the AI was wrong
1. **Unnormalized peer median for barometric pressure step detection (`Commit 5` vs `Commit 6`):**
   - *What the AI gave me:* When writing the cross-station pressure step detector, the initial AI-generated code computed the network reference directly from raw station pressures:
     ```python
     peer_med = pres_panel[peers].median(axis=1)
     diff = pres_panel[sid] - peer_med
     ```
   - *Why it was plausible but wrong, and how I noticed:* Because the 8 stations sit at different elevations (`1,437 m` at `S08` up to `2,913 m` at `S01`), their raw station pressures differ by over `140 hPa`. When `S02` (`1,623 m`, third-highest pressure in the network) jumped by `+6.5 hPa` on `2025-03-21 17:20`, it crossed above `S03` and shifted the order statistics of `pres_panel[peers].median(axis=1)` for every other station! Running `check.py` immediately produced **five false-positive pressure flags** (`S01`, `S04`, `S05`, and `S06` all appeared to jump by `-4.9` to `-7.0 hPa` at the exact same timestamp `2025-03-21 17:20`). Subtracting each station's Week 1 baseline median (`pres_norm = pres_panel - pres_panel.iloc[:1008].median()`) before computing the peer median eliminated all four false positives and isolated `S02`'s true `+6.7 hPa` step.

2. **24-hour rolling window misfiring on `S07`'s anemometer swap date (`Commit 6` vs `Commit 7`):**
   - *What the AI gave me:* To find when `S07`'s replacement anemometer dropped to `~0.25x` of network wind speed, the AI suggested scanning for the first timestamp where a 24-hour rolling median ratio dropped below `0.45`:
     ```python
     roll_24h = ratio.rolling(144, min_periods=24).median()
     ```
   - *How I noticed:* The checker flagged `2025-03-17 16:20` with a scale factor of `0.36x`—nine days earlier than the volunteer note (`2025-03-26`). Inspecting the raw data on 17 March showed a regional front where `S07` had a calm local afternoon while southern stations were windy (`min_periods=24` allowed just 4 hours of calm wind to trip the threshold), after which `S07`'s ratio returned to `1.01x` for the next eight days. Expanding the sustained detector to a 3-day rolling window (`432` intervals) and backtracking with a 6-hour median pinpointed the exact hardware swap at **`2025-03-26 15:00–15:40 UTC`** with the true `0.25x` (`1 / 4.0`) factor.

---

## 04. Next year (500 stations unattended)
- **What I would change:**
  1. **Spatial peer groups instead of a single network median:** Across 500 stations spanning plains, valleys, and high peaks, a global median breaks down. Each station should be compared against its 5–8 nearest neighbors weighted by horizontal distance and elevation difference (using lapse-rate-adjusted temperature and hypsometric reduction to a common reference elevation for pressure).
  2. **Automated severity tiers & auto-remediation pipeline:** Split flags into **Tier 1 (Auto-Correct in ingest pipeline)**—known GPS-verified clock timezone shifts (`+6 h` when `|$GPRMC - logger_clock| == 3600 * k`), single-interval `-40 / +85 °C` fault codes, and trailing duplicate packet replays—and **Tier 2 (Weekly Digest Ranked by Data-Loss Impact)** so the coordinator only sees a top-10 dispatch queue rather than thousands of raw CSV rows.
- **What I would drop:**
  - I would drop **single-interval isolated spikes** from the human-facing alert feed once auto-interpolated (logging them only to a sensor-health counter that triggers a ticket if a probe exceeds 5 spikes/week, like `S03`).
  - I would also drop **unheated tipping-bucket snow-delay flags (`keep`)** for stations above the freezing line, replacing them with an automatic metadata tag (`precip_phase = frozen_unheated_caveat`) whenever `temp_c < 0 °C`.
- **What I would refuse to automate:**
  - **Retroactive scale/offset corrections (`action: correct`) on physical sensors (`pressure_hpa`, `wind_kmh`, `temp_c`) without a linked maintenance ticket or human sign-off.** If a barometer drifts by `6 hPa` or an anemometer slows down by `75%` without a logged part swap, an unattended script cannot tell whether someone fitted an uncalibrated spare (`S02`, `S07` -> multiply/subtract) or whether a bearing is seizing / a pressure port is iced over (which is non-linear and must be **excluded**, not scaled). Silently multiplying a dying anemometer by `4.0x` in production would fabricate severe windstorms.

---

## 05. By hand: Solar noon at station S04 on 20 March 2025
- **Station `S04` longitude (from `stations.csv`):** `105.146° W` (`-105.146°`).
- **Step 1 — Longitude time offset from the Prime Meridian (`0°` UTC):**
  The Earth rotates `360°` in `24 hours`, which is `15°` per hour (or `4 minutes` of time per `1°` of longitude).
  $$\text{Offset} = 105.146^\circ \times 4\text{ min/deg} \approx 420.6\text{ minutes} = 7\text{ hours } 00.6\text{ minutes}$$
  Mean solar noon at `105.146° W` occurs at roughly **`12:00 + 07:00.6 = 19:00.6 UTC`**.
- **Step 2 — Equation of Time correction on 20 March (Vernal Equinox):**
  Around 20 March, the sun is slow (behind mean clock noon) by roughly **`7 to 8 minutes`** (the Equation of Time is about `-7.5 min` in mid-to-late March). Adding `+7.5 minutes` to mean solar noon gives:
  $$\text{Solar Noon (UTC)} \approx 19\text{:00.6} + 0\text{:07.5} \approx \mathbf{19\text{:08 UTC}}$$
- **What this is useful for here:**
  Comparing the theoretical solar noon (**`~19:08 UTC`**) against the timestamp of daily peak `ghi_wm2` and sunrise/sunset symmetry is a **GPS-independent sanity check on every station's logger clock and pyranometer alignment**. For example, after `S06`'s battery was swapped on 24 March, its daily `ghi_wm2` peak suddenly shifted from `~19:10` to `~13:10` on the logger clock—proving immediately (even without looking at the NMEA files) that `S06`'s clock was shifted by `-6 hours` into local Mountain Daylight Time (`MDT = UTC-6`).
