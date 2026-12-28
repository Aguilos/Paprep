from datetime import date
from flask import (Blueprint, render_template, request, redirect,
                   url_for, flash, session, jsonify)
from flask_login import login_required, current_user
from app import db
from models import ChildProfile, HealthChecklist, FeverReading, RespiratoryEpisode, DiarrheaEpisode, CommonAilmentLog, ClinicRegistration, NotificationRead, Newsletter
from services.rls_context import (
    common_ailment_rls_role,
    set_common_ailment_rls_context,
)

children_bp = Blueprint('children', __name__, url_prefix='/children')

PROFILE_COLORS = [
    '#4E97D9', '#5CAD5C', '#FF8C42', '#9B59B6',
    '#E74C3C', '#1ABC9C', '#F39C12', '#3498DB',
]


@children_bp.route('/create', methods=['GET', 'POST'])
@login_required
def create_child():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        dob_str = request.form.get('date_of_birth', '')
        gender = request.form.get('gender', '').strip()
        profile_color = request.form.get('profile_color', '#4E97D9')

        errors = []
        if not name:
            errors.append('Child\'s name is required.')
        if not dob_str:
            errors.append('Date of birth is required.')

        dob = None
        if dob_str:
            try:
                dob = date.fromisoformat(dob_str)
                if dob > date.today():
                    errors.append('Date of birth cannot be in the future.')
                age_months = (
                    (date.today().year - dob.year) * 12
                    + (date.today().month - dob.month)
                )
                if age_months > 252:
                    errors.append('PaPrep supports children aged 0–21 years.')
            except ValueError:
                errors.append('Invalid date format.')

        if profile_color not in PROFILE_COLORS:
            profile_color = '#4E97D9'

        if errors:
            for e in errors:
                flash(e, 'error')
            return render_template('dashboard/create_child.html',
                                   profile_colors=PROFILE_COLORS,
                                   form_data=request.form)

        child = ChildProfile(
            user_id=current_user.id,
            name=name,
            date_of_birth=dob,
            gender=gender,
            profile_color=profile_color,
        )
        db.session.add(child)
        db.session.commit()

        session['active_child_id'] = child.id
        flash(f'{name}\'s profile has been created! Welcome to PaPrep!', 'success')
        return redirect(url_for('main.dashboard'))

    return render_template('dashboard/create_child.html',
                           profile_colors=PROFILE_COLORS,
                           form_data={})


@children_bp.route('/<int:child_id>/edit', methods=['GET', 'POST'])
@login_required
def edit_child(child_id):
    child = ChildProfile.query.filter_by(
        id=child_id, user_id=current_user.id
    ).first_or_404()

    if request.method == 'POST':
        child.name = request.form.get('name', child.name).strip()
        dob_str = request.form.get('date_of_birth', '')
        child.gender = request.form.get('gender', child.gender)
        profile_color = request.form.get('profile_color', child.profile_color)
        if profile_color in PROFILE_COLORS:
            child.profile_color = profile_color

        if dob_str:
            try:
                dob = date.fromisoformat(dob_str)
                age_months = (
                    (date.today().year - dob.year) * 12
                    + (date.today().month - dob.month)
                )
                if dob > date.today() or age_months > 252:
                    flash('PaPrep supports children aged 0–21 years.', 'error')
                    return redirect(url_for('children.edit_child', child_id=child_id))
                child.date_of_birth = dob
            except ValueError:
                flash('Invalid date format.', 'error')
                return redirect(url_for('children.edit_child', child_id=child_id))

        db.session.commit()
        flash(f'{child.name}\'s profile has been updated.', 'success')
        return redirect(url_for('main.dashboard'))

    return render_template('dashboard/create_child.html',
                           child=child,
                           profile_colors=PROFILE_COLORS,
                           form_data={},
                           editing=True)


@children_bp.route('/<int:child_id>/delete', methods=['POST'])
@login_required
def delete_child(child_id):
    child = ChildProfile.query.filter_by(
        id=child_id, user_id=current_user.id
    ).first_or_404()
    set_common_ailment_rls_context(user_id=current_user.id)

    # These records are not covered by the child relationship cascade.
    HealthChecklist.query.filter_by(child_id=child.id).delete(synchronize_session=False)
    with common_ailment_rls_role():
        CommonAilmentLog.query.filter_by(
            child_id=child.id
        ).delete(synchronize_session=False)
    FeverReading.query.filter_by(child_id=child.id).delete(synchronize_session=False)
    RespiratoryEpisode.query.filter_by(child_id=child.id).delete(synchronize_session=False)
    DiarrheaEpisode.query.filter_by(child_id=child.id).delete(synchronize_session=False)
    ClinicRegistration.query.filter_by(child_id=child.id).delete(synchronize_session=False)
    for newsletter in Newsletter.query.filter_by(child_id=child.id).all():
        newsletter.child_id = None
    NotificationRead.query.filter(
        NotificationRead.user_id == current_user.id,
        NotificationRead.notification_key.like(f'checklist_{child.id}_%')
    ).delete(synchronize_session=False)

    was_active = session.get('active_child_id') == child.id
    child_name = child.name
    db.session.delete(child)
    db.session.commit()

    if was_active:
        remaining = ChildProfile.query.filter_by(user_id=current_user.id).order_by(ChildProfile.id).first()
        if remaining:
            session['active_child_id'] = remaining.id
        else:
            session.pop('active_child_id', None)

    flash(f'{child_name}\'s profile and related records were deleted.', 'info')
    return redirect(url_for('main.dashboard'))


# API: set active child
@children_bp.route('/api/set-active', methods=['POST'])
@login_required
def set_active_child():
    data = request.get_json(silent=True) or {}
    child_id = data.get('child_id')
    child = ChildProfile.query.filter_by(
        id=child_id, user_id=current_user.id
    ).first()
    if not child:
        return jsonify({'error': 'Child not found'}), 404
    session['active_child_id'] = child.id
    return jsonify({'success': True, 'child_id': child.id})
