import json
import uuid
from datetime import date, datetime, timedelta

from flask import Blueprint, render_template, request, jsonify, redirect, url_for, flash, session
from flask_login import login_required, current_user
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError

from app import db
from models import (
    COMMON_AILMENT_SYMPTOM_LABELS,
    FEVER_WARNING_FIELDS,
    CommonAilmentLog,
    ClinicRegistration,
    FeverReading,
    HealthChecklist,
    RespiratoryEpisode,
    DiarrheaEpisode,
)
from services.recommendation_engine import (
    SAFETY_GATE_WINDOW_HOURS,
    active_temperature_alerts,
    recommend_for_child,
)
from services.rls_context import (
    common_ailment_rls_role,
    set_common_ailment_rls_context,
)

symptoms_bp = Blueprint('symptoms', __name__)

FEVER_DISCLAIMER = (
    "IMPORTANT DISCLAIMER: This Common Ailments Tracker provides general symptom and temperature "
    "guidance only. It is NOT a substitute for professional medical advice, diagnosis, "
    "or treatment. Contact your child's pediatrician for medical advice. In an emergency, "
    "call emergency services (911 / 112) or go to the nearest emergency room immediately."
)


def _active_child():
    if not current_user.children:
        return None
    active_id = session.get('active_child_id')
    return next((child for child in current_user.children if child.id == active_id), current_user.children[0])


def _to_celsius(value, unit):
    return value if unit == 'C' else (value - 32) * 5 / 9


def _add_warning_sign_reading_if_present(child, form, recorded_at):
    warning_signs = {
        field: field in form
        for field, _ in FEVER_WARNING_FIELDS
    }
    if not any(warning_signs.values()):
        return

    db.session.add(FeverReading(
        child_id=child.id,
        value=None,
        unit=None,
        value_celsius=None,
        recorded_at=recorded_at,
        **warning_signs,
    ))


def _reading_guidance(child, readings, now=None):
    now = now or datetime.utcnow()
    latest = readings[0] if readings else None
    if not latest:
        return {
            'severity': 'general',
            'title': 'No temperature readings yet',
            'message': 'Log a reading to receive age-aware monitoring guidance.',
            'actions': [],
        }

    safety_cutoff = now - timedelta(hours=SAFETY_GATE_WINDOW_HOURS)
    active_warning_readings = [
        reading for reading in readings
        if reading.recorded_at >= safety_cutoff
        and any(getattr(reading, field, False) for field, _ in FEVER_WARNING_FIELDS)
    ]
    red_flag_labels = list(dict.fromkeys(
        label
        for reading in active_warning_readings
        for field, label in FEVER_WARNING_FIELDS
        if getattr(reading, field, False)
    ))
    temperature_readings = [reading for reading in readings if reading.value_celsius is not None]
    latest_temperature = temperature_readings[0] if temperature_readings else None
    active_temp_alerts = active_temperature_alerts(child.age_months, temperature_readings, now)
    recent_cutoff = now - timedelta(hours=24)
    recent_fever_count = sum(
        r.value_celsius >= 38
        for r in temperature_readings
        if r.recorded_at >= recent_cutoff
    )
    if red_flag_labels:
        joined_flags = ', '.join(red_flag_labels)
        return {
            'severity': 'emergency',
            'title': 'Emergency warning signs reported',
            'message': f'Do not wait. Warning signs reported ({joined_flags}) require immediate emergency medical assessment.',
            'actions': [
                'Call emergency services (911 / 112) or go to the nearest Emergency Room immediately',
                'Do not wait to finish logging before seeking urgent care',
                'If a seizure is occurring, place your child gently on their side, clear nearby hard objects, and do not put anything in their mouth',
                'Keep your child supervised and share these logged signs with the clinician',
            ],
        }

    if active_temp_alerts:
        return {
            'severity': 'emergency',
            'title': 'Emergency temperature reading',
            'message': (
                'Do not wait. A recent emergency temperature reading '
                f"({active_temp_alerts[0]}) needs immediate medical assessment."
            ),
            'actions': [
                'Call emergency services (911 / 112)',
                'Go to the nearest Emergency Room',
                'Keep your child supervised and note when the temperature was taken',
            ],
        }

    if latest_temperature is None or latest_temperature.recorded_at < safety_cutoff:
        return {
            'severity': 'general',
            'title': 'No recent temperature reading',
            'message': 'There is no temperature reading in the last 72 hours. Older or blank readings are not a normal-temperature assessment.',
            'actions': ['Record a temperature when available', 'Contact a clinician if your child seems unwell'],
        }

    temp = latest_temperature.value_celsius
    if temp >= 39 or recent_fever_count >= 3:
        return {
            'severity': 'high',
            'title': 'High priority fever',
            'message': 'This temperature or repeated fever readings need prompt medical advice, especially if your child appears unwell.',
            'actions': ['Contact your pediatrician or clinic today', 'Offer age-appropriate fluids and keep your child comfortable', 'Record readings and watch for worsening symptoms', 'Seek emergency care for seizure, difficulty breathing, blue colour, or unusual unresponsiveness'],
        }
    if temp >= 38:
        return {
            'severity': 'monitor',
            'title': 'Monitor this fever',
            'message': 'A temperature of 38°C or higher is a fever. Continue monitoring and consider contacting your child’s clinician if it persists or your child seems unwell.',
            'actions': ['Recheck the temperature in a few hours', 'Offer fluids and rest', 'Use medicines only as directed by your child’s clinician', 'Seek urgent help if breathing difficulty, seizure, or severe lethargy develops'],
        }
    return {
        'severity': 'general',
        'title': 'Temperature is below the fever threshold',
        'message': 'Continue observing your child and log another reading if they seem unwell.',
        'actions': ['Keep your child comfortable', 'Continue normal fluids', 'Contact a clinician if other concerning symptoms appear'],
    }


def _respiratory_guidance(episode):
    if episode.difficulty_breathing:
        return {'severity': 'emergency', 'title': 'Emergency breathing warning', 'message': 'Difficulty breathing needs immediate medical assessment. Do not wait for symptoms to improve.', 'actions': ['Call emergency services (911 / 112)', 'Go to the nearest Emergency Room', 'Keep your child upright and supervised', 'Seek immediate help for blue lips, pauses in breathing, or unusual unresponsiveness']}
    if episode.wheezing or episode.severity == 'severe' or episode.duration_days >= 7:
        return {'severity': 'high', 'title': 'High priority cough/cold symptoms', 'message': 'Wheezing, severe symptoms, or symptoms lasting 7 days or more need prompt medical advice.', 'actions': ['Contact your pediatrician or clinic today', 'Offer fluids and keep your child comfortable', 'Monitor breathing and record worsening symptoms', 'Seek emergency care if breathing becomes difficult']}
    if episode.fever_present or episode.severity == 'moderate' or episode.duration_days >= 3:
        return {'severity': 'monitor', 'title': 'Monitor cough/cold symptoms', 'message': 'Continue close monitoring and contact a clinician if symptoms worsen, fever persists, or your child is not drinking normally.', 'actions': ['Offer fluids and rest', 'Recheck temperature if your child feels hot', 'Avoid smoke and other irritants', 'Seek urgent help if wheezing or breathing difficulty develops']}
    return {'severity': 'general', 'title': 'General cough/cold care', 'message': 'Mild, short-lived symptoms without breathing concerns can usually be monitored at home.', 'actions': ['Offer fluids and rest', 'Use age-appropriate comfort measures', 'Contact a clinician if symptoms worsen or last longer than expected']}


def _diarrhea_guidance(episode):
    if episode.blood_present or episode.dehydration_signs == 'severe':
        return {'severity': 'emergency', 'title': 'Emergency diarrhea warning', 'message': 'Blood in stool or severe dehydration signs need immediate medical assessment.', 'actions': ['Call emergency services (911 / 112) or go to the nearest Emergency Room', 'Do not wait for the diarrhea to stop', 'Offer oral rehydration solution if your child is alert and able to drink', 'Seek immediate help for unusual sleepiness, inability to drink, or very little urine']}
    if episode.dehydration_signs == 'moderate' or episode.episodes_per_day >= 6 or episode.duration_days >= 3:
        return {'severity': 'high', 'title': 'High priority diarrhea symptoms', 'message': 'Frequent diarrhea, dehydration signs, or symptoms lasting 3 days or more need prompt medical advice.', 'actions': ['Contact your pediatrician or clinic today', 'Give frequent small sips of oral rehydration solution', 'Track wet diapers or urination and stool frequency', 'Seek emergency care if blood or severe dehydration develops']}
    if episode.dehydration_signs == 'mild' or episode.episodes_per_day >= 3 or episode.duration_days >= 2:
        return {'severity': 'monitor', 'title': 'Monitor diarrhea symptoms', 'message': 'Continue hydration monitoring and contact a clinician if symptoms increase, persist, or your child drinks or urinates less.', 'actions': ['Offer frequent fluids or oral rehydration solution', 'Continue age-appropriate feeding', 'Track stool frequency and urination', 'Seek urgent help for worsening dehydration']}
    return {'severity': 'general', 'title': 'General diarrhea care', 'message': 'A short episode without blood or dehydration signs can be monitored while maintaining fluids.', 'actions': ['Offer frequent fluids', 'Continue normal feeding as tolerated', 'Watch for dehydration, blood, or increasing frequency']}


def _parse_recorded_at(form):
    value = form.get('recorded_at', '').strip()
    return datetime.fromisoformat(value) if value else datetime.utcnow()


def _parse_common_ailment_submission(form):
    symptoms = set(form.getlist('symptoms'))
    if not symptoms or symptoms - COMMON_AILMENT_SYMPTOM_LABELS.keys():
        raise ValueError('Select at least one valid symptom.')

    severity = form.get('severity', '')
    duration_days = int(form.get('duration_days', ''))
    if severity not in ('mild', 'moderate', 'severe') or not 1 <= duration_days <= 365:
        raise ValueError('Enter valid severity and duration.')

    dehydration_signs = form.get('dehydration_signs', 'none')
    if dehydration_signs not in ('none', 'mild', 'moderate', 'severe'):
        raise ValueError('Select a valid dehydration assessment.')
    if dehydration_signs != 'none' or 'blood_in_stool' in symptoms:
        symptoms.add('diarrhea')

    episodes_raw = form.get('diarrhea_episodes_per_day', '').strip()
    episodes_per_day = int(episodes_raw) if episodes_raw else None
    consistency = form.get('diarrhea_consistency', '').strip() or None
    if 'diarrhea' in symptoms and episodes_per_day is not None:
        if not 1 <= episodes_per_day <= 100:
            raise ValueError('Enter a valid diarrhea frequency.')
    if consistency not in (None, 'loose', 'watery'):
        raise ValueError('Select a valid stool consistency.')

    raw_value = form.get('value', '').strip()
    if raw_value:
        value = float(raw_value)
        unit = form.get('unit', 'C').upper()
        if unit not in ('C', 'F'):
            raise ValueError('Select a valid temperature unit.')
        value_celsius = _to_celsius(value, unit)
        if not 30 <= value_celsius <= 45:
            raise ValueError('Enter a valid temperature.')
    else:
        value = unit = value_celsius = None

    token = str(uuid.UUID(form.get('submission_token', '').strip()))
    return {
        'submission_token': token,
        'symptoms': sorted(symptoms),
        'severity': severity,
        'duration_days': duration_days,
        'value': value,
        'unit': unit,
        'value_celsius': value_celsius,
        'diarrhea_episodes_per_day': episodes_per_day,
        'diarrhea_consistency': consistency,
        'dehydration_signs': dehydration_signs,
        'recorded_at': _parse_recorded_at(form),
    }


def _common_ailment_guidance(log, child, scored_recs, active_logs, now):
    def finish(guidance):
        if log.severity != 'severe':
            return guidance

        guidance = dict(guidance)
        guidance['actions'] = list(guidance.get('actions') or [])
        severity_rank = {'general': 0, 'monitor': 1, 'high': 2, 'emergency': 3}
        if severity_rank.get(guidance.get('severity'), 0) < severity_rank['high']:
            guidance['severity'] = 'high'
            guidance['title'] = f"High priority: {guidance.get('title', 'symptom concern')}"
            same_day_action = (
                'Contact a clinic today because you assessed the symptoms as severe.'
            )
            if same_day_action not in guidance['actions']:
                guidance['actions'].insert(0, same_day_action)
            guidance['seek_care'] = (
                'Contact a clinic today for advice about symptoms assessed as severe.'
            )
        guidance['review_note'] = (
            'The use of parent-assessed severe symptoms to raise urgency is pending '
            'pediatrician review.'
        )
        return guidance

    safety_alert = scored_recs.get('safety_alert')
    if safety_alert:
        return finish({
            'severity': 'emergency',
            'title': safety_alert['title'],
            'message': safety_alert['summary'],
            'actions': safety_alert['actions'],
            'seek_care': 'Seek emergency medical care now; do not wait for this guide.',
            'review_note': None,
        })

    active_swollen_tummy = any(
        entry.has_symptom('hard_swollen_tummy') for entry in active_logs
    )
    if active_swollen_tummy:
        return finish({
            'severity': 'high',
            'title': 'A swollen or hard tummy needs urgent assessment',
            'message': (
                'NHS Healthier Together lists a swollen tummy as needing urgent help. '
                'Gas or trapped wind is a separate parent-reported symptom and does not '
                'trigger this warning by itself.'
            ),
            'actions': [
                'Contact an urgent pediatric service or clinic now for advice',
                'Seek emergency help if your child becomes severely unwell',
            ],
            'seek_care': 'Seek urgent medical help now for a hard or swollen tummy.',
            'review_note': 'This triage interpretation is pending pediatrician review.',
        })

    active_febrile_cry = (
        child.age_months < 60
        and any(entry.has_symptom('continuous_crying') for entry in active_logs)
        and any(entry.fever_present for entry in active_logs)
    )
    if active_febrile_cry:
        return finish({
            'severity': 'high',
            'title': 'Continuous crying with fever needs urgent assessment',
            'message': (
                'NICE NG143 identifies a weak, high-pitched, or continuous cry as a '
                'high-risk sign in children with fever. This applies here only because '
                'fever was reported for a child under 5.'
            ),
            'actions': [
                'Seek urgent professional medical assessment now',
                'Do not wait for a temperature reading or for this guide to update',
            ],
            'seek_care': 'Contact an urgent pediatric service now.',
            'review_note': 'This rule is pending pediatrician review.',
        })

    if any(entry.has_symptom('continuous_crying') for entry in active_logs):
        return finish({
            'severity': 'monitor',
            'title': 'Crying concern recorded for clinician review',
            'message': (
                'The NICE continuous-cry rule is limited here to feverish children under '
                '5. Other nonstop crying is not automatically classified by that rule.'
            ),
            'actions': [
                'Contact your pediatrician if the crying persists or worries you',
                'Seek urgent help if another emergency warning sign appears',
            ],
            'seek_care': 'Discuss persistent or concerning crying with a pediatrician.',
            'review_note': 'Other crying presentations are flagged for pediatrician review.',
        })

    guidance_options = []
    if log.value_celsius is not None or log.has_symptom('fever'):
        guidance_options.append(_reading_guidance(child, [log], now=now))
    if any(log.has_symptom(key) for key in (
        'cough', 'runny_stuffy_nose', 'sore_throat', 'difficulty_breathing', 'wheezing',
    )):
        guidance_options.append(_respiratory_guidance(log))
    if log.has_symptom('diarrhea') or log.blood_present or log.dehydration_signs != 'none':
        guidance_options.append(_diarrhea_guidance(log))

    severity_rank = {'general': 0, 'monitor': 1, 'high': 2, 'emergency': 3}
    if guidance_options:
        result = max(
            guidance_options,
            key=lambda guidance: severity_rank.get(guidance['severity'], 0),
        )
        if log.has_symptom('fever') and log.value_celsius is None:
            result = dict(result)
            result['message'] = (
                'Fever was reported, but no temperature was entered. A blank reading '
                'is not treated as normal. ' + result['message']
            )
        result['seek_care'] = (
            'Contact a clinician promptly if symptoms worsen, persist, or you are worried.'
            if result['severity'] in ('general', 'monitor')
            else 'Follow the urgent care steps above.'
        )
        result['review_note'] = None
        return finish(result)

    selected = ', '.join(log.symptom_labels)
    return finish({
        'severity': 'monitor' if log.severity == 'moderate' else 'general',
        'title': 'Guidance for the symptoms you selected',
        'message': (
            f'Reported: {selected}; {log.duration_days} day(s), '
            f'{log.severity} parent-reported severity. This is a guide, not a diagnosis.'
        ),
        'actions': [
            'Keep your child comfortable and offer age-appropriate fluids and normal feeding as tolerated',
            'Watch for worsening symptoms or any emergency warning sign',
        ],
        'seek_care': 'Contact a clinician if symptoms worsen, persist, or you are worried.',
        'review_note': None,
    })


@symptoms_bp.route('/fever-tracker', methods=['GET', 'POST'])
@login_required
def fever_tracker():
    child = _active_child()
    if not child:
        return redirect(url_for('children.create_child'))
    set_common_ailment_rls_context(user_id=current_user.id)

    tab = request.args.get('tab', 'fever')
    if tab not in ('fever', 'cough', 'colds', 'diarrhea'):
        tab = 'fever'

    if request.method == 'POST':
        form_type = request.form.get('_form_type', 'fever')

        if form_type == 'common_ailment':
            try:
                submission = _parse_common_ailment_submission(request.form)
            except (TypeError, ValueError):
                flash('Enter valid symptoms, duration, severity, and temperature details.', 'error')
                return redirect(url_for('symptoms.fever_tracker'))

            with common_ailment_rls_role():
                existing = CommonAilmentLog.query.filter_by(
                    child_id=child.id,
                    submission_token=submission['submission_token'],
                ).first()
            if existing:
                flash('This symptom submission was already saved.', 'info')
                return redirect(url_for('symptoms.fever_tracker'))

            log = CommonAilmentLog(
                child_id=child.id,
                user_id=current_user.id,
                **submission,
            )
            try:
                with common_ailment_rls_role():
                    db.session.add(log)
                    db.session.commit()
            except IntegrityError:
                db.session.rollback()
                set_common_ailment_rls_context(user_id=current_user.id)
                with common_ailment_rls_role():
                    existing = CommonAilmentLog.query.filter_by(
                        child_id=child.id,
                        submission_token=submission['submission_token'],
                    ).first()
                if not existing:
                    raise
                log = existing
                flash('This symptom submission was already saved.', 'info')
            else:
                flash('Symptom report saved.', 'success')
            return redirect(url_for('symptoms.fever_tracker'))

        elif form_type == 'fever':
            try:
                warning_signs = {
                    field: field in request.form
                    for field, _ in FEVER_WARNING_FIELDS
                }
                raw_value = request.form.get('value', '').strip()
                if raw_value:
                    value = float(raw_value)
                    unit = request.form.get('unit', 'C').upper()
                    if unit not in ('C', 'F'):
                        raise ValueError
                    celsius = _to_celsius(value, unit)
                    if not 30 <= celsius <= 45:
                        raise ValueError
                elif any(warning_signs.values()):
                    value = unit = celsius = None
                else:
                    raise ValueError
                recorded_at = datetime.fromisoformat(request.form.get('recorded_at', '').strip()) if request.form.get('recorded_at') else datetime.utcnow()
            except (TypeError, ValueError):
                flash('Enter a valid temperature, or select at least one emergency warning sign.', 'error')
                return redirect(url_for('symptoms.fever_tracker', tab='fever'))
            reading = FeverReading(
                child_id=child.id,
                value=value,
                unit=unit,
                value_celsius=celsius,
                method=request.form.get('method', '').strip() or None,
                **warning_signs,
                recorded_at=recorded_at,
            )
            db.session.add(reading)
            db.session.commit()
            flash(
                'Warning signs saved without a temperature.' if value is None else 'Temperature reading saved.',
                'success',
            )
            return redirect(url_for('symptoms.fever_tracker', tab='fever'))

        elif form_type == 'cough':
            # Handles both Cough and Colds tabs (shared backend type)
            try:
                # Cough tab sends a hidden symptom_type='cough'; Colds tab sends a select
                symptom_type = request.form.get('symptom_type', 'cough')
                severity = request.form['severity']
                duration_days = int(request.form['duration_days'])
                if symptom_type not in ('cough', 'runny/stuffy nose', 'sore throat', 'other'):
                    raise ValueError
                if severity not in ('mild', 'moderate', 'severe') or duration_days < 1 or duration_days > 365:
                    raise ValueError
                recorded_at = _parse_recorded_at(request.form)
            except (KeyError, TypeError, ValueError):
                flash('Enter valid details.', 'error')
                redirect_tab = 'cough' if request.form.get('symptom_type', 'cough') == 'cough' else 'colds'
                return redirect(url_for('symptoms.fever_tracker', tab=redirect_tab))
            episode = RespiratoryEpisode(
                child_id=child.id, symptom_type=symptom_type, severity=severity,
                duration_days=duration_days, fever_present='fever_present' in request.form,
                wheezing='wheezing' in request.form,
                difficulty_breathing='difficulty_breathing' in request.form,
                recorded_at=recorded_at,
            )
            db.session.add(episode)
            _add_warning_sign_reading_if_present(child, request.form, recorded_at)
            db.session.commit()
            redirect_tab = 'cough' if symptom_type == 'cough' else 'colds'
            flash('Episode saved.', 'success')
            return redirect(url_for('symptoms.fever_tracker', tab=redirect_tab))

        elif form_type == 'diarrhea':
            try:
                episodes_per_day = int(request.form['episodes_per_day'])
                consistency = request.form['consistency']
                dehydration_signs = request.form['dehydration_signs']
                duration_days = int(request.form['duration_days'])
                if episodes_per_day < 1 or episodes_per_day > 100 or duration_days < 1 or duration_days > 365:
                    raise ValueError
                if consistency not in ('loose', 'watery') or dehydration_signs not in ('none', 'mild', 'moderate', 'severe'):
                    raise ValueError
                recorded_at = _parse_recorded_at(request.form)
            except (KeyError, TypeError, ValueError):
                flash('Enter valid diarrhea details.', 'error')
                return redirect(url_for('symptoms.fever_tracker', tab='diarrhea'))
            episode = DiarrheaEpisode(
                child_id=child.id, episodes_per_day=episodes_per_day,
                consistency=consistency, blood_present='blood_present' in request.form,
                dehydration_signs=dehydration_signs, duration_days=duration_days,
                recorded_at=recorded_at,
            )
            db.session.add(episode)
            _add_warning_sign_reading_if_present(child, request.form, recorded_at)
            db.session.commit()
            flash('Diarrhea episode saved.', 'success')
            return redirect(url_for('symptoms.fever_tracker', tab='diarrhea'))

    readings = FeverReading.query.filter_by(child_id=child.id).order_by(FeverReading.recorded_at.desc(), FeverReading.id.desc()).limit(30).all()
    resp_episodes = RespiratoryEpisode.query.filter_by(child_id=child.id).order_by(RespiratoryEpisode.recorded_at.desc(), RespiratoryEpisode.id.desc()).limit(30).all()
    diarr_episodes = DiarrheaEpisode.query.filter_by(child_id=child.id).order_by(DiarrheaEpisode.recorded_at.desc(), DiarrheaEpisode.id.desc()).limit(30).all()

    with common_ailment_rls_role():
        common_ailment_logs = CommonAilmentLog.query.filter_by(
            child_id=child.id
        ).order_by(
            CommonAilmentLog.recorded_at.desc(),
            CommonAilmentLog.id.desc(),
        ).limit(30).all()
    guidance_now = datetime.utcnow()
    with common_ailment_rls_role():
        active_common_ailment_logs = CommonAilmentLog.query.filter(
            CommonAilmentLog.child_id == child.id,
            CommonAilmentLog.recorded_at
            >= guidance_now - timedelta(hours=SAFETY_GATE_WINDOW_HOURS),
        ).order_by(
            CommonAilmentLog.recorded_at.desc(),
            CommonAilmentLog.id.desc(),
        ).all()
    active_fever_readings = FeverReading.query.filter(
        FeverReading.child_id == child.id,
        FeverReading.recorded_at
        >= guidance_now - timedelta(hours=SAFETY_GATE_WINDOW_HOURS),
    ).order_by(
        FeverReading.recorded_at.desc(),
        FeverReading.id.desc(),
    ).all()
    guidance_readings = {
        reading.id: reading for reading in readings + active_fever_readings
    }.values()
    guidance_readings = sorted(
        guidance_readings,
        key=lambda reading: (reading.recorded_at, reading.id),
        reverse=True,
    )
    latest_common_log = common_ailment_logs[0] if common_ailment_logs else None
    scored_recs = recommend_for_child(
        child,
        user=current_user,
        topic='auto',
        session_topic=session.get('last_module_topic'),
        limit=3,
    )
    if latest_common_log:
        guidance = _common_ailment_guidance(
            latest_common_log,
            child,
            scored_recs,
            active_common_ailment_logs,
            guidance_now,
        )
    elif tab == 'diarrhea' and diarr_episodes:
        guidance = _diarrhea_guidance(diarr_episodes[0])
    elif tab in ('cough', 'colds') and resp_episodes:
        guidance = _respiratory_guidance(resp_episodes[0])
    elif guidance_readings:
        guidance = _reading_guidance(
            child, guidance_readings, now=guidance_now
        )
    elif resp_episodes:
        guidance = _respiratory_guidance(resp_episodes[0])
    elif diarr_episodes:
        guidance = _diarrhea_guidance(diarr_episodes[0])
    else:
        guidance = None
    registration = ClinicRegistration.query.filter(
        ClinicRegistration.user_id == current_user.id,
        or_(
            ClinicRegistration.child_id == child.id,
            ClinicRegistration.child_id.is_(None),
        ),
    ).order_by(
        ClinicRegistration.registered_at.desc(),
        ClinicRegistration.id.desc(),
    ).first()
    clinic_contact_url = (
        url_for('clinics.clinic_detail', clinic_id=registration.clinic_id)
        if registration
        else url_for('clinics.clinic_locator')
    )
    history_entries = [
        {
            'recorded_at': log.recorded_at,
            'summary': ', '.join(log.symptom_labels),
            'details': (
                f'{log.duration_days} day(s) · {log.severity} · '
                f'{log.display_value if log.value is not None else "No temperature recorded"}'
            ),
        }
        for log in common_ailment_logs
    ]
    history_entries.extend(
        {
            'recorded_at': episode.recorded_at,
            'summary': episode.symptom_type.title(),
            'details': f'{episode.duration_days} day(s) · {episode.severity}',
        }
        for episode in resp_episodes
    )
    history_entries.extend(
        {
            'recorded_at': episode.recorded_at,
            'summary': 'Diarrhea',
            'details': (
                f'{episode.duration_days} day(s) · {episode.episodes_per_day}/day · '
                f'{episode.dehydration_signs} dehydration'
            ),
        }
        for episode in diarr_episodes
    )
    history_entries.extend(
        {
            'recorded_at': reading.recorded_at,
            'summary': reading.display_value,
            'details': ', '.join(
                label for field, label in FEVER_WARNING_FIELDS
                if getattr(reading, field, False)
            ) or 'No emergency warning signs recorded',
        }
        for reading in readings
    )
    history_entries.sort(key=lambda entry: entry['recorded_at'], reverse=True)
    has_tracker_history = bool(history_entries)

    return render_template(
        'symptoms/fever_tracker.html',
        active_child=child,
        active_tab=tab,
        readings=readings,
        resp_episodes=resp_episodes,
        diarr_episodes=diarr_episodes,
        common_ailment_logs=common_ailment_logs,
        latest_common_log=latest_common_log,
        guidance=guidance,
        history_entries=history_entries[:30],
        has_tracker_history=has_tracker_history,
        scored_recs=scored_recs,
        clinic_contact_url=clinic_contact_url,
        submission_token=str(uuid.uuid4()),
        disclaimer=FEVER_DISCLAIMER,
        page_title='Common Ailments Tracker',
    )


@symptoms_bp.route('/api/fever/readings', methods=['GET', 'POST'])
@login_required
def fever_readings_api():
    child = _active_child()
    if not child:
        return jsonify({'error': 'No active child.'}), 400
    if request.method == 'GET':
        readings = FeverReading.query.filter_by(child_id=child.id).order_by(FeverReading.recorded_at.desc()).limit(30).all()
        return jsonify({'readings': [{
            'id': r.id, 'value': r.value, 'unit': r.unit, 'method': r.method,
            'non_blanching_rash': bool(r.non_blanching_rash),
            'bulging_soft_spot': bool(r.bulging_soft_spot),
            'neck_stiffness': bool(r.neck_stiffness),
            'seizure': bool(r.seizure),
            'recorded_at': r.recorded_at.isoformat(),
        } for r in readings]})
    data = request.get_json(silent=True) or {}
    warning_signs = {}
    try:
        for field, _ in FEVER_WARNING_FIELDS:
            flag_value = data.get(field, False)
            if not isinstance(flag_value, bool):
                raise ValueError
            warning_signs[field] = flag_value
        raw_value = data.get('value')
        has_temperature = raw_value not in (None, '')
        if has_temperature:
            value = float(raw_value)
            raw_unit = data.get('unit', 'C')
            if not isinstance(raw_unit, str):
                raise ValueError
            unit = raw_unit.upper()
            celsius = _to_celsius(value, unit)
            if unit not in ('C', 'F') or not 30 <= celsius <= 45:
                raise ValueError
        elif any(warning_signs.values()):
            value = unit = celsius = None
        else:
            raise ValueError
    except (KeyError, TypeError, ValueError):
        return jsonify({'error': 'Enter a valid temperature or at least one emergency warning sign.'}), 400
    reading = FeverReading(
        child_id=child.id,
        value=value,
        unit=unit,
        value_celsius=celsius,
        method=data.get('method'),
        **warning_signs,
    )
    db.session.add(reading)
    db.session.commit()
    return jsonify({'ok': True, 'id': reading.id}), 201


@symptoms_bp.route('/cough-cold-tracker', methods=['GET', 'POST'])
@login_required
def cough_cold_tracker():
    # Merged into the Common Ailments Tracker – redirect to the Cough tab.
    return redirect(url_for('symptoms.fever_tracker', tab='cough'))


@symptoms_bp.route('/diarrhea-tracker', methods=['GET', 'POST'])
@login_required
def diarrhea_tracker():
    # Merged into the Common Ailments Tracker – redirect to the Diarrhea tab.
    return redirect(url_for('symptoms.fever_tracker', tab='diarrhea'))


# Dietary and health checklist remains available under the symptoms blueprint for compatibility.
_ALL_BRACKETS = ['0–12 months', '1–2 years', '2–3 years', '3–4 years', '4–5 years']
CHECKLIST_ITEMS = {
    'dietary': {'title': 'Dietary Monitoring', 'icon': 'bi-egg-fried', 'color': '#f97316', 'items': [
        {'key': 'breast_formula', 'label': 'Fed breast milk or formula regularly today', 'ages': ['0–12 months']},
        {'key': 'solids_intro', 'label': 'Soft solids / purees introduced (6+ months)', 'ages': ['0–12 months']},
        {'key': 'breakfast', 'label': 'Had a proper breakfast', 'ages': ['1–2 years', '2–3 years', '3–4 years', '4–5 years']},
        {'key': 'lunch', 'label': 'Had a proper lunch', 'ages': _ALL_BRACKETS},
        {'key': 'dinner', 'label': 'Had a proper dinner', 'ages': _ALL_BRACKETS},
        {'key': 'healthy_snack', 'label': 'Had a healthy snack (fruit / veg / nut butter)', 'ages': ['1–2 years', '2–3 years', '3–4 years', '4–5 years']},
        {'key': 'fruit_veg', 'label': 'Ate at least one fruit or vegetable', 'ages': _ALL_BRACKETS},
        {'key': 'protein', 'label': 'Had protein (meat / fish / eggs / beans)', 'ages': _ALL_BRACKETS},
        {'key': 'dairy', 'label': 'Had dairy (milk / yogurt / cheese)', 'ages': ['1–2 years', '2–3 years', '3–4 years', '4–5 years']},
        {'key': 'grains', 'label': 'Had grains (rice / bread / oats)', 'ages': _ALL_BRACKETS},
        {'key': 'water', 'label': 'Drank enough water / fluids today', 'ages': _ALL_BRACKETS},
        {'key': 'no_sugary', 'label': 'Avoided sugary drinks and junk food', 'ages': ['1–2 years', '2–3 years', '3–4 years', '4–5 years']},
    ]},
    'health': {'title': 'Health Monitoring', 'icon': 'bi-heart-pulse-fill', 'color': '#ef4444', 'items': [
        {'key': 'sleep_ok', 'label': 'Got adequate sleep last night', 'ages': _ALL_BRACKETS},
        {'key': 'tummy_time', 'label': 'Had supervised tummy time (≥ 3 min)', 'ages': ['0–12 months']},
        {'key': 'active_play', 'label': 'Had active play / physical activity today', 'ages': ['1–2 years', '2–3 years', '3–4 years', '4–5 years']},
        {'key': 'bath', 'label': 'Bathed and cleaned properly', 'ages': _ALL_BRACKETS},
        {'key': 'teeth', 'label': 'Brushed teeth (morning & night)', 'ages': ['1–2 years', '2–3 years', '3–4 years', '4–5 years']},
        {'key': 'vitamins', 'label': 'Took vitamins / supplements (if prescribed)', 'ages': _ALL_BRACKETS},
        {'key': 'no_fever', 'label': 'No fever or signs of illness observed', 'ages': _ALL_BRACKETS},
        {'key': 'mood_ok', 'label': 'Good mood / normal behavior today', 'ages': _ALL_BRACKETS},
        {'key': 'bowel_ok', 'label': 'Normal bowel movement / urination', 'ages': _ALL_BRACKETS},
        {'key': 'weight_check', 'label': 'Weight / growth checked this week', 'ages': _ALL_BRACKETS},
    ]},
}
SLEEP_GUIDE = {'0–12 months': '14–17 hours (newborns) / 12–16 hours (6–12 months)', '1–2 years': '11–14 hours (including naps)', '2–3 years': '11–14 hours (including naps)', '3–4 years': '10–13 hours', '4–5 years': '10–13 hours'}


def _filter_items_for_age(bracket):
    return {key: {**category, 'items': [item for item in category['items'] if bracket in item['ages']]} for key, category in CHECKLIST_ITEMS.items() if any(bracket in item['ages'] for item in category['items'])}


@symptoms_bp.route('/health-checklist', methods=['GET', 'POST'])
@login_required
def health_checklist():
    child = _active_child()
    if not child:
        return redirect(url_for('children.create_child'))
    today = date.today()
    categories = _filter_items_for_age(child.age_bracket)
    record = HealthChecklist.query.filter_by(child_id=child.id, date=today).first()
    if request.method == 'POST':
        if record is None:
            record = HealthChecklist(child_id=child.id, date=today)
            db.session.add(record)
        record.checked_items = json.dumps(request.form.getlist('items'))
        record.notes = request.form.get('notes', '').strip() or None
        db.session.commit()
        flash('Checklist saved successfully!', 'success')
        return redirect(url_for('symptoms.health_checklist'))
    checked_today = record.get_checked() if record else []
    total_items = sum(len(category['items']) for category in categories.values())
    item_labels = {item['key']: item['label'] for category in CHECKLIST_ITEMS.values() for item in category['items']}
    history = []
    for rec in HealthChecklist.query.filter_by(child_id=child.id).order_by(HealthChecklist.date.desc()).all():
        checked = rec.get_checked()
        history.append({'id': rec.id, 'date': rec.date, 'date_str': rec.date.strftime('%B %d, %Y'), 'day_str': rec.date.strftime('%A'), 'checked': checked, 'labels': [item_labels.get(key, key) for key in checked], 'count': len(checked), 'total': total_items, 'pct': round(len(checked) / total_items * 100) if total_items else 0, 'notes': rec.notes or '', 'is_today': rec.date == today})
    return render_template('symptoms/health_checklist.html', active_child=child, all_children=current_user.children, categories=categories, checked_today=checked_today, notes_today=record.notes if record else '', today=today, total_items=total_items, checked_count=len(checked_today), sleep_guide=SLEEP_GUIDE.get(child.age_bracket, ''), history=history, page_title='Dietary & Health Checklist')
