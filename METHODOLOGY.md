# PaPrep Recommendation Methodology

> **Important Notice:** This recommendation engine is **not clinically validated** and is **not a diagnostic tool**. Scores rank educational Philippine pediatric care articles for informational support only and never replace assessment by a licensed pediatrician, nurse, or emergency clinician.

---

## 1. Architecture: Safety-Gated Multi-Factor Weighted Scoring

Implemented in `services/recommendation_engine.py` (`extract_child_features`, `evaluate_safety_rules`, `score_conditions`, `score_article`, `recommend_for_child`), the engine uses a two-layer hybrid design—no trained ML model is used:

1. **Layer 1 — Deterministic Clinical Safety Gate (`evaluate_safety_rules`)**: Hard red-flag thresholds run first. Any triggered rule within `SAFETY_GATE_WINDOW_HOURS = 72` sets `safety_alert` and pins emergency-acuity articles (`+100.0` safety override, `is_safety_pinned = True`) above all scored content.
2. **Layer 2 — Multi-Factor Weighted Scoring (`score_conditions` + `score_article`)**: Scores every condition (`fever`, `cough`, `colds`, `diarrhea`, `nutrition`, `safety`, `parenting`) and every candidate article across age, active symptoms, severity/assessment, duration, and 14-day past logs, producing a plain per-item reason from the child's logged data.

---

## 2. Exact Formulas & Weights (from `services/recommendation_engine.py`)

### Condition Score
$$\text{ConditionScore} = \min\Big(100.0,\; (\text{SymptomBase} + \text{SeverityPts} + \text{DurationPts} + \text{PastLogsPts} + \text{InteractionPts}) \times \text{AgeMult} \times (0.45 + 0.55 \cdot \text{Recency})\Big)$$

- **Recency Decay**: $\text{Recency} = \exp(-\text{hours\_ago} / 72.0)$
- **Age Vulnerability Multiplier (`_age_vulnerability_multiplier`)**: `< 3 mo: 1.35`, `< 12 mo: 1.20`, `< 24 mo: 1.10`, `≥ 24 mo: 1.00`
- **Duration Escalation (`_compute_duration_factor`)**:
  $$\text{DurationPts} = \min\big(18.0,\; 4.5 \ln(1 + d) + \text{TierBonus}\big), \quad \text{TierBonus} = \begin{cases} 10.0 & d \ge 7 \\ 5.0 & d \ge 3 \\ 2.0 & d \ge 2 \\ 0.0 & d = 1 \end{cases}$$
- **Condition Feature Weights**:
  - **Fever**: `base = max(0, (temp_c - 37.2) * 14.0)` (or `8.0` if `<37.5°C` with a recent/red-flag log); when no temperature was entered, temperature base is `0.0` and the emergency assessment still scores from the existing `emergency=45` assessment weight. Assessment `general=0, monitor=14, high=28, emergency=45`; `past_logs = min(14, (count_14d - 1)*4.5 + (count_24h - 1)*3.5)`; interactions `+7` (if cough/colds in 72h), `+5` (missed hydration checklist).
  - **Cough**: `base = 22 + (12 if wheezing) + (8 if fever_present)`; `severity = mild:8, moderate:18, severe:30 (+15 if difficulty_breathing)`; `past_logs = min(14, (count_14d - 1)*5.0)`; interaction `+6` (fever_present + fever log in 72h).
  - **Colds**: `base = 20 + (7 if fever_present)`; `severity = mild:8, moderate:18, severe:30 (+15 if difficulty_breathing)`; `past_logs = min(12, (count_14d - 1)*4.5)`; interaction `+5` (cough in 72h).
  - **Diarrhea**: `freq = min(18, episodes_per_day * 2.5) + (6 if watery else 2)`; `severity = dehyd(none:4, mild:14, moderate:26, severe:42) + (20 if blood_present)`; `past_logs = min(14, (count_14d - 1)*5.0)`; interaction `+6` (missed hydration checklist).
  - **Nutrition / Safety / Parenting**: Base (`22 / 18 / 16`) + age window (`+8` if `<24m` nutrition / `<36m` safety / `12–60m` parenting) + checklist gaps (`+18` nutrition, `+10` hydration, `+14` sleep) + illness recovery (`+10` nutrition, `+9` fever-dengue safety) + module interest (`+8` session, `+6 * recency` history, `+6` quiz score `<70%`).

### Article Score
$$\text{ArticleScore} = \max\big(0.0,\; 0.58 \cdot \text{ConditionScore} + \text{AgeFit} + \text{SymptomTags} + \text{SeverityAlign} + \text{DurationAlign} + \text{HistoryTags} + \text{SafetyOverride}\big)$$

- **Age Fit**: `-45.0` if `age_months < min_age_months` (e.g., honey `< 12 mo`, lagundi `< 24 mo`); Gaussian `14.0 * exp(-(|age - pref|^2) / (2 * 24^2))` when preferred age is defined (else `10.0`).
- **Component Caps**: Symptom tags (`+8` to `+20` per match), Severity alignment (`+6 / +11 / +15`), Duration alignment (`+6` acute `1–2d` / `+12` persistent `≥3d`), History/checklist tags (`+10` to `+14`), Safety override (`+100.0` if `safety_alert` active and emergency acuity).

---

## 3. Worked Example (Verified from Code)

**Inputs (`now = 2026-12-27 12:00`):** Child **Mateo** (`age_months = 14`, `"age 1"`, `AgeMult = 1.10`), active cough episode (`moderate`, `duration_days = 2`, `fever_present = True`, logged `3h` ago → `Recency = 0.9592`) and fever reading (`38.6°C`, no red flags, logged `2h` ago → `Recency = 0.9726`).
1. **Safety Gate**: No red flags triggered (`safety_alert = None`).
2. **Cough Condition Score**: `SymptomBase = 22 + 8 = 30.0`, `SeverityPts = 18.0`, `DurationPts = min(18, 4.5*ln(3) + 2) = 6.94`, `PastLogsPts = 0.0`, `InteractionPts = 6.0` (fever synergy) → `(30 + 18 + 6.94 + 0 + 6) * 1.10 * (0.45 + 0.55*0.9592) = 65.5` (`reason = "cough for 2 days (moderate), age 1"`).
3. **Fever Condition Score**: `SymptomBase = (38.6 - 37.2)*14 = 19.6`, `SeverityPts = 14.0` (`monitor`), `DurationPts = 4.5*ln(2) = 3.12`, `InteractionPts = 7.0` → `(19.6 + 14 + 3.12 + 7) * 1.10 * (0.45 + 0.55*0.9726) = 47.4` (`reason = "fever 38.6°C, age 1"`).
4. **Top Article (`score_article`)**: *"Protecting Kids' Lungs from Smoke, Katol, and Traffic Pollution in Metro Areas"* (`cough`) = `0.58*65.5 (38.0) + AgeFit (10.0) + SymptomTags (12.0) + HistoryTags (10.0, recurrent) = 70.0` (`reason = "cough for 2 days (moderate), age 1"`).

---

## 4. Fixed Emergency Rules, Sources & Clinician Review Flags

**Active Window:** Fixed red-flag rules remain active for **72 hours** (`SAFETY_GATE_WINDOW_HOURS = 72`) in both tracker guidance and dashboard recommendations. Emergency temperature thresholds and warning signs are checked across all records in that window, so a later normal or blank entry cannot hide an active warning. Each warning expires 72 hours after it was recorded. No scoring weights or existing medical thresholds were changed; the unified report is adapted to the existing scoring inputs.

| Rule in Code | Published Source & Exact Section Checked | Status / Clinician Flag |
|---|---|---|
| Infant `< 3 mo` with temp `≥ 38.0°C` | [NICE NG143](https://www.nice.org.uk/guidance/ng143/chapter/Recommendations#table-1-traffic-light-system-for-identifying-risk-of-serious-illness) (Table 1 Red; Rec 1.2.12); [NHS Fever](https://www.nhs.uk/symptoms/fever-in-children/) (*Call 999 or go to A&E*) | Directly checked. |
| Non-blanching rash | [NICE NG143](https://www.nice.org.uk/guidance/ng143/chapter/Recommendations#table-1-traffic-light-system-for-identifying-risk-of-serious-illness) (Table 1 Red; Rec 1.5.10); [NHS Meningitis](https://www.nhs.uk/conditions/meningitis/) (*Symptoms of meningitis*) | Directly checked. |
| Bulging soft spot (fontanelle) | [NICE NG143](https://www.nice.org.uk/guidance/ng143/chapter/Recommendations#table-1-traffic-light-system-for-identifying-risk-of-serious-illness) (Table 1 Red; Rec 1.2.6, 1.2.19); [NHS Meningitis](https://www.nhs.uk/conditions/meningitis/) (*Symptoms of meningitis*) | Directly checked. **Flag:** Fontanelle applies to infants; review age limit. |
| Neck stiffness | [NICE NG143](https://www.nice.org.uk/guidance/ng143/chapter/Recommendations#table-1-traffic-light-system-for-identifying-risk-of-serious-illness) (Table 1 Red; Rec 1.2.19); [NHS Fever](https://www.nhs.uk/symptoms/fever-in-children/) (*Call 999 or go to A&E*) | Directly checked. |
| Any seizure / convulsion | [NICE NG143](https://www.nice.org.uk/guidance/ng143/chapter/Recommendations#table-1-traffic-light-system-for-identifying-risk-of-serious-illness) (Table 1 Red: *Status epilepticus*; Rec 1.5.10: *"the child has a fit"*); [NHS Fever](https://www.nhs.uk/symptoms/fever-in-children/) (*Call 999 or go to A&E*); WHO IMCI Booklet ([landing page](https://www.who.int/publications/i/item/9789241506823)) | NICE/NHS directly checked. **WHO IMCI PDF interior NOT opened/checked** (chart PDF returned 404; Module PDFs unparsed). **Flag:** Code triggers on *any* seizure vs. NICE Table 1 *status epilepticus*. |
| Difficulty breathing | [NICE NG143](https://www.nice.org.uk/guidance/ng143/chapter/Recommendations#table-1-traffic-light-system-for-identifying-risk-of-serious-illness) (Table 1 Red: grunting, RR > 60, moderate/severe chest indrawing; Rec 1.2.6) | Directly checked. |
| Severe dehydration | [NICE CG84](https://www.nice.org.uk/guidance/cg84/chapter/Recommendations) (Sec 1.2.1 *Assessing dehydration and shock* red-flag signs) | Directly checked (WHO IMCI PDF not opened). |
| Temp `≥ 40.0°C` alone (`≥ 3 mo`) | **No standalone NICE NG143 Red rule found** ([NICE NG143](https://www.nice.org.uk/guidance/ng143/chapter/Recommendations#table-1-traffic-light-system-for-identifying-risk-of-serious-illness)) | **FLAGGED:** Kept unchanged per review condition; NICE/AAP emphasize behavior/red flags over temperature height alone. |
| Blood in stool (`blood_present`) | [NICE CG84](https://www.nice.org.uk/guidance/cg84/chapter/Recommendations) (Sec 1.1.1 differential diagnosis; Sec 1.2.2 stool microbiology) | **FLAGGED:** Kept as ER trigger pending review of urgent clinic vs. ER routing. |
| Continuous crying with parent-reported fever and age `< 5 y` | [NICE NG143](https://www.nice.org.uk/guidance/ng143/chapter/Recommendations#assessment-of-risk-of-serious-illness) (Rec 1.2.5) | **Pending pediatrician review.** Applied when fever and continuous crying are reported in any combination of active unified reports within 72 hours. Other nonstop crying is shown for clinician review, not escalated by this rule. |
| Hard or swollen tummy | [NHS Healthier Together — tummy ache](https://swlondon-healthiertogether.nhs.uk/children-and-young-people/concerned-your-child-is-unwell/tummy-ache) (urgent-help guidance) | **Pending pediatrician review.** Trapped wind is a separate input and does not trigger this warning alone. |
| Parent-assessed severe symptoms | [NICE NG143](https://www.nice.org.uk/guidance/ng143/chapter/Recommendations#subjective-detection-of-fever-by-parents-and-carers) (Rec 1.1.6: reported parental perception of fever should be taken seriously) | **Application-level safeguard, pending pediatrician review.** Severe parent assessment receives at least same-day clinic advice when no higher urgency applies; this is not a NICE-validated severity threshold. |

### Danger Signs Not Yet Covered (For Clinician Review)
The following NICE NG143 / NICE CG84 / NHS red flags do not yet have dedicated structured inputs and should be reviewed for inclusion:
- **Hard to wake / unusually drowsy / unresponsive** (decreased level of consciousness)
- **Blue lips / tongue (cyanosis)** or **pale, mottled, ashen, or abnormally cold skin**
- **Unable to drink or breastfeed** (or persistent vomiting of all fluids / **vomiting everything**)
- **Bilious (green) vomit** or **severe/localized abdominal pain**
- **Weak or high-pitched cry**, or continuous crying outside the fever-and-under-5 rule above
- **Objective fast breathing count / chest indrawing / grunting** (beyond the generic difficulty-breathing checkbox)
- **No wet diapers / no urine for 8–12+ hours**

---

## 5. Unified Common Ailments Tracker

The `/fever-tracker` page presents one checklist so parents can report multiple symptoms without selecting a diagnosis. A submission writes exactly one `common_ailment_logs` row containing the checked symptoms, parent-assessed severity, duration, optional temperature, and diarrhea/hydration details. A per-child submission token prevents a repeated POST from storing the same report twice. An empty temperature remains `NULL`/unknown; it is not converted to zero, a normal reading, or a fever reading.

The recommendation engine maps one report into the existing fever, cough, colds, and diarrhea feature inputs. Multiple symptoms can therefore affect multiple condition scores, while the report contributes only one event to the 14-day prior-log count. Existing score weights and fixed medical thresholds are unchanged. The top condition/article reasons are generated from logged details (for example, age, symptoms, duration, and parent-reported severity); the user-facing wording describes care topics that **may be related to** symptoms and explicitly says the tool is not a diagnosis.

The deterministic 72-hour safety gate runs ahead of scored results. It inspects all active unified reports as well as legacy fever, respiratory, and diarrhea records. The tracker applies the same window to its emergency banner and special guidance, so a later blank or normal record cannot clear an earlier active warning. New continuous-cry and hard/swollen-tummy guidance is source-linked in the UI and marked pending pediatrician review.

### Persistence, Migration, and Access

- **SQLite:** startup inspects the actual `fever_readings` DDL from `sqlite_master`, makes a timestamped backup, copies the table rows into a rebuilt table, restores its indexes and triggers, verifies row counts and foreign keys, and checks that temperature columns are nullable. The local migration test reports row counts before and after and confirms backup/schema preservation.
- **PostgreSQL:** `db.create_all()` first creates missing tables, then startup calls `_migrate_postgresql_common_ailment_rls()` to enable/force row-level security, revoke public/`anon`/`authenticated` grants, create the parent-owner and registered-clinic read policies, and grant table/sequence access back to `authenticated`. Because the configured Supabase app login has `BYPASSRLS`, common-report queries switch transaction-locally to the non-bypass `authenticated` role; the migration fails if the app login cannot assume it. The two policies and role switch are validated against the live Supabase database, with temporary test rows rolled back. The app login itself still bypasses RLS for unrelated tables; this feature uses the lower-privilege role only around common-report operations.
