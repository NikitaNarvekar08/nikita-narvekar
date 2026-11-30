DECISIONS.md
01. Which station should the technician visit?
I think the technician should visit S03 – Valley Library first.

I chose this station because its temperature sensor has given unusual readings several times:
- It showed -40.0 °C on 5 March and 2 April.
- It showed +85.0 °C on 12 March and 8 April.
- It stayed at 6.5 °C for 80.2 hours between 18 and 21 March.
These readings make me think that there may be a loose wire or a problem with the temperature sensor. Since the latest unusual reading was on 8 April, I feel it is better to check S03 first.

During the visit, the technician should check the VCC, DATA and GND wires, reconnect them properly and replace the probe if it is damaged. They should also make sure the logger is recording normal readings every 10 minutes.

I did not select S04 because a garden volunteer can first check its radiation shield. S07's wind readings can be adjusted in the software by multiplying wind_kmh by 4.0. So, I think S03 needs the technician's visit more.
02. The decision I am not fully sure about
My least certain decision is to keep the S04 temperature readings after 15 March (action: keep).

After the fence and the post near the sensor were painted, S04 started showing higher temperatures during sunny afternoons.
- Before the painting, its readings were close to the nearby stations.
- After the painting, it was about 2.2 °C warmer on average during sunny afternoons.
- In Week 6, the difference increased to around 3.8 °C to 5.4 °C.
One reason could be that paint affected the radiation shield or blocked some airflow. But it is also possible that the garden area is naturally warmer than the other locations. The readings do not show clear spikes or flatlines.

For now, I decided to keep the readings because I cannot say for sure that they are wrong.

To understand this better, I would ask a garden volunteer to take a close-up photo of the radiation shield and the post. This would help me check whether the openings are blocked by paint or whether the shield is too close to the fence.
03. Where the AI suggestion did not work
I used AI suggestions while doing the analysis, but I checked the results with the data too. I found two cases where the first suggestions gave incorrect results.

1. Pressure comparison (Commit 5–6)

The first code compared the original pressure readings of stations at different heights. This was not a good comparison because pressure naturally changes with elevation.

When S02 had a pressure increase on 21 March, the calculation also showed false alerts for other stations.

I changed the calculation by subtracting each station's Week 1 median before comparing the readings. After this, the false alerts were removed and S02's actual pressure increase of about +6.7 hPa could be identified.

2. S07 wind-speed change (Commit 6–7)

The first 24-hour check showed a problem at S07 on 17 March. But the maintenance note said that the anemometer was replaced on 26 March.

I checked the readings and found that S07 had calm wind on 17 March. This made the short rolling check give a wrong result.

I then used a longer three-day check along with a six-hour median. This helped me find the actual change around 26 March 2025, 15:00–15:40 UTC. After the replacement, the readings were about 0.25x of the expected wind speed.
04. What I would change for 500 stations
If the network grows to 500 stations, I think the checking process should be improved.
- Compare nearby stations: I would compare each station with around 5–8 nearby stations instead of comparing every station with one network median. Their distance and height should also be considered.
- Keep alerts simple: Clear and known problems can be corrected automatically. Other problems should be added to a weekly report, with the most serious ones shown first.
- Avoid repeated alerts: Single unusual readings should be counted, but they should not create too many alerts. If a sensor has more than five spikes in a week, it should be checked.
- Keep a person involved: I would not allow automatic changes to pressure, wind-speed or temperature data without a maintenance record or human approval. A damaged sensor could give wrong readings, and simply changing the numbers may hide the real problem.
05. Solar noon calculation for S04 on 20 March 2025
Longitude of S04: 105.146° W

The Earth rotates 15° in one hour. So, every 1° of longitude is equal to 4 minutes.

Step 1 – Calculate the time difference
105.146 * 4 = 420.6  minutes

This is about 7 hours and 0.6 minutes.
12:00 + 7:00.6 = 19:00.6 UTC

Step 2 – Add the Equation of Time correction
The approximate correction around 20 March is 7.5 minutes.

19:00.6 + 0:07.5=19:08 UTC
So, the estimated solar noon at S04 is around 19:08 UTC.

This time can be compared with the daily highest ghi_wm2 reading to check the station's logger clock. For example, at S06, the solar-radiation peak changed from around 19:10 to 13:10 after the battery was changed. This supported the finding that its clock had shifted by six hours.
