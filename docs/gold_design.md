# Gold layer design

## Purpose

Gold turns the checked Silver tables into what the coach and the fault detection use: daily values, training load and markers that are recognised in the sports-science literature. Silver keeps the source grain and never aggregates; Gold is where readings become days and sessions become load.

This document records the decisions made on 26 December 2026, after a first exploration of the daily series. Gold is not built yet. Table names are working names.

## What the exploration showed

The exploration aggregated the Silver tables to one row per day and looked at coverage, gaps, typical ranges, seasons and sudden changes. Personal values are not published here; the findings that shaped the design are:

| Finding | Consequence for Gold |
|---|---|
| Training data starts about seven months before the wellness, sleep, HRV and stress data. | Training and recovery series have different start dates; nothing is assumed before a series starts. |
| Recovery series cover 95–99% of days; the longest HRV gap is 18 days. | Gaps stay gaps. Gold does not fill them. |
| On 22 days the watch recorded less than about half the usual number of stress readings. These partial days have clearly higher average stress, and 7 of the 10 highest-stress days are partial days. | A daily value is only meaningful together with how much data stands behind it: every daily measure gets a confidence column. |
| Resting heart rate changes so little that the spread over 28 days can be zero, which makes a robust Z-score divide by zero. | Baselines need a minimum spread. |
| Most days have no training, so daily training values are mostly zero. | Training is compared over rolling windows, not day against day. |
| The first days of wellness data show values far outside the athlete's normal range, probably a new device settling in. | Kept, not removed by date: a rule fitted to one athlete's history would not generalise, and these days are a real fault for testing the detection. |

## Decision: two blocks, two levels

A coach looks at two things: **how the athlete trains** and **how the athlete recovers**. Every Gold table belongs to one of these blocks. Trust in the data is not a third block but a property of every value in both.

| Level | Training block | Recovery block | Used by |
|---|---|---|---|
| 1. Measures | one row per activity (duration, heart rate, power, load); daily training totals | one row per day: resting heart rate, HRV, sleep, stress, steps | fault detection |
| 2. Markers | daily load, fitness, fatigue, form; FTP and VO2max estimates | each recovery measure compared with the athlete's own baseline | the coach |

A small reference table holds slowly changing athlete values: FTP when the user enters it, maximum heart rate, and body weight if available.

**Reason:** fault detection runs on level 1, because a marker is a smoothed mix of measures that hides a fault and carries it forward. One faulty load value stays in a 42-day fitness average for weeks. Checking the measures before building the markers is the thesis argument in the structure of the layer.

**Principle:** the pipeline computes everything that can be computed mechanically: loads, baselines, markers and confidence. The AI coach does no heavy calculation; it reads finished values and reasons over them, and the training plan is the only part that needs the AI. This keeps the coach's answers traceable to tested code and keeps the cost of each AI call low.

### Tables

| # | Table | Block | Level | One row per | Main columns |
|---|---|---|---|---|---|
| 1 | `activities` | Training | Measures | activity | date, type, duration, distance, heart rate, power, Normalized Power, TRIMP, power load, Garmin load for comparison, confidence, issue count |
| 2 | `daily_training` | Training | Measures | day | sessions, minutes, distance, TRIMP and power load totals, confidence, issue count |
| 3 | `daily_recovery` | Recovery | Measures | day | resting heart rate, HRV, sleep, sleep score, stress, steps; a confidence and an issue count for each |
| 4 | `training_markers` | Training | Markers | day | fitness, fatigue, form, ramp rate, FTP and its source, VO2max estimate |
| 5 | `recovery_markers` | Recovery | Markers | day | each recovery measure against the athlete's own baseline |
| 6 | `athlete_reference` | Both | Helper | value and the date it applies from | FTP entered by the user, maximum heart rate, body weight |

`activities` feeds `daily_training`, which feeds `training_markers`; `daily_recovery` feeds `recovery_markers`; `athlete_reference` supplies FTP, maximum heart rate and weight. Fault detection runs on tables 2 and 3 and adds its flags there. The coach reads tables 4 and 5, and the measure tables when it needs detail or trust.

Training and recovery stay in separate daily tables because they are separate blocks and start on different dates. Measures and markers stay separate because:

- the baselines are still being decided, so markers will be rebuilt with different windows while the measured facts stay unchanged
- the thesis experiment needs two versions of the markers from the same measures: one whose baselines skip low-confidence and flagged days, and one built from everything

## Decision: confidence columns

Every daily measure carries a confidence value:

```text
confidence = valid readings that day / expected readings, capped at 100%
expected   = median number of valid readings per day over the previous 28 days
```

The expected number comes from the athlete's own recent days, not from a fixed number, so it adapts to any athlete, device or setting without hard-coded values.

| Measure | Valid readings counted from |
|---|---|
| Stress | `stress` rows with a value |
| Respiration | `respiration` rows with a value |
| Resting heart rate | `monitoring` heart-rate readings that day |
| HRV | `hrv_values` readings that night |
| Sleep | measured seconds of the sleep window |
| Activity | `activity_records` with heart rate or power, against the activity duration |

Next to the confidence value, each day also gets the number of problems logged in `quality_issues`, and later the flag from the fault detection. Together they tell the coach how much data there was, what was wrong with it, and whether the value looks abnormal.

**Reasons:**

- Without confidence, a partial day looks like an extreme day and the coach gives confident wrong advice.
- The thesis compares the coach with and without quality information; the confidence columns are what is switched on and off.
- Markers built over a window can report how much of the window was trustworthy.

**Open:** the confidence level below which the coach should not trust a value. It will be set from the fault-detection experiments, not chosen in advance.

## Decision: training load

| Load | Used for | Source |
|---|---|---|
| **TRIMP** (Banister), from duration, average, resting and maximum heart rate | every activity with heart rate | Banister's training-impulse model, as reviewed in Halson (2014) and Foster et al. (2017) |
| **Power load**: Normalized Power, Intensity Factor and the Training Stress Score formula | cycling activities with a power meter | Allen and Coggan; strongest relationship with fitness changes together with individualised TRIMP in Sanders et al. (2017) |

Power load is a bonus: empty when no power meter was used, and the coach uses it when it exists. Power from running devices is on a different scale and is not used for power load. The name "TSS" is a TrainingPeaks trademark, so the column gets a neutral name.

Garmin's own training load is kept for comparison only, because its formula is not public and Garmin-derived scores are supporting data.

**Caveats stated in the thesis:**

- Heart-rate load measures the body's response, not the work done; its test–retest reliability is moderate (Wallace et al., 2014).
- The fitness–fatigue model has known problems in predicting performance. Gold uses fitness, fatigue and form descriptively ("load has been high for two weeks"), not to predict results.
- Fitness and fatigue as 42-day and 7-day exponentially weighted averages are the software form of Banister's model. An academic source for this exact form is still to be found.

## Decision: FTP

FTP is needed for power load. It is taken in this order, and every value records its source:

1. **Entered by the user.**
2. **Critical power** from the best 3-, 7- and 12-minute powers in recent training and racing files, when the window has hard enough efforts. Field values derived this way agreed with laboratory critical power (Karsten et al., 2015).
3. **95% of the best 20-minute power**, the Allen and Coggan convention.

## Decision: VO2max

VO2max is estimated from the best 5-minute power relative to body weight, with the equation of Sitko et al. (2022). An independent cross-validation found that it underestimates VO2max (Borszcz et al., 2024), so the estimate is used for the trend, not as an exact value. Because it uses every ride with power, rides recorded by other apps count too.

No validated equation was found for 3- or 4-minute power. The 3-minute all-out test estimates critical power rather than VO2max (Burnley et al., 2006; Vanhatalo et al., 2007), and its agreement is disputed (Maunder et al., 2022). The 3-minute best still feeds FTP through critical power.

The estimate needs body weight, which is not yet checked in the export; otherwise it is a user input. Without a hard 5-minute effort in the window the value stays empty.

## Not decided

- Which TRIMP inputs to use for resting and maximum heart rate (measured, entered, or both).
- Which of several HRV summaries on the same night Gold uses.
- The baselines for recovery markers (window length and minimum spread), decided with the fault detection.

## References

- Allen, H., Coggan, A. R. and McGregor, S. *Training and Racing with a Power Meter*. VeloPress.
- Borszcz, F. K. et al. (2024). Is the 5-minute time-trial cycling test a valid predictor of maximal oxygen uptake? *IJSPP*, 19(6), 565–575.
- Burnley, M., Doust, J. H. and Vanhatalo, A. (2006). A 3-min all-out test to determine peak oxygen uptake and the maximal steady state. *MSSE*, 38(11), 1995–2003.
- Calvert, T. W., Banister, E. W., Savage, M. V. and Bach, T. (1976). A systems model of the effects of training on physical performance. *IEEE Trans. SMC*, 6(2), 94–102.
- Foster, C., Rodriguez-Marroyo, J. A. and de Koning, J. J. (2017). Monitoring training loads: the past, the present, and the future. *IJSPP*, 12(S2), 2–8.
- Halson, S. L. (2014). Monitoring training load to understand fatigue in athletes. *Sports Medicine*, 44(S2), 139–147.
- Karsten, B. et al. (2015). Validity and reliability of critical power field testing. *Eur. J. Appl. Physiol.*, 115(1), 197–204.
- Maunder, E. et al. (2022). A three-minute all-out test performed in a remote setting does not provide a valid estimate of the maximum metabolic steady state. *Eur. J. Appl. Physiol.*, 122(11), 2385–2392.
- Sanders, D. et al. (2017). Methods of monitoring training load and their relationships to changes in fitness and performance in competitive road cyclists. *IJSPP*, 12(5), 668–675.
- Sitko, S. et al. (2022). Five-minute power-based test to predict maximal oxygen consumption in road cycling. *IJSPP*, 17(1), 9–15.
- Vanhatalo, A., Doust, J. H. and Burnley, M. (2007). Determination of critical power using a 3-min all-out cycling test. *MSSE*, 39(3), 548–555.
- Wallace, L. K., Slattery, K. M., Impellizzeri, F. M. and Coutts, A. J. (2014). Establishing the criterion validity and reliability of common methods for quantifying training load. *J. Strength Cond. Res.*, 28(8), 2330–2337.
