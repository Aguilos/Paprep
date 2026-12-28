"""
Safety-Gated Multi-Factor Weighted Scoring Recommendation Engine.

Methodology:
1. Deterministic Clinical Safety Gate (Fixed Red-Flag Rules):
   Evaluates hard emergency thresholds (infant <3 mo with fever >= 38°C,
   temp >= 40°C, difficulty breathing, blood in stool, or severe dehydration)
   before scoring so emergencies always override and pin at the top.
2. Patient Feature Vector Extraction:
   Aggregates age, active & historical symptom logs (with 72h–14d exponential
   recency decay), duration, severity/clinical assessments, daily checklist
   adherence gaps, and module quiz assessments.
3. Multi-Factor Weighted Scoring with Non-Linear Interactions:
   Computes continuous scores across candidate conditions and articles using
   age vulnerability/fit, symptom intensity, tiered/logarithmic duration
   escalation, co-occurring symptom interaction terms (e.g., fever + cough,
   diarrhea + missed hydration checklist), and recurrence history.
4. Explainable Per-Item Reason Generation:
   Produces concise, factor-grounded explanations (e.g., "cough for 2 days, age 1")
   for every top condition and recommended article.
"""

from datetime import date, datetime, timedelta
import math


METHODOLOGY_INFO = {
    'name': 'Safety-Gated Multi-Factor Weighted Scoring',
    'short_name': 'Risk-Weighted + Safety Gate',
    'summary': (
        'Combines deterministic clinical red-flag rules on top with continuous '
        'multi-factor scoring across child age, entered symptoms, severity, '
        'duration, clinical/checklist assessments, and past 14-day logs.'
    ),
    'factors': [
        'Fixed emergency safety rules (always prioritized)',
        'Child age & developmental vulnerability',
        'Active symptoms & co-occurring interactions',
        'Severity & clinical/checklist assessments',
        'Symptom duration & 14-day log history',
    ],
}

SEVERITY_RANK = {
    'general': 0,
    'monitor': 1,
    'high': 2,
    'emergency': 3,
}

# Active time window for deterministic emergency safety rules (flagged for clinician review)
SAFETY_GATE_WINDOW_HOURS = 72

# Article-level semantic rules derived cleanly via keyword/category matching so
# both curated Philippine articles and live NewsAPI articles are scored uniformly.
_ARTICLE_AGE_CONSTRAINTS = (
    # (keyword_in_title_or_desc, min_months, max_months, target_mid_months)
    ('honey', 12, 72, 24),
    ('safe sleep', 0, 12, 4),
    ('newborn', 0, 6, 2),
    ('exclusive breastfeeding', 0, 12, 3),
    ('first six months', 0, 12, 3),
    ('starting solid foods at 6 months', 5, 18, 8),
    ('lugaw', 6, 48, 14),
    ('potty training', 18, 48, 30),
    ('preschool', 24, 72, 42),
    ('daycare', 18, 72, 36),
    ('baon', 24, 84, 48),
    ('pinggang pinoy', 12, 84, 36),
    ('first 1,000 days', 0, 30, 12),
    ('diaper rash', 0, 36, 10),
    ('fontanelle', 0, 24, 6),
    ('bumbunan', 0, 24, 6),
    ('pentavalent', 1, 24, 6),
    ('lagundi', 24, 144, 48),
    ('choking', 6, 48, 20),
    ('balde', 6, 48, 18),
    ('car seat', 0, 144, 36),
)

_SYMPTOM_TAG_KEYWORDS = {
    'dengue': ('dengue', 'mosquito', 'kulambo'),
    'high_fever': ('paracetamol', '40°c', 'seizure', 'rush to the er', 'warning signs', 'barangay health center', 'rash', 'meningitis'),
    'fever_comfort': ('alcohol rubs', 'dressing a feverish', 'dehydration during fever', 'oresol'),
    'wheezing': ('wheezing', 'asthma', 'nebulizer', 'inhaler', 'amihan'),
    'breathing_distress': ('fast breathing', 'chest indrawing', 'pneumonia', 'croup', 'barking', 'pertussis', 'ubong dalahit'),
    'cough_relief': ('cough relief', 'honey', 'lagundi', 'tinola', 'mucus', 'katol'),
    'prolonged_cough': ('pertussis', 'pneumonia', 'lungs', 'asthma', 'lagundi'),
    'nasal_congestion': ('saline', 'stuffy', 'nasal', 'congested', 'aircon'),
    'sore_throat': ('sore throat', 'sopas', 'calamansi'),
    'viral_cold': ('antibiotics', 'rainy season', 'amihan colds', 'handwashing', 'ear infection', 'flu'),
    'dehydration': ('oresol', 'dehydration', 'rehydration', 'bumbunan', 'rice water', 'am ('),
    'blood_stool': ('urgent lab tests', 'blood in stool', 'amoebiasis'),
    'diarrhea_feeding': ('lugaw', 'saba banana', 'loperamide', 'safe water', 'diaper rash'),
    'hydration_gap': ('oresol', 'hydration', 'plain water', 'palamig', 'safe water', 'dehydration'),
    'nutrition_gap': ('pinggang pinoy', 'malunggay', 'first 1,000 days', 'vitamin a', 'iron', 'supplementary feeding', 'zinc'),
    'sleep_gap': ('bedtime', 'sleep', 'nighttime'),
    'recurrent': ('preventing', 'vaccination', 'vaccines', 'chikiting ligtas', 'handwashing', 'smoke', 'katol'),
}

_HIGH_ACUITY_KEYWORDS = (
    'warning signs', 'er', 'emergency', 'red flags', 'fast breathing',
    'chest indrawing', 'seizure', 'urgent', 'severe dehydration', 'pertussis',
    'blood in stool', 'pneumonia', 'dengue', 'button batteries', 'poison',
)

_MONITOR_ACUITY_KEYWORDS = (
    'paracetamol', 'oresol', 'when to visit', 'wheezing', 'ear infection',
    'antibiotics', 'loperamide', 'lagundi', 'croup', 'prolonged',
)

_DURATION_LONG_KEYWORDS = (
    'when to visit', 'urgent lab', 'pneumonia', 'pertussis', 'ear infection',
    'asthma', 'zinc', 'recovery', 'prolonged', 'lagundi',
)


def _format_short_age(age_months):
    if age_months < 1:
        return 'newborn'
    if age_months < 12:
        return f'age {age_months} mo'
    return f'age {age_months // 12}'


def _recency_decay(recorded_at, now, half_life_hours=72.0):
    if not recorded_at:
        return 0.5
    hours = max(0.0, (now - recorded_at).total_seconds() / 3600.0)
    return math.exp(-hours / half_life_hours)


def _compute_duration_factor(duration_days):
    """Non-linear (logarithmic + tiered) escalation for symptom duration."""
    d = max(1, int(duration_days or 1))
    tier_bonus = 0.0
    if d >= 7:
        tier_bonus = 10.0
    elif d >= 3:
        tier_bonus = 5.0
    elif d >= 2:
        tier_bonus = 2.0
    return round(min(18.0, 4.5 * math.log1p(d) + tier_bonus), 2)


def _infer_fever_duration_days(fever_readings, now):
    """Infer fever span in days from recent logged readings (last 7 days)."""
    recent = [
        r for r in fever_readings
        if (
            (r.value_celsius is not None and r.value_celsius >= 37.8)
            or getattr(r, 'fever_present', False)
        )
        and (now - r.recorded_at).total_seconds() <= 7 * 86400
    ]
    if not recent:
        return 0
    oldest = min(r.recorded_at for r in recent)
    newest = max(r.recorded_at for r in recent)
    span_hours = max(0.0, (newest - oldest).total_seconds() / 3600.0)
    return max(1, int(math.ceil(span_hours / 24.0)) if span_hours >= 12 else 1)


def _assess_fever(child_age_months, readings, now):
    if not readings:
        return {
            'level': 'general', 'trigger': None,
            'recent_24h_fever_count': 0, 'active_red_flags': [],
        }

    from models import FEVER_WARNING_FIELDS

    safety_cutoff = now - timedelta(hours=SAFETY_GATE_WINDOW_HOURS)
    active_warning_readings = [
        reading for reading in readings
        if reading.recorded_at >= safety_cutoff
        and any(getattr(reading, field, False) for field, _ in FEVER_WARNING_FIELDS)
    ]
    red_flags = list(dict.fromkeys(
        label
        for reading in active_warning_readings
        for field, label in FEVER_WARNING_FIELDS
        if getattr(reading, field, False)
    ))
    cutoff_24h = now - timedelta(hours=24)
    recent_24h_count = sum(
        1 for reading in readings
        if (
            (reading.value_celsius is not None and reading.value_celsius >= 38.0)
            or getattr(reading, 'fever_present', False)
        ) and reading.recorded_at >= cutoff_24h
    )
    temperature_readings = [
        reading for reading in readings if reading.value_celsius is not None
    ]

    if red_flags:
        return {
            'level': 'emergency',
            'trigger': ', '.join(red_flags),
            'recent_24h_fever_count': recent_24h_count,
            'active_red_flags': red_flags,
        }
    if not temperature_readings:
        return {
            'level': 'general', 'trigger': None,
            'recent_24h_fever_count': recent_24h_count, 'active_red_flags': [],
        }

    latest = temperature_readings[0]
    temp = float(latest.value_celsius)
    if child_age_months < 3 and temp >= 38.0:
        return {
            'level': 'emergency',
            'trigger': f'infant under 3 months with fever {temp:.1f}°C',
            'recent_24h_fever_count': recent_24h_count,
            'active_red_flags': [],
        }
    if temp >= 40.0:
        return {
            'level': 'emergency',
            'trigger': f'very high fever {temp:.1f}°C (≥ 40.0°C)',
            'recent_24h_fever_count': recent_24h_count,
            'active_red_flags': [],
        }
    if temp >= 39.0 or recent_24h_count >= 3:
        return {
            'level': 'high', 'trigger': None,
            'recent_24h_fever_count': recent_24h_count, 'active_red_flags': [],
        }
    if temp >= 38.0:
        return {
            'level': 'monitor', 'trigger': None,
            'recent_24h_fever_count': recent_24h_count, 'active_red_flags': [],
        }
    return {
        'level': 'general', 'trigger': None,
        'recent_24h_fever_count': recent_24h_count, 'active_red_flags': [],
    }


def active_temperature_alerts(child_age_months, readings, now):
    cutoff = now - timedelta(hours=SAFETY_GATE_WINDOW_HOURS)
    alerts = []
    for reading in readings:
        if reading.recorded_at < cutoff or reading.value_celsius is None:
            continue
        temp = float(reading.value_celsius)
        if child_age_months < 3 and temp >= 38.0:
            alerts.append(f'infant under 3 months with fever {temp:.1f}°C')
        elif temp >= 40.0:
            alerts.append(f'very high fever {temp:.1f}°C (≥ 40.0°C)')
    return list(dict.fromkeys(alerts))


def _assess_respiratory(episode):
    if not episode:
        return {'level': 'general', 'trigger': None}
    if episode.difficulty_breathing:
        return {
            'level': 'emergency',
            'trigger': f'difficulty breathing with {episode.symptom_type}',
        }
    if episode.wheezing or episode.severity == 'severe' or episode.duration_days >= 7:
        return {'level': 'high', 'trigger': None}
    if episode.fever_present or episode.severity == 'moderate' or episode.duration_days >= 3:
        return {'level': 'monitor', 'trigger': None}
    return {'level': 'general', 'trigger': None}


def _assess_diarrhea(episode):
    if not episode:
        return {'level': 'general', 'trigger': None}
    if episode.blood_present or episode.dehydration_signs == 'severe':
        reason_part = 'blood in stool' if episode.blood_present else 'severe dehydration signs'
        return {
            'level': 'emergency',
            'trigger': f'{reason_part} ({episode.episodes_per_day}/day for {episode.duration_days}d)',
        }
    if episode.dehydration_signs == 'moderate' or episode.episodes_per_day >= 6 or episode.duration_days >= 3:
        return {'level': 'high', 'trigger': None}
    if episode.dehydration_signs == 'mild' or episode.episodes_per_day >= 3 or episode.duration_days >= 2:
        return {'level': 'monitor', 'trigger': None}
    return {'level': 'general', 'trigger': None}


def _extract_checklist_assessment(child, checklists, now):
    """Analyze last 7 days of HealthChecklist logs for dietary/hydration/health gaps."""
    if not checklists:
        return {
            'days_logged': 0,
            'avg_completion_pct': None,
            'hydration_missed': False,
            'nutrition_gap': False,
            'sleep_gap': False,
            'illness_flagged': False,
            'notes_keywords': set(),
        }

    from routes.symptoms import CHECKLIST_ITEMS
    bracket = child.age_bracket
    expected_keys = {
        item['key']
        for cat in CHECKLIST_ITEMS.values()
        for item in cat['items']
        if bracket in item['ages']
    }
    total_expected = max(1, len(expected_keys))

    pcts = []
    water_missed_days = 0
    nutrition_missed_days = 0
    sleep_missed_days = 0
    illness_flagged = False
    notes_keywords = set()

    for rec in checklists:
        checked = set(rec.get_checked() if hasattr(rec, 'get_checked') else [])
        pcts.append(len(checked) / total_expected)
        if 'water' in expected_keys and 'water' not in checked:
            water_missed_days += 1
        nutrition_keys = {'fruit_veg', 'protein', 'breakfast', 'no_sugary'} & expected_keys
        if nutrition_keys and len(nutrition_keys - checked) >= 2:
            nutrition_missed_days += 1
        if 'sleep_ok' in expected_keys and 'sleep_ok' not in checked:
            sleep_missed_days += 1
        if 'no_fever' in expected_keys and 'no_fever' not in checked:
            illness_flagged = True
        if 'bowel_ok' in expected_keys and 'bowel_ok' not in checked:
            illness_flagged = True
        note_text = (getattr(rec, 'notes', None) or '').lower()
        for kw in ('fever', 'cough', 'cold', 'diarrhea', 'vomit', 'rash', 'water', 'appetite', 'tired', 'wheez'):
            if kw in note_text:
                notes_keywords.add(kw)

    avg_pct = round(sum(pcts) / len(pcts) * 100) if pcts else None
    return {
        'days_logged': len(checklists),
        'avg_completion_pct': avg_pct,
        'hydration_missed': water_missed_days >= 1,
        'nutrition_gap': nutrition_missed_days >= 1 or (avg_pct is not None and avg_pct < 60),
        'sleep_gap': sleep_missed_days >= 2,
        'illness_flagged': illness_flagged,
        'notes_keywords': notes_keywords,
    }


def extract_child_features(
    child,
    user=None,
    session_topic=None,
    now=None,
    fever_readings=None,
    resp_episodes=None,
    diarr_episodes=None,
    common_ailment_logs=None,
    checklists=None,
    module_progress=None,
):
    """
    Build the full patient feature vector from parent-entered symptoms,
    duration, assessments, checklist adherence, module progress, and past logs.
    Accepts optional pre-loaded collections for deterministic unit testing.
    """
    now = now or datetime.utcnow()
    window_14d = now - timedelta(days=14)
    window_7d_date = (now - timedelta(days=6)).date()
    common_history_provided = all(
        records is not None
        for records in (fever_readings, resp_episodes, diarr_episodes)
    )
    legacy_fever_readings = fever_readings
    legacy_resp_episodes = resp_episodes
    legacy_diarr_episodes = diarr_episodes

    if fever_readings is None:
        from models import FeverReading
        fever_readings = FeverReading.query.filter(
            FeverReading.child_id == child.id,
            FeverReading.recorded_at >= window_14d,
        ).order_by(FeverReading.recorded_at.desc(), FeverReading.id.desc()).all()

    if resp_episodes is None:
        from models import RespiratoryEpisode
        resp_episodes = RespiratoryEpisode.query.filter(
            RespiratoryEpisode.child_id == child.id,
            RespiratoryEpisode.recorded_at >= window_14d,
        ).order_by(RespiratoryEpisode.recorded_at.desc(), RespiratoryEpisode.id.desc()).all()

    if diarr_episodes is None:
        from models import DiarrheaEpisode
        diarr_episodes = DiarrheaEpisode.query.filter(
            DiarrheaEpisode.child_id == child.id,
            DiarrheaEpisode.recorded_at >= window_14d,
        ).order_by(DiarrheaEpisode.recorded_at.desc(), DiarrheaEpisode.id.desc()).all()

    if common_ailment_logs is None:
        if common_history_provided:
            common_ailment_logs = []
        else:
            from models import CommonAilmentLog
            if user and getattr(user, 'is_authenticated', False):
                from services.rls_context import (
                    common_ailment_rls_role,
                    set_common_ailment_rls_context,
                )
                set_common_ailment_rls_context(user_id=user.id)
                with common_ailment_rls_role():
                    common_ailment_logs = CommonAilmentLog.query.filter(
                        CommonAilmentLog.child_id == child.id,
                        CommonAilmentLog.recorded_at >= window_14d,
                    ).order_by(
                        CommonAilmentLog.recorded_at.desc(),
                        CommonAilmentLog.id.desc(),
                    ).all()
            else:
                common_ailment_logs = []

    legacy_fever_readings = fever_readings
    legacy_resp_episodes = resp_episodes
    legacy_diarr_episodes = diarr_episodes

    common_ailment_logs = list(common_ailment_logs)

    def has_symptom(record, key):
        return getattr(record, 'has_symptom', lambda _key: False)(key)

    from models import FEVER_WARNING_FIELDS

    def is_fever_event(record):
        return (
            (record.value_celsius is not None and record.value_celsius >= 37.8)
            or getattr(record, 'fever_present', False)
            or any(getattr(record, field, False) for field, _ in FEVER_WARNING_FIELDS)
        )

    common_fever_logs = [
        log for log in common_ailment_logs
        if log.value_celsius is not None
        or log.fever_present
        or any(getattr(log, field, False) for field, _ in FEVER_WARNING_FIELDS)
    ]
    def record_sort_key(record):
        return record.recorded_at, getattr(record, 'id', None) or 0

    fever_readings = sorted(
        list(fever_readings) + common_fever_logs,
        key=record_sort_key,
        reverse=True,
    )
    resp_episodes = sorted(
        list(resp_episodes) + [
            log for log in common_ailment_logs
            if has_symptom(log, 'cough')
            or has_symptom(log, 'runny_stuffy_nose')
            or has_symptom(log, 'sore_throat')
        ],
        key=record_sort_key,
        reverse=True,
    )
    diarr_episodes = sorted(
        list(diarr_episodes) + [
            log for log in common_ailment_logs
            if has_symptom(log, 'diarrhea')
            or log.blood_present
            or log.dehydration_signs != 'none'
        ],
        key=record_sort_key,
        reverse=True,
    )

    if checklists is None:
        from models import HealthChecklist
        checklists = HealthChecklist.query.filter(
            HealthChecklist.child_id == child.id,
            HealthChecklist.date >= window_7d_date,
        ).order_by(HealthChecklist.date.desc()).all()

    if module_progress is None:
        module_progress = []
        if user and getattr(user, 'is_authenticated', False):
            from models import ModuleProgress
            module_progress = ModuleProgress.query.filter_by(user_id=user.id).order_by(
                ModuleProgress.updated_at.desc(), ModuleProgress.id.desc()
            ).all()

    age_months = int(getattr(child, 'age_months', 24) or 0)
    age_short = _format_short_age(age_months)

    cough_eps = [
        episode for episode in resp_episodes
        if episode.symptom_type == 'cough' or has_symptom(episode, 'cough')
    ]
    cold_eps = [
        episode for episode in resp_episodes
        if episode.symptom_type != 'cough'
        or has_symptom(episode, 'runny_stuffy_nose')
        or has_symptom(episode, 'sore_throat')
    ]

    latest_fever = fever_readings[0] if fever_readings else None
    temperature_readings = [reading for reading in fever_readings if reading.value_celsius is not None]
    latest_temperature = temperature_readings[0] if temperature_readings else None
    latest_cough = cough_eps[0] if cough_eps else None
    latest_cold = cold_eps[0] if cold_eps else None
    latest_diarr = diarr_episodes[0] if diarr_episodes else None

    fever_assess = _assess_fever(age_months, fever_readings, now)
    temperature_alerts = active_temperature_alerts(age_months, temperature_readings, now)
    cough_assess = _assess_respiratory(latest_cough)
    cold_assess = _assess_respiratory(latest_cold)
    diarr_assess = _assess_diarrhea(latest_diarr)

    checklist_assess = _extract_checklist_assessment(child, checklists, now)

    # Module interest & quiz assessment gaps
    interest_weights = {'parenting': 0.0, 'nutrition': 0.0, 'safety': 0.0}
    quiz_gaps = set()
    if session_topic in interest_weights:
        interest_weights[session_topic] += 8.0
    for idx, prog in enumerate(module_progress[:10]):
        mod = getattr(prog, 'module', None)
        cat = getattr(mod, 'category', None) if mod else None
        if cat in interest_weights:
            recency_w = max(0.3, 1.0 - idx * 0.12)
            interest_weights[cat] += 6.0 * recency_w
            if prog.quiz_score is not None and prog.quiz_score < 70:
                quiz_gaps.add(cat)
                interest_weights[cat] += 6.0

    # Active 72-hour window counts + 14-day history counts
    cutoff_72h = now - timedelta(hours=SAFETY_GATE_WINDOW_HOURS)
    cough_72h = [e for e in cough_eps if e.recorded_at >= cutoff_72h]
    cold_72h = [e for e in cold_eps if e.recorded_at >= cutoff_72h]
    diarr_72h = [e for e in diarr_episodes if e.recorded_at >= cutoff_72h]
    fever_14d = [record for record in fever_readings if is_fever_event(record)]
    fever_72h = [
        record for record in fever_14d if record.recorded_at >= cutoff_72h
    ]
    active_common_ailment_logs = [
        log for log in common_ailment_logs
        if log.recorded_at >= cutoff_72h
    ]

    def event_id(record):
        return getattr(record, 'id', None) or id(record)

    illness_event_keys = {
        ('fever', event_id(reading))
        for reading in legacy_fever_readings
        if is_fever_event(reading)
    }
    illness_event_keys.update(
        ('respiratory', event_id(episode)) for episode in legacy_resp_episodes
    )
    illness_event_keys.update(
        ('diarrhea', event_id(episode)) for episode in legacy_diarr_episodes
    )
    illness_event_keys.update(('common', event_id(log)) for log in common_ailment_logs)

    return {
        'child_name': getattr(child, 'name', 'Your child'),
        'age_months': age_months,
        'age_display': getattr(child, 'age_display', age_short),
        'age_short': age_short,
        'age_bracket': getattr(child, 'age_bracket', '1–2 years'),
        'now': now,
        'fever': {
            'latest': latest_fever,
            'latest_temperature': latest_temperature,
            'active_red_flags': fever_assess['active_red_flags'],
            'active_temperature_alerts': temperature_alerts,
            'count_14d': len(fever_14d),
            'count_72h': len(fever_72h),
            'count_24h': fever_assess['recent_24h_fever_count'],
            'peak_c': max((r.value_celsius for r in temperature_readings), default=None),
            'duration_days': _infer_fever_duration_days(fever_readings, now),
            'assessment': fever_assess,
            'recency': _recency_decay(latest_fever.recorded_at, now) if latest_fever else 0.0,
        },
        'cough': {
            'latest': latest_cough,
            'count_14d': len(cough_eps),
            'count_72h': len(cough_72h),
            'assessment': cough_assess,
            'recency': _recency_decay(latest_cough.recorded_at, now) if latest_cough else 0.0,
        },
        'colds': {
            'latest': latest_cold,
            'count_14d': len(cold_eps),
            'count_72h': len(cold_72h),
            'assessment': cold_assess,
            'recency': _recency_decay(latest_cold.recorded_at, now) if latest_cold else 0.0,
        },
        'diarrhea': {
            'latest': latest_diarr,
            'count_14d': len(diarr_episodes),
            'count_72h': len(diarr_72h),
            'assessment': diarr_assess,
            'recency': _recency_decay(latest_diarr.recorded_at, now) if latest_diarr else 0.0,
        },
        'legacy_resp_episodes': legacy_resp_episodes,
        'legacy_diarr_episodes': legacy_diarr_episodes,
        'active_common_ailment_logs': active_common_ailment_logs,
        'illness_log_count_14d': len(illness_event_keys),
        'active_symptoms': {
            symptom
            for log in common_ailment_logs
            for symptom in (log.symptoms or [])
        },
        'checklist': checklist_assess,
        'interest_weights': interest_weights,
        'quiz_gaps': quiz_gaps,
    }


def evaluate_safety_rules(features):
    """
    Fixed deterministic clinical safety rules evaluated ON TOP of scoring.
    If any red-flag threshold is met, returns an emergency alert payload that
    cannot be outranked by lower-priority scores.
    """
    triggers = []
    pinned_topics = []
    now = features['now']
    cutoff_72h = now - timedelta(hours=SAFETY_GATE_WINDOW_HOURS)

    fever = features['fever']
    if fever['active_red_flags']:
        for flag in fever['active_red_flags']:
            triggers.append({
                'condition': 'fever',
                'rule': flag,
                'detail': f"{flag} reported ({features['age_short']})",
            })
        pinned_topics.append('fever')

    if fever['active_temperature_alerts']:
        for temp_rule in fever['active_temperature_alerts']:
            triggers.append({
                'condition': 'fever',
                'rule': temp_rule,
                'detail': f"{temp_rule} ({features['age_short']})",
            })
        pinned_topics.append('fever')

    for ep in features.get('legacy_resp_episodes', []):
        if ep.recorded_at < cutoff_72h:
            continue
        assess = _assess_respiratory(ep)
        if assess['level'] == 'emergency' and assess['trigger']:
            condition = 'cough' if ep.symptom_type == 'cough' else 'colds'
            triggers.append({
                'condition': condition,
                'rule': assess['trigger'],
                'detail': f"{ep.symptom_type} for {ep.duration_days} day{'s' if ep.duration_days != 1 else ''} ({features['age_short']})",
            })
            pinned_topics.append(condition)

    for ep in features.get('legacy_diarr_episodes', []):
        if ep.recorded_at < cutoff_72h:
            continue
        assess = _assess_diarrhea(ep)
        if assess['level'] == 'emergency' and assess['trigger']:
            triggers.append({
                'condition': 'diarrhea',
                'rule': assess['trigger'],
                'detail': f"diarrhea {ep.episodes_per_day}/day for {ep.duration_days} day{'s' if ep.duration_days != 1 else ''} ({features['age_short']})",
            })
            pinned_topics.append('diarrhea')

    from models import FEVER_WARNING_FIELDS
    for log in features.get('active_common_ailment_logs', []):
        selected = set(log.symptoms or [])
        for field, label in FEVER_WARNING_FIELDS:
            if getattr(log, field, False):
                triggers.append({
                    'condition': 'fever',
                    'rule': label,
                    'detail': f"{label} reported ({features['age_short']})",
                })
                pinned_topics.append('fever')
        if log.difficulty_breathing:
            condition = (
                'cough' if 'cough' in selected else
                'colds' if selected & {'runny_stuffy_nose', 'sore_throat'} else
                'cough'
            )
            triggers.append({
                'condition': condition,
                'rule': 'difficulty breathing',
                'detail': f"difficulty breathing with reported symptoms for {log.duration_days} day{'s' if log.duration_days != 1 else ''} ({features['age_short']})",
            })
            pinned_topics.append(condition)
        diarrhea_emergency_rules = []
        if log.blood_present:
            diarrhea_emergency_rules.append('blood in stool')
        if log.dehydration_signs == 'severe':
            diarrhea_emergency_rules.append('severe dehydration signs')
        for rule in diarrhea_emergency_rules:
            triggers.append({
                'condition': 'diarrhea',
                'rule': rule,
                'detail': f"{rule} ({log.episodes_per_day}/day for {log.duration_days} day{'s' if log.duration_days != 1 else ''}, {features['age_short']})",
            })
            pinned_topics.append('diarrhea')

    if not triggers:
        return None

    summary_reasons = '; '.join(t['rule'] for t in triggers)
    return {
        'is_emergency': True,
        'title': 'Emergency Safety Rule Triggered — Seek Immediate Medical Care',
        'summary': f"Fixed safety override active for {features['child_name']} ({features['age_short']}): {summary_reasons}.",
        'triggers': triggers,
        'pinned_topics': list(dict.fromkeys(pinned_topics)),
        'actions': [
            'Call Philippine Emergency Hotline 911 or go to the nearest Emergency Room immediately.',
            'Do not wait for symptoms to subside before seeking clinical evaluation.',
            'Bring your logged temperature, symptom duration, and hydration records for the doctor.',
        ],
    }


def _age_vulnerability_multiplier(age_months):
    if age_months < 3:
        return 1.35
    if age_months < 12:
        return 1.20
    if age_months < 24:
        return 1.10
    return 1.0


def score_conditions(features):
    """
    Score each candidate condition/care domain ('fever', 'cough', 'colds',
    'diarrhea', 'nutrition', 'safety', 'parenting') using age, active & past
    symptom logs, severity, duration, assessments, and interaction terms.
    """
    age_months = features['age_months']
    age_short = features['age_short']
    age_mult = _age_vulnerability_multiplier(age_months)
    sev_bonus_map = {'general': 0.0, 'monitor': 14.0, 'high': 28.0, 'emergency': 45.0}
    ep_sev_map = {'mild': 8.0, 'moderate': 18.0, 'severe': 30.0}

    scores = {}

    # ── 1. Fever ────────────────────────────────────────────────
    f = features['fever']
    f_latest = f['latest_temperature']
    if f['latest'] and (
        (f_latest is not None and f_latest.value_celsius >= 37.8)
        or f['count_14d'] > 0
        or f['assessment']['level'] == 'emergency'
    ):
        temp = float(f_latest.value_celsius) if f_latest is not None else None
        base = (
            max(0.0, (temp - 37.2) * 14.0) if temp >= 37.5 else 8.0
        ) if temp is not None else 0.0
        sev_pts = sev_bonus_map[f['assessment']['level']]
        dur_pts = _compute_duration_factor(f['duration_days']) if f['duration_days'] else 0.0
        hist_pts = min(14.0, max(0, f['count_14d'] - 1) * 4.5 + max(0, f['count_24h'] - 1) * 3.5)
        # Synergy: fever + respiratory or fever + missed hydration checklist
        synergy = 0.0
        if features['cough']['count_72h'] > 0 or features['colds']['count_72h'] > 0:
            synergy += 7.0
        if features['checklist']['hydration_missed']:
            synergy += 5.0
        raw = (base + sev_pts + dur_pts + hist_pts + synergy) * age_mult * (0.45 + 0.55 * f['recency'])
        parts = []
        if f['assessment']['level'] == 'emergency' and f['assessment']['trigger']:
            parts.insert(0, f['assessment']['trigger'])
        if temp is not None:
            parts.append(
                f"latest temperature {temp:.1f}°C"
                if f['active_red_flags']
                else f"fever {temp:.1f}°C"
            )
        else:
            parts.append('no temperature recorded')
        if f['duration_days'] > 1:
            parts.append(f"for {f['duration_days']} days")
        if f['count_24h'] >= 2:
            parts.append(f"{f['count_24h']} logs in 24h")
        elif f['count_14d'] >= 2:
            parts.append(f"{f['count_14d']} recent logs")
        parts.append(age_short)
        scores['fever'] = {
            'key': 'fever',
            'label': 'Fever & Dengue Care',
            'score': round(min(100.0, raw), 1),
            'severity': f['assessment']['level'],
            'reason': ', '.join(parts),
            'breakdown': {
                'symptom': round(base, 1),
                'severity': round(sev_pts, 1),
                'duration': round(dur_pts, 1),
                'past_logs': round(hist_pts, 1),
                'interaction': round(synergy, 1),
            },
        }
    else:
        scores['fever'] = {
            'key': 'fever', 'label': 'Fever & Dengue Care', 'score': 6.0,
            'severity': 'general', 'reason': f"no recent fever logs, {age_short}", 'breakdown': {},
        }

    # ── 2. Cough ────────────────────────────────────────────────
    c = features['cough']
    c_ep = c['latest']
    if c_ep:
        base = 22.0 + (12.0 if c_ep.wheezing else 0.0) + (8.0 if c_ep.fever_present else 0.0)
        sev_pts = ep_sev_map.get(c_ep.severity, 8.0) + (15.0 if c_ep.difficulty_breathing else 0.0)
        dur_pts = _compute_duration_factor(c_ep.duration_days)
        hist_pts = min(14.0, max(0, c['count_14d'] - 1) * 5.0)
        synergy = 6.0 if (c_ep.fever_present and features['fever']['count_72h'] > 0) else 0.0
        raw = (base + sev_pts + dur_pts + hist_pts + synergy) * age_mult * (0.45 + 0.55 * c['recency'])
        desc = f"cough for {c_ep.duration_days} day{'s' if c_ep.duration_days != 1 else ''}"
        if c_ep.wheezing:
            desc += " with wheezing"
        elif c_ep.severity in ('moderate', 'severe'):
            desc += f" ({c_ep.severity})"
        reason_parts = [desc]
        if c['count_14d'] >= 2:
            reason_parts.append(f"{c['count_14d']} past logs")
        reason_parts.append(age_short)
        scores['cough'] = {
            'key': 'cough',
            'label': 'Cough & Respiratory Care',
            'score': round(min(100.0, raw), 1),
            'severity': c['assessment']['level'],
            'reason': ', '.join(reason_parts),
            'breakdown': {
                'symptom': round(base, 1),
                'severity': round(sev_pts, 1),
                'duration': round(dur_pts, 1),
                'past_logs': round(hist_pts, 1),
                'interaction': round(synergy, 1),
            },
        }
    else:
        scores['cough'] = {
            'key': 'cough', 'label': 'Cough & Respiratory Care', 'score': 5.0,
            'severity': 'general', 'reason': f"no recent cough logs, {age_short}", 'breakdown': {},
        }

    # ── 3. Colds ────────────────────────────────────────────────
    cl = features['colds']
    cl_ep = cl['latest']
    if cl_ep:
        base = 20.0 + (7.0 if cl_ep.fever_present else 0.0)
        sev_pts = ep_sev_map.get(cl_ep.severity, 8.0) + (15.0 if cl_ep.difficulty_breathing else 0.0)
        dur_pts = _compute_duration_factor(cl_ep.duration_days)
        hist_pts = min(12.0, max(0, cl['count_14d'] - 1) * 4.5)
        synergy = 5.0 if features['cough']['count_72h'] > 0 else 0.0
        raw = (base + sev_pts + dur_pts + hist_pts + synergy) * age_mult * (0.45 + 0.55 * cl['recency'])
        label_sym = 'colds' if cl_ep.symptom_type == 'other' else cl_ep.symptom_type
        reason_parts = [f"{label_sym} for {cl_ep.duration_days} day{'s' if cl_ep.duration_days != 1 else ''} ({cl_ep.severity})"]
        if cl['count_14d'] >= 2:
            reason_parts.append(f"{cl['count_14d']} past logs")
        reason_parts.append(age_short)
        scores['colds'] = {
            'key': 'colds',
            'label': 'Colds & Congestion Care',
            'score': round(min(100.0, raw), 1),
            'severity': cl['assessment']['level'],
            'reason': ', '.join(reason_parts),
            'breakdown': {
                'symptom': round(base, 1),
                'severity': round(sev_pts, 1),
                'duration': round(dur_pts, 1),
                'past_logs': round(hist_pts, 1),
                'interaction': round(synergy, 1),
            },
        }
    else:
        scores['colds'] = {
            'key': 'colds', 'label': 'Colds & Congestion Care', 'score': 5.0,
            'severity': 'general', 'reason': f"no recent cold logs, {age_short}", 'breakdown': {},
        }

    # ── 4. Diarrhea ─────────────────────────────────────────────
    d = features['diarrhea']
    d_ep = d['latest']
    if d_ep:
        dehyd_pts = {'none': 4.0, 'mild': 14.0, 'moderate': 26.0, 'severe': 42.0}.get(d_ep.dehydration_signs, 4.0)
        freq_pts = min(18.0, d_ep.episodes_per_day * 2.5) + (6.0 if d_ep.consistency == 'watery' else 2.0)
        blood_pts = 20.0 if d_ep.blood_present else 0.0
        dur_pts = _compute_duration_factor(d_ep.duration_days)
        hist_pts = min(14.0, max(0, d['count_14d'] - 1) * 5.0)
        synergy = 6.0 if features['checklist']['hydration_missed'] else 0.0
        raw = (dehyd_pts + freq_pts + blood_pts + dur_pts + hist_pts + synergy) * age_mult * (0.45 + 0.55 * d['recency'])
        desc = f"{d_ep.consistency} diarrhea for {d_ep.duration_days} day{'s' if d_ep.duration_days != 1 else ''}"
        if d_ep.dehydration_signs != 'none':
            desc += f" ({d_ep.dehydration_signs} dehydration)"
        elif d_ep.episodes_per_day >= 4:
            desc += f" ({d_ep.episodes_per_day}x/day)"
        scores['diarrhea'] = {
            'key': 'diarrhea',
            'label': 'Diarrhea & ORESOL Hydration',
            'score': round(min(100.0, raw), 1),
            'severity': d['assessment']['level'],
            'reason': f"{desc}, {age_short}",
            'breakdown': {
                'symptom': round(freq_pts, 1),
                'severity': round(dehyd_pts + blood_pts, 1),
                'duration': round(dur_pts, 1),
                'past_logs': round(hist_pts, 1),
                'interaction': round(synergy, 1),
            },
        }
    else:
        scores['diarrhea'] = {
            'key': 'diarrhea', 'label': 'Diarrhea & ORESOL Hydration', 'score': 5.0,
            'severity': 'general', 'reason': f"no recent diarrhea logs, {age_short}", 'breakdown': {},
        }

    # ── 5. Nutrition (Checklist gaps + recovery feeding + age + module assessment)
    chk = features['checklist']
    nutr_score = 22.0  # baseline priority for Philippine child nutrition
    nutr_reasons = []
    if age_months < 24:
        nutr_score += 8.0
        nutr_reasons.append('First 1,000 Days window')
    if chk['nutrition_gap']:
        nutr_score += 18.0
        nutr_reasons.append('dietary checklist gaps')
    if chk['hydration_missed']:
        nutr_score += 10.0
        nutr_reasons.append('missed hydration check')
    if d['count_72h'] > 0 or f['count_72h'] > 0:
        nutr_score += 10.0
        nutr_reasons.append('illness recovery feeding')
    nutr_score += features['interest_weights']['nutrition']
    if 'nutrition' in features['quiz_gaps']:
        nutr_reasons.append('nutrition quiz review')
    if not nutr_reasons:
        nutr_reasons.append('no recent illness or checklist gaps')
    nutr_reasons.append(age_short)
    scores['nutrition'] = {
        'key': 'nutrition',
        'label': 'Child Nutrition',
        'score': round(min(100.0, nutr_score), 1),
        'severity': 'monitor' if (chk['nutrition_gap'] or chk['hydration_missed']) else 'general',
        'reason': ', '.join(nutr_reasons[:3]),
        'breakdown': {},
    }

    # ── 6. Safety (Age hazards + illness/checklist safety + module assessment)
    saf_score = 18.0
    saf_reasons = []
    if age_months < 36:
        saf_score += 8.0
    if f['count_72h'] > 0:
        saf_score += 9.0
        saf_reasons.append('dengue & mosquito protection')
    if chk['days_logged'] > 0 and chk['avg_completion_pct'] is not None and chk['avg_completion_pct'] < 60:
        saf_score += 6.0
    saf_score += features['interest_weights']['safety']
    if 'safety' in features['quiz_gaps']:
        saf_reasons.append('safety quiz review')
    if not saf_reasons:
        saf_reasons.append('no active fever or safety alerts')
    saf_reasons.append(age_short)
    scores['safety'] = {
        'key': 'safety',
        'label': 'Child Safety',
        'score': round(min(100.0, saf_score), 1),
        'severity': 'general',
        'reason': ', '.join(saf_reasons[:3]),
        'breakdown': {},
    }

    # ── 7. Parenting (Developmental stage + sleep gap + module assessment)
    par_score = 16.0
    par_reasons = []
    if chk['sleep_gap']:
        par_score += 14.0
        par_reasons.append('sleep checklist gaps')
    if 12 <= age_months <= 60:
        par_score += 6.0
    par_score += features['interest_weights']['parenting']
    if 'parenting' in features['quiz_gaps']:
        par_reasons.append('parenting quiz review')
    if not par_reasons:
        par_reasons.append('no sleep gaps logged')
    par_reasons.append(age_short)
    scores['parenting'] = {
        'key': 'parenting',
        'label': 'Parenting & Development',
        'score': round(min(100.0, par_score), 1),
        'severity': 'general',
        'reason': ', '.join(par_reasons[:3]),
        'breakdown': {},
    }

    return scores


def _inspect_article_profile(article):
    """Extract age band, symptom tags, acuity level, and duration tags from an article."""
    cat = (article.get('category') or 'nutrition').lower()
    text = f"{article.get('title', '')} {article.get('description', '')}".lower()

    min_m = article.get('min_age_months', 0)
    max_m = article.get('max_age_months', 144)
    pref_m = article.get('preferred_age_months')

    for kw, a_min, a_max, a_pref in _ARTICLE_AGE_CONSTRAINTS:
        if kw in text:
            min_m = max(min_m, a_min)
            max_m = min(max_m, a_max)
            pref_m = a_pref if pref_m is None else pref_m

    tags = set(article.get('symptom_tags') or ())
    for tag, kws in _SYMPTOM_TAG_KEYWORDS.items():
        if any(kw in text for kw in kws):
            tags.add(tag)

    if any(kw in text for kw in _HIGH_ACUITY_KEYWORDS):
        acuity = 'emergency_high'
    elif any(kw in text for kw in _MONITOR_ACUITY_KEYWORDS):
        acuity = 'monitor'
    else:
        acuity = 'general'

    long_duration = any(kw in text for kw in _DURATION_LONG_KEYWORDS)

    return {
        'category': cat,
        'min_age_months': min_m,
        'max_age_months': max_m,
        'preferred_age_months': pref_m,
        'tags': tags,
        'acuity': acuity,
        'long_duration': long_duration,
    }


def _compute_age_fit(age_months, profile):
    """Continuous Gaussian-like age proximity score, plus safety penalty if too young."""
    if age_months < profile['min_age_months']:
        # Safety guardrail: e.g. honey (<12 mo) or lagundi (<24 mo)
        return -45.0
    if age_months > profile['max_age_months']:
        over = age_months - profile['max_age_months']
        return max(-15.0, 4.0 - over * 0.4)
    pref = profile['preferred_age_months']
    if pref is None:
        return 10.0
    diff = abs(age_months - pref)
    return round(14.0 * math.exp(-(diff ** 2) / (2 * 24.0 ** 2)), 1)


def score_article(article, features, condition_scores, safety_alert=None):
    """
    Score a single article against the child's multi-factor feature vector and
    generate a short, specific reason string explaining why it was ranked.
    """
    profile = _inspect_article_profile(article)
    cat = profile['category']
    age_months = features['age_months']
    age_short = features['age_short']
    tags = profile['tags']

    cond = condition_scores.get(cat) or {'score': 10.0, 'severity': 'general', 'reason': age_short}
    cond_score = cond['score'] * 0.58

    # 1. Age fit
    age_pts = _compute_age_fit(age_months, profile)

    # 2. Active symptom & co-occurrence tag matching
    symptom_pts = 0.0
    matched_cues = []

    f = features['fever']
    if f['count_72h'] > 0:
        latest_temperature = f['latest_temperature']
        if latest_temperature is not None:
            temp = float(latest_temperature.value_celsius)
            if temp >= 39.0 and 'high_fever' in tags:
                symptom_pts += 16.0
                matched_cues.append(f"fever {temp:.1f}°C")
            if f['duration_days'] >= 2 and 'dengue' in tags:
                symptom_pts += 12.0
                matched_cues.append(f"fever {f['duration_days']}d dengue check")
        if 'fever_comfort' in tags:
            symptom_pts += 8.0

    c = features['cough']
    c_ep = c['latest']
    if c_ep and c['count_72h'] > 0:
        if c_ep.wheezing and 'wheezing' in tags:
            symptom_pts += 20.0
            matched_cues.append('wheezing')
        if (c_ep.difficulty_breathing or c_ep.severity == 'severe' or c_ep.duration_days >= 5) and 'breathing_distress' in tags:
            symptom_pts += 18.0
            matched_cues.append(f"cough {c_ep.duration_days}d ({c_ep.severity})")
        if c_ep.severity in ('mild', 'moderate') and 'cough_relief' in tags and age_months >= profile['min_age_months']:
            symptom_pts += 12.0

    cl = features['colds']
    cl_ep = cl['latest']
    if cl_ep and cl['count_72h'] > 0:
        if cl_ep.symptom_type == 'sore throat' and 'sore_throat' in tags:
            symptom_pts += 16.0
            matched_cues.append('sore throat')
        elif cl_ep.symptom_type == 'runny/stuffy nose' and 'nasal_congestion' in tags:
            symptom_pts += 16.0
            matched_cues.append('stuffy nose')
        elif 'viral_cold' in tags:
            symptom_pts += 10.0

    d = features['diarrhea']
    d_ep = d['latest']
    if d_ep and d['count_72h'] > 0:
        if (d_ep.blood_present or d_ep.duration_days >= 3) and 'blood_stool' in tags:
            symptom_pts += 18.0
        if (d_ep.dehydration_signs != 'none' or d_ep.episodes_per_day >= 3) and 'dehydration' in tags:
            symptom_pts += 18.0
            matched_cues.append(f"{d_ep.dehydration_signs} dehydration" if d_ep.dehydration_signs != 'none' else f"{d_ep.episodes_per_day}x/day diarrhea")
        if 'diarrhea_feeding' in tags:
            symptom_pts += 11.0

    # 3. Severity alignment with latest clinical assessment
    active_sev_levels = [
        features[k]['assessment']['level']
        for k in ('fever', 'cough', 'colds', 'diarrhea')
        if features[k]['count_72h'] > 0
        or (k == 'fever' and features[k]['active_red_flags'])
    ]
    max_sev = max(active_sev_levels, key=lambda s: SEVERITY_RANK[s], default='general')
    severity_pts = 0.0
    if max_sev in ('emergency', 'high') and profile['acuity'] == 'emergency_high':
        severity_pts = 15.0
    elif max_sev == 'monitor' and profile['acuity'] == 'monitor':
        severity_pts = 11.0
    elif max_sev == 'general' and profile['acuity'] == 'general':
        severity_pts = 6.0

    # 4. Duration relevance
    max_dur = max(
        [features['fever']['duration_days'] if features['fever']['count_72h'] > 0 else 0]
        + [features[k]['latest'].duration_days for k in ('cough', 'colds', 'diarrhea') if features[k]['latest'] and features[k]['count_72h'] > 0],
        default=0,
    )
    duration_pts = 0.0
    if max_dur >= 3 and profile['long_duration']:
        duration_pts = 12.0
    elif 1 <= max_dur <= 2 and not profile['long_duration'] and cat in ('fever', 'cough', 'colds', 'diarrhea'):
        duration_pts = 6.0

    # 5. Past logs + checklist + quiz assessments
    history_pts = 0.0
    chk = features['checklist']
    if chk['hydration_missed'] and 'hydration_gap' in tags:
        history_pts += 14.0
        matched_cues.append('missed hydration checklist')
    if chk['nutrition_gap'] and 'nutrition_gap' in tags:
        history_pts += 12.0
        matched_cues.append('nutrition checklist gap')
    if chk['sleep_gap'] and 'sleep_gap' in tags:
        history_pts += 12.0
        matched_cues.append('sleep checklist gap')
    recurrence_count = features.get(
        'illness_log_count_14d',
        sum(features[k]['count_14d'] for k in ('fever', 'cough', 'colds', 'diarrhea')),
    )
    if recurrence_count >= 2 and 'recurrent' in tags:
        history_pts += 10.0

    # 6. Fixed safety rule pin on top
    is_safety_pinned = False
    safety_boost = 0.0
    if safety_alert and cat in safety_alert['pinned_topics'] and profile['acuity'] == 'emergency_high':
        is_safety_pinned = True
        safety_boost = 100.0

    total_score = round(
        max(0.0, cond_score + age_pts + symptom_pts + severity_pts + duration_pts + history_pts + safety_boost),
        1,
    )

    # Concise, transparent reason string per article built from child's actual data
    if is_safety_pinned:
        trigger_text = safety_alert['triggers'][0]['detail'] if safety_alert['triggers'] else age_short
        reason = f"Emergency rule: {trigger_text}"
    elif cat in ('fever', 'cough', 'colds', 'diarrhea') and features[cat]['count_72h'] > 0:
        reason = cond['reason']
    elif cat == 'fever' and features['fever']['active_red_flags']:
        reason = cond['reason']
    elif cat in ('fever', 'cough', 'colds', 'diarrhea') and features[cat]['count_14d'] > 0:
        reason = cond['reason']
    elif matched_cues:
        reason = f"{', '.join(matched_cues[:2])}, {age_short}"
    else:
        # Include top active symptom context if another condition is active, else child's baseline state
        active_reasons = [
            condition_scores[k]['reason']
            for k in ('fever', 'cough', 'colds', 'diarrhea')
            if features[k]['count_72h'] > 0
            or (k == 'fever' and features[k]['active_red_flags'])
        ]
        if active_reasons and cat in ('nutrition', 'safety', 'parenting') and cond['score'] <= 24.0:
            reason = f"{active_reasons[0]}; {cat} support"
        else:
            reason = cond['reason']

    enriched = dict(article)
    enriched['score'] = total_score
    enriched['reason'] = reason
    enriched['is_safety_pinned'] = is_safety_pinned
    enriched['score_breakdown'] = {
        'condition': round(cond_score, 1),
        'age_fit': round(age_pts, 1),
        'symptoms': round(symptom_pts, 1),
        'severity': round(severity_pts, 1),
        'duration': round(duration_pts, 1),
        'past_logs': round(history_pts, 1),
        'safety_override': round(safety_boost, 1),
    }
    return enriched


def recommend_for_child(
    child,
    user=None,
    topic='auto',
    session_topic=None,
    limit=6,
    auto_refresh=False,
    exclude_titles=None,
    features=None,
):
    """
    Full recommendation pipeline:
    1. Extract patient feature vector (or reuse precomputed `features`).
    2. Evaluate deterministic clinical safety rules on top.
    3. Score all candidate conditions/topics.
    4. Retrieve Philippine articles and score + rank them.
    5. Return ranked articles with short per-item reasons, safety alert,
       top scored conditions, methodology metadata, and context summary.
    """
    from services.news_service import fetch_news_articles, CURATED_FALLBACK_ARTICLES

    features = features or extract_child_features(child, user=user, session_topic=session_topic)
    safety_alert = evaluate_safety_rules(features)
    condition_scores = score_conditions(features)

    ranked_conditions = sorted(
        condition_scores.values(),
        key=lambda c: c['score'],
        reverse=True,
    )
    top_conditions = ranked_conditions[:3]

    active_ailment_conditions = [
        c for k, c in condition_scores.items()
        if k in ('fever', 'cough', 'colds', 'diarrhea')
        and (
            features[k]['count_72h'] > 0
            or (k == 'fever' and features[k]['active_red_flags'])
        )
    ]
    active_ailment_conditions.sort(key=lambda c: c['score'], reverse=True)
    has_active_ailment = bool(active_ailment_conditions)

    primary_cond = active_ailment_conditions[0] if has_active_ailment else top_conditions[0]
    topic_arg = (topic or 'auto').strip().lower()

    if topic_arg in ('', 'auto'):
        if has_active_ailment:
            effective_topic = primary_cond['key']
        else:
            effective_topic = primary_cond['key']
    elif topic_arg == 'ailment':
        effective_topic = primary_cond['key'] if has_active_ailment else 'fever'
    else:
        effective_topic = topic_arg

    # Gather a rich candidate pool so scoring can re-rank across relevant matches
    if topic_arg in ('', 'auto', 'all'):
        pool = []
        seen = set()
        # Fetch live + curated pool for top conditions (capped cleanly for speed)
        fetch_topics = [c['key'] for c in top_conditions[:2]]
        if 'nutrition' not in fetch_topics:
            fetch_topics.append('nutrition')
        for ft in fetch_topics:
            for item in fetch_news_articles(ft, limit=6, auto_refresh=auto_refresh, exclude_titles=exclude_titles):
                t_norm = (item.get('title') or '').strip().lower()
                if t_norm and t_norm not in seen:
                    seen.add(t_norm)
                    pool.append(item)
        # Also include curated pool of all top & active topics so multi-factor scoring sees full depth
        for cat in ('fever', 'cough', 'colds', 'diarrhea', 'nutrition', 'parenting', 'safety'):
            if cat in CURATED_FALLBACK_ARTICLES:
                for item in CURATED_FALLBACK_ARTICLES[cat]:
                    t_norm = (item.get('title') or '').strip().lower()
                    if t_norm and t_norm not in seen:
                        seen.add(t_norm)
                        pool.append(item)
    elif topic_arg == 'ailment':
        pool = []
        seen = set()
        for ft in ('fever', 'cough', 'colds', 'diarrhea'):
            for item in fetch_news_articles(ft, limit=6, auto_refresh=auto_refresh, exclude_titles=exclude_titles):
                t_norm = (item.get('title') or '').strip().lower()
                if t_norm and t_norm not in seen:
                    seen.add(t_norm)
                    pool.append(item)
            for item in CURATED_FALLBACK_ARTICLES.get(ft, []):
                t_norm = (item.get('title') or '').strip().lower()
                if t_norm and t_norm not in seen:
                    seen.add(t_norm)
                    pool.append(item)
    else:
        pool = fetch_news_articles(effective_topic, limit=12, auto_refresh=auto_refresh, exclude_titles=exclude_titles)
        seen = {(item.get('title') or '').strip().lower() for item in pool}
        for item in CURATED_FALLBACK_ARTICLES.get(effective_topic, []):
            t_norm = (item.get('title') or '').strip().lower()
            if t_norm and t_norm not in seen:
                seen.add(t_norm)
                pool.append(item)

    # Apply exclude_titles filter consistently if caller asked for fresh rotation
    exclude_set = set()
    if exclude_titles:
        if isinstance(exclude_titles, str):
            exclude_set = {t.strip().lower() for t in exclude_titles.split('|||') if t.strip()}
        elif isinstance(exclude_titles, (list, tuple, set)):
            exclude_set = {str(t).strip().lower() for t in exclude_titles if str(t).strip()}

    scored = [
        score_article(item, features, condition_scores, safety_alert=safety_alert)
        for item in pool
    ]

    if exclude_set:
        unseen = [a for a in scored if (a.get('title') or '').strip().lower() not in exclude_set]
        if len(unseen) >= limit:
            scored = unseen

    scored.sort(key=lambda a: (a['is_safety_pinned'], a['score']), reverse=True)
    top_articles = scored[:limit]

    # Build backward-compatible rec_context enriched with scoring details
    if safety_alert:
        badge_icon = 'bi-exclamation-triangle-fill'
        badge_text = safety_alert['triggers'][0]['detail']
        section_title = 'Emergency Safety Priority & Care'
        reason_text = safety_alert['summary']
    elif has_active_ailment:
        badge_icon = {
            'fever': 'bi-thermometer-half',
            'cough': 'bi-lungs-fill',
            'colds': 'bi-snow',
            'diarrhea': 'bi-droplet-half',
        }.get(primary_cond['key'], 'bi-heart-pulse-fill')
        badge_text = f"Top match: {primary_cond['reason']}"
        section_title = 'Personalized Symptom & Care Recommendations'
        reason_text = (
            f"Ranked by {METHODOLOGY_INFO['name']} using {features['child_name']}'s "
            f"symptoms, severity, duration, assessments, and past logs."
        )
    else:
        badge_icon = 'bi-stars'
        badge_text = f"Top match: {primary_cond['reason']}"
        section_title = 'Recommended for You'
        reason_text = (
            f"Ranked by {METHODOLOGY_INFO['name']} using {features['child_name']}'s "
            f"age, checklist & quiz assessments, and past 14-day logs."
        )

    context = {
        'priority': 0 if safety_alert else (1 if has_active_ailment else (2 if features['checklist']['days_logged'] > 0 else 3)),
        'topic': effective_topic,
        'badge_text': badge_text,
        'badge_icon': badge_icon,
        'section_title': section_title,
        'reason': reason_text,
        'has_active_ailment': has_active_ailment,
        'ailment_type': primary_cond['key'] if has_active_ailment else None,
        'safety_alert': safety_alert,
        'top_conditions': top_conditions,
        'methodology': METHODOLOGY_INFO,
    }

    return {
        'context': context,
        'safety_alert': safety_alert,
        'top_conditions': top_conditions,
        'condition_scores': condition_scores,
        'methodology': METHODOLOGY_INFO,
        'articles': top_articles,
        'features_summary': {
            'age_display': features['age_display'],
            'age_short': features['age_short'],
            'checklist_days_logged': features['checklist']['days_logged'],
            'checklist_avg_pct': features['checklist']['avg_completion_pct'],
            'hydration_missed': features['checklist']['hydration_missed'],
            'nutrition_gap': features['checklist']['nutrition_gap'],
        },
    }
