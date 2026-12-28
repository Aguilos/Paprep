from datetime import datetime, date
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash
from sqlalchemy.orm import deferred
from app import db
from utils import today_pht

def youtube_video_id(url):
    if not url:
        return None
    if 'youtube.com/watch' in url and 'v=' in url:
        return url.split('v=', 1)[1].split('&', 1)[0].split('#', 1)[0]
    if 'youtu.be/' in url:
        return url.split('youtu.be/', 1)[1].split('?', 1)[0].split('&', 1)[0].split('#', 1)[0]
    if 'youtube.com/embed/' in url:
        return url.split('youtube.com/embed/', 1)[1].split('?', 1)[0].split('&', 1)[0].split('#', 1)[0]
    if 'youtube.com/shorts/' in url:
        return url.split('youtube.com/shorts/', 1)[1].split('?', 1)[0].split('&', 1)[0].split('#', 1)[0]
    return None


def youtube_embed_url(url):
    vid = youtube_video_id(url)
    if vid:
        return f'https://www.youtube-nocookie.com/embed/{vid}'
    if url and ('youtube.com' in url or 'youtu.be' in url):
        return url.replace('www.youtube.com', 'www.youtube-nocookie.com')
    return None


def youtube_thumbnail_url(url):
    vid = youtube_video_id(url)
    if vid:
        return f'https://img.youtube.com/vi/{vid}/hqdefault.jpg'
    return None


class User(UserMixin, db.Model):
    __tablename__ = 'users'

    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    first_name = db.Column(db.String(60), nullable=False)
    last_name = db.Column(db.String(60), nullable=False)
    phone = db.Column(db.String(20))
    role = db.Column(db.String(30), nullable=False, default='Parent')
    is_admin = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    children = db.relationship(
        'ChildProfile', backref='parent', lazy=True,
        cascade='all, delete-orphan'
    )

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def __repr__(self):
        return f'<User {self.email}>'


class PasswordResetToken(db.Model):
    __tablename__ = 'password_reset_tokens'

    id = db.Column(db.Integer, primary_key=True)
    token_hash = db.Column(db.String(64), unique=True, nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    clinic_account_id = db.Column(db.Integer, db.ForeignKey('clinic_accounts.id'), nullable=True)
    expires_at = db.Column(db.DateTime, nullable=False)
    used_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship('User', backref='password_reset_tokens')
    clinic_account = db.relationship('ClinicAccount', backref='password_reset_tokens')


class ChildProfile(db.Model):
    __tablename__ = 'child_profiles'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    name = db.Column(db.String(100), nullable=False)
    date_of_birth = db.Column(db.Date, nullable=False)
    gender = db.Column(db.String(10))
    # DEPRECATED – retained for DB backward-compatibility only; not used by application logic
    child_type = db.Column(db.String(20), nullable=True, default='normal')
    special_needs_type = db.Column(db.String(200), nullable=True)
    special_needs_notes = db.Column(db.Text, nullable=True)
    profile_color = db.Column(db.String(7), default='#4E97D9')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    @property
    def age_months(self):
        today = today_pht()
        months = (
            (today.year - self.date_of_birth.year) * 12
            + (today.month - self.date_of_birth.month)
        )
        return max(0, months)

    @property
    def age_display(self):
        months = self.age_months
        if months < 1:
            days = (today_pht() - self.date_of_birth).days
            return f"{days} day{'s' if days != 1 else ''}"
        if months < 12:
            return f"{months} month{'s' if months != 1 else ''}"
        years = months // 12
        rem = months % 12
        if rem == 0:
            return f"{years} year{'s' if years != 1 else ''}"
        return f"{years} yr {rem} mo"

    @property
    def age_bracket(self):
        m = self.age_months
        if m < 12:
            return '0–12 months'
        elif m < 24:
            return '1–2 years'
        elif m < 36:
            return '2–3 years'
        elif m < 48:
            return '3–4 years'
        elif m < 60:
            return '4–5 years'
        else:
            return '5+ years'

    def __repr__(self):
        return f'<Child {self.name}>'


class LearningModule(db.Model):
    __tablename__ = 'learning_modules'

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)
    # parenting | nutrition | safety | health
    category = db.Column(db.String(30), nullable=False)
    content = db.Column(db.Text)
    age_group = db.Column(db.String(50))
    is_special_needs = db.Column(db.Boolean, default=False)  # DEPRECATED – not queried by application logic
    icon = db.Column(db.String(60), default='bi-book')
    sort_order = db.Column(db.Integer, default=0)
    pdf_filename = db.Column(db.String(255))
    pdf_data = deferred(db.Column(db.LargeBinary))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    # NULL = system module (admin), set = clinic-owned module
    clinic_account_id = db.Column(db.Integer, db.ForeignKey('clinic_accounts.id'), nullable=True)

    def __repr__(self):
        return f'<Module {self.title}>'


class ModuleProgress(db.Model):
    """Tracks a parent's reading progress and quiz completion for a module."""
    __tablename__ = 'module_progress'

    id            = db.Column(db.Integer, primary_key=True)
    user_id       = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    module_id     = db.Column(db.Integer, db.ForeignKey('learning_modules.id'), nullable=False)
    # 'in_progress' | 'completed'
    status        = db.Column(db.String(20), default='in_progress')
    last_section  = db.Column(db.Integer, default=0)   # 0-indexed section the user left at
    quiz_score    = db.Column(db.Integer, nullable=True)   # 0-100 percentage
    quiz_attempts = db.Column(db.Integer, default=0)
    completed_at  = db.Column(db.DateTime, nullable=True)
    updated_at    = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (db.UniqueConstraint('user_id', 'module_id', name='uq_module_progress_user_module'),)

    user   = db.relationship('User', backref=db.backref('module_progress', lazy='dynamic'))
    module = db.relationship('LearningModule', backref=db.backref('progress_records', lazy='dynamic'))

    def __repr__(self):
        return f'<ModuleProgress user={self.user_id} module={self.module_id} status={self.status}>'


class ModuleQuizQuestion(db.Model):
    """Multiple-choice quiz question for a learning module."""
    __tablename__ = 'module_quiz_questions'

    id          = db.Column(db.Integer, primary_key=True)
    module_id   = db.Column(db.Integer, db.ForeignKey('learning_modules.id'), nullable=False)
    question    = db.Column(db.Text, nullable=False)
    option_a    = db.Column(db.String(400), nullable=False)
    option_b    = db.Column(db.String(400), nullable=False)
    option_c    = db.Column(db.String(400), nullable=True)
    option_d    = db.Column(db.String(400), nullable=True)
    correct     = db.Column(db.String(1), nullable=False)   # 'a' | 'b' | 'c' | 'd'
    explanation = db.Column(db.Text, nullable=True)
    sort_order  = db.Column(db.Integer, default=0)

    module = db.relationship('LearningModule', backref=db.backref('quiz_questions', lazy=True,
                                                                   order_by='ModuleQuizQuestion.sort_order'))

    def to_dict(self):
        return {
            'id': self.id,
            'module_id': self.module_id,
            'question': self.question,
            'option_a': self.option_a,
            'option_b': self.option_b,
            'option_c': self.option_c,
            'option_d': self.option_d,
            'correct': self.correct,
            'explanation': self.explanation,
            'sort_order': self.sort_order,
        }

    def __repr__(self):
        return f'<QuizQuestion module={self.module_id} q={self.question[:40]}>'


class ParentChildResource(db.Model):
    """Curated videos and external resources shown on the parent dashboard."""
    __tablename__ = 'parent_child_resources'

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)
    url = db.Column(db.String(500), nullable=False)
    thumbnail_url = db.Column(db.String(500), nullable=True)
    resource_type = db.Column(db.String(10), nullable=False, default='link')
    category = db.Column(db.String(30), nullable=False, default='parenting')
    target_age_min_months = db.Column(db.Integer, nullable=False, default=0)
    target_age_max_months = db.Column(db.Integer, nullable=False, default=60)
    is_special_needs = db.Column(db.Boolean, nullable=True, default=False)  # DEPRECATED – not queried by application logic
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    # NULL = system resource, set = clinic-owned resource
    clinic_account_id = db.Column(db.Integer, db.ForeignKey('clinic_accounts.id'), nullable=True)

    @property
    def embed_url(self):
        if self.resource_type != 'video':
            return None
        return youtube_embed_url(self.url) or self.url

    @property
    def thumbnail_image(self):
        if self.thumbnail_url:
            return self.thumbnail_url
        if self.resource_type == 'video':
            return youtube_thumbnail_url(self.url)
        return None

    def __repr__(self):
        return f'<Resource {self.title}>'


class ClinicAccount(UserMixin, db.Model):
    """Login account for a clinic (staff/owner). Separate from the parent User."""
    __tablename__ = 'clinic_accounts'

    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    contact_name = db.Column(db.String(120), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    totp_secret = db.Column(db.String(32), nullable=True)
    totp_enabled = db.Column(db.Boolean, default=False)

    # one account → one clinic
    clinic = db.relationship('Clinic', backref='account', uselist=False, lazy=True)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def __repr__(self):
        return f'<ClinicAccount {self.email}>'


class Clinic(db.Model):
    __tablename__ = 'clinics'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    address = db.Column(db.Text)
    city = db.Column(db.String(100))
    phone = db.Column(db.String(30))
    email = db.Column(db.String(120))
    website = db.Column(db.String(200))
    latitude = db.Column(db.Float)
    longitude = db.Column(db.Float)
    # pediatric | general | specialty
    clinic_type = db.Column(db.String(30))
    accepts_special_needs = db.Column(db.Boolean, default=False)  # DEPRECATED – not used by application logic
    description = db.Column(db.Text)
    # FK to clinic account that owns this clinic
    clinic_account_id = db.Column(db.Integer, db.ForeignKey('clinic_accounts.id'), nullable=True)

    schedules = db.relationship(
        'ClinicSchedule', backref='clinic', lazy=True,
        cascade='all, delete-orphan'
    )
    time_slots = db.relationship(
        'TimeSlot', backref='clinic', lazy=True,
        cascade='all, delete-orphan'
    )
    announcements = db.relationship(
        'ClinicAnnouncement', backref='clinic', lazy=True,
        cascade='all, delete-orphan'
    )

    @property
    def has_active_announcement(self):
        today = today_pht()
        return any(
            a.is_active and (a.expires_at is None or a.expires_at >= today)
            for a in self.announcements
        )

    def to_dict(self):
        today = today_pht()
        preview = next(
            (a.title for a in self.announcements
             if a.is_active and (a.expires_at is None or a.expires_at >= today)),
            None
        )
        return {
            'id': self.id,
            'name': self.name,
            'address': self.address,
            'city': self.city,
            'phone': self.phone,
            'email': self.email,
            'website': self.website,
            'latitude': self.latitude,
            'longitude': self.longitude,
            'clinic_type': self.clinic_type,
            'description': self.description,
            'has_announcement': self.has_active_announcement,
            'announcement_preview': preview,
        }


class ClinicSchedule(db.Model):
    __tablename__ = 'clinic_schedules'

    id = db.Column(db.Integer, primary_key=True)
    clinic_id = db.Column(db.Integer, db.ForeignKey('clinics.id'), nullable=False)
    day_of_week = db.Column(db.String(10))
    open_time = db.Column(db.String(8))
    close_time = db.Column(db.String(8))
    is_closed = db.Column(db.Boolean, default=False)

    def to_dict(self):
        return {
            'id': self.id,
            'day_of_week': self.day_of_week,
            'open_time': self.open_time,
            'close_time': self.close_time,
            'is_closed': self.is_closed,
        }


class HealthChecklist(db.Model):
    """Daily dietary & health monitoring checklist per child."""
    __tablename__ = 'health_checklists'

    id = db.Column(db.Integer, primary_key=True)
    child_id = db.Column(db.Integer, db.ForeignKey('child_profiles.id'), nullable=False)
    date = db.Column(db.Date, nullable=False)
    checked_items = db.Column(db.Text, default='[]')   # JSON list of item keys
    notes = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    child = db.relationship('ChildProfile', backref='checklists')

    def get_checked(self):
        import json
        try:
            return json.loads(self.checked_items or '[]')
        except Exception:
            return []

    def __repr__(self):
        return f'<HealthChecklist child={self.child_id} date={self.date}>'


FEVER_WARNING_FIELDS = (
    ('non_blanching_rash', 'non-blanching rash'),
    ('bulging_soft_spot', 'bulging soft spot'),
    ('neck_stiffness', 'neck stiffness'),
    ('seizure', 'seizure'),
)


class FeverReading(db.Model):
    """A manually logged temperature reading for one child."""
    __tablename__ = 'fever_readings'

    id = db.Column(db.Integer, primary_key=True)
    child_id = db.Column(db.Integer, db.ForeignKey('child_profiles.id'), nullable=False)
    value = db.Column(db.Float, nullable=True)
    unit = db.Column(db.String(2), nullable=True)
    value_celsius = db.Column(db.Float, nullable=True)
    method = db.Column(db.String(20), nullable=True)
    non_blanching_rash = db.Column(db.Boolean, default=False, server_default=db.text('false'), nullable=False)
    bulging_soft_spot = db.Column(db.Boolean, default=False, server_default=db.text('false'), nullable=False)
    neck_stiffness = db.Column(db.Boolean, default=False, server_default=db.text('false'), nullable=False)
    seizure = db.Column(db.Boolean, default=False, server_default=db.text('false'), nullable=False)
    recorded_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    child = db.relationship('ChildProfile', backref=db.backref('fever_readings', lazy=True, cascade='all, delete-orphan'))

    @property
    def display_value(self):
        if self.value is None or self.unit is None:
            return 'No temperature recorded'
        return f'{self.value:.1f}°{self.unit}'

    def __repr__(self):
        return f'<FeverReading child={self.child_id} value={self.display_value}>'


class RespiratoryEpisode(db.Model):
    """A manually logged cough/cold episode for one child."""
    __tablename__ = 'respiratory_episodes'

    id = db.Column(db.Integer, primary_key=True)
    child_id = db.Column(db.Integer, db.ForeignKey('child_profiles.id'), nullable=False)
    symptom_type = db.Column(db.String(30), nullable=False)
    severity = db.Column(db.String(20), nullable=False)
    duration_days = db.Column(db.Integer, nullable=False)
    fever_present = db.Column(db.Boolean, default=False, nullable=False)
    wheezing = db.Column(db.Boolean, default=False, nullable=False)
    difficulty_breathing = db.Column(db.Boolean, default=False, nullable=False)
    recorded_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    child = db.relationship('ChildProfile', backref=db.backref('respiratory_episodes', lazy=True, cascade='all, delete-orphan'))


class DiarrheaEpisode(db.Model):
    """A manually logged diarrhea episode for one child."""
    __tablename__ = 'diarrhea_episodes'

    id = db.Column(db.Integer, primary_key=True)
    child_id = db.Column(db.Integer, db.ForeignKey('child_profiles.id'), nullable=False)
    episodes_per_day = db.Column(db.Integer, nullable=False)
    consistency = db.Column(db.String(20), nullable=False)
    blood_present = db.Column(db.Boolean, default=False, nullable=False)
    dehydration_signs = db.Column(db.String(20), nullable=False, default='none')
    duration_days = db.Column(db.Integer, nullable=False)
    recorded_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    child = db.relationship('ChildProfile', backref=db.backref('diarrhea_episodes', lazy=True, cascade='all, delete-orphan'))


COMMON_AILMENT_SYMPTOM_LABELS = {
    'fever': 'Fever',
    'cough': 'Cough',
    'runny_stuffy_nose': 'Runny or stuffy nose (colds)',
    'sore_throat': 'Sore throat',
    'wheezing': 'Wheezing',
    'difficulty_breathing': 'Breathing difficulty',
    'diarrhea': 'Diarrhea',
    'blood_in_stool': 'Blood in stool',
    'vomiting': 'Vomiting',
    'feeding_difficulty': 'Feeding difficulty',
    'bowel_changes': 'Bowel changes',
    'continuous_crying': 'Nonstop or continuous crying',
    'trapped_wind': 'Gas or trapped wind (kabag)',
    'hard_swollen_tummy': 'Hard, swollen, or bloated tummy',
    'non_blanching_rash': 'Non-blanching rash',
    'bulging_soft_spot': 'Bulging soft spot',
    'neck_stiffness': 'Neck stiffness',
    'seizure': 'Seizure or convulsion',
}


class CommonAilmentLog(db.Model):
    """One parent-submitted multi-symptom report for a child."""
    __tablename__ = 'common_ailment_logs'

    id = db.Column(db.Integer, primary_key=True)
    child_id = db.Column(
        db.Integer,
        db.ForeignKey('child_profiles.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    user_id = db.Column(
        db.Integer,
        db.ForeignKey('users.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    submission_token = db.Column(db.String(36), nullable=False)
    symptoms = db.Column(db.JSON, nullable=False)
    severity = db.Column(db.String(20), nullable=False)
    duration_days = db.Column(db.Integer, nullable=False)
    value = db.Column(db.Float, nullable=True)
    unit = db.Column(db.String(2), nullable=True)
    value_celsius = db.Column(db.Float, nullable=True)
    diarrhea_episodes_per_day = db.Column(db.Integer, nullable=True)
    diarrhea_consistency = db.Column(db.String(20), nullable=True)
    dehydration_signs = db.Column(
        db.String(20), nullable=False, default='none', server_default=db.text("'none'")
    )
    recorded_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    __table_args__ = (
        db.UniqueConstraint(
            'child_id', 'submission_token',
            name='uq_common_ailment_child_submission',
        ),
    )

    def has_symptom(self, symptom):
        return symptom in (self.symptoms or [])

    @property
    def symptom_labels(self):
        labels = [
            COMMON_AILMENT_SYMPTOM_LABELS.get(key, key.replace('_', ' ').title())
            for key in (self.symptoms or [])
        ]
        if self.dehydration_signs != 'none':
            labels.append(f'{self.dehydration_signs.title()} dehydration signs')
        return labels

    @property
    def display_value(self):
        if self.value is None or self.unit is None:
            return 'No temperature recorded'
        return f'{self.value:.1f}°{self.unit}'

    @property
    def fever_present(self):
        return self.has_symptom('fever') or (
            self.value_celsius is not None and self.value_celsius >= 38.0
        )

    @property
    def wheezing(self):
        return self.has_symptom('wheezing')

    @property
    def difficulty_breathing(self):
        return self.has_symptom('difficulty_breathing')

    @property
    def blood_present(self):
        return self.has_symptom('blood_in_stool')

    @property
    def episodes_per_day(self):
        return self.diarrhea_episodes_per_day or 0

    @property
    def consistency(self):
        return self.diarrhea_consistency or 'unspecified'

    @property
    def symptom_type(self):
        if self.has_symptom('sore_throat'):
            return 'sore throat'
        if self.has_symptom('runny_stuffy_nose'):
            return 'runny/stuffy nose'
        if self.has_symptom('cough'):
            return 'cough'
        return 'other'

    @property
    def non_blanching_rash(self):
        return self.has_symptom('non_blanching_rash')

    @property
    def bulging_soft_spot(self):
        return self.has_symptom('bulging_soft_spot')

    @property
    def neck_stiffness(self):
        return self.has_symptom('neck_stiffness')

    @property
    def seizure(self):
        return self.has_symptom('seizure')


class ClinicAnnouncement(db.Model):
    __tablename__ = 'clinic_announcements'

    id = db.Column(db.Integer, primary_key=True)
    clinic_id = db.Column(db.Integer, db.ForeignKey('clinics.id'), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    body = db.Column(db.Text, nullable=False)
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    expires_at = db.Column(db.Date, nullable=True)

    def __repr__(self):
        return f'<Announcement {self.title}>'


class TimeSlot(db.Model):
    __tablename__ = 'time_slots'

    id = db.Column(db.Integer, primary_key=True)
    clinic_id = db.Column(db.Integer, db.ForeignKey('clinics.id'), nullable=False)
    slot_date = db.Column(db.Date, nullable=False)
    start_time = db.Column(db.String(8))
    end_time = db.Column(db.String(8))
    total_slots = db.Column(db.Integer, default=10)
    booked_slots = db.Column(db.Integer, default=0)

    @property
    def available(self):
        return self.total_slots - self.booked_slots

    @property
    def is_full(self):
        return self.booked_slots >= self.total_slots

    def to_dict(self):
        return {
            'id': self.id,
            'slot_date': self.slot_date.isoformat(),
            'start_time': self.start_time,
            'end_time': self.end_time,
            'total_slots': self.total_slots,
            'booked_slots': self.booked_slots,
            'available': self.available,
            'is_full': self.is_full,
        }


class ClinicMessage(db.Model):
    __tablename__ = 'clinic_messages'

    id = db.Column(db.Integer, primary_key=True)
    clinic_id = db.Column(db.Integer, db.ForeignKey('clinics.id'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    # 'user' or 'clinic' — who sent this message
    sender = db.Column(db.String(16), nullable=False, default='user')
    text = db.Column(db.Text, nullable=True)          # nullable to allow image-only messages
    attachment_url = db.Column(db.String(512), nullable=True)  # path to uploaded file/image
    attachment_type = db.Column(db.String(16), nullable=True)  # 'image' or 'file'
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    is_read = db.Column(db.Boolean, default=False)

    user = db.relationship('User', backref='clinic_messages', lazy=True)

    def to_dict(self):
        return {
            'id': self.id,
            'clinic_id': self.clinic_id,
            'user_id': self.user_id,
            'sender': self.sender,
            'text': self.text or '',
            'attachment_url': self.attachment_url,
            'attachment_type': self.attachment_type,
            'created_at': self.created_at.isoformat(),
            'is_read': self.is_read,
        }


class NotificationRead(db.Model):
    """Persistent per-user read tracking for aggregated topbar notifications."""
    __tablename__ = 'notification_reads'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    notification_key = db.Column(db.String(120), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship('User', backref='notification_reads', lazy=True)

    __table_args__ = (
        db.UniqueConstraint('user_id', 'notification_key', name='_user_notif_key_uc'),
    )

    def __repr__(self):
        return f'<NotificationRead user={self.user_id} key={self.notification_key}>'


class ForumPost(db.Model):
    """A parent-authored discussion post in the community forum."""
    __tablename__ = 'forum_posts'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    body = db.Column(db.Text, nullable=False)
    # parenting | nutrition | health | safety | general
    category = db.Column(db.String(30), nullable=False, default='general')
    is_pinned = db.Column(db.Boolean, default=False)
    is_hidden = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    author = db.relationship('User', backref='forum_posts', lazy=True)
    replies = db.relationship(
        'ForumReply', backref='post', lazy=True,
        cascade='all, delete-orphan',
        order_by='ForumReply.created_at'
    )

    @property
    def reply_count(self):
        return len(self.replies)

    def __repr__(self):
        return f'<ForumPost {self.title[:40]}>'


class ForumReply(db.Model):
    """A reply to a parent forum post."""
    __tablename__ = 'forum_replies'

    id = db.Column(db.Integer, primary_key=True)
    post_id = db.Column(db.Integer, db.ForeignKey('forum_posts.id'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    body = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    is_hidden = db.Column(db.Boolean, default=False, nullable=False)

    author = db.relationship('User', backref='forum_replies', lazy=True)

    def __repr__(self):
        return f'<ForumReply post={self.post_id} user={self.user_id}>'


class ClinicRegistration(db.Model):
    """Links a parent user to a clinic, required before they can message."""
    __tablename__ = 'clinic_registrations'

    id = db.Column(db.Integer, primary_key=True)
    clinic_id = db.Column(db.Integer, db.ForeignKey('clinics.id'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    child_id = db.Column(db.Integer, db.ForeignKey('child_profiles.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    registered_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    # relations
    clinic = db.relationship('Clinic', backref=db.backref('registrations', lazy=True, cascade='all, delete-orphan'))
    user = db.relationship('User', backref=db.backref('clinic_registrations', lazy=True, cascade='all, delete-orphan'))
    child = db.relationship('ChildProfile', backref='clinic_registrations', lazy=True)

    __table_args__ = (
        db.UniqueConstraint('clinic_id', 'user_id', name='_clinic_user_reg_uc'),
    )

    def __repr__(self):
        return f'<ClinicRegistration clinic={self.clinic_id} user={self.user_id}>'


class Newsletter(db.Model):
    """A clinic-authored update published for a range of child ages."""
    __tablename__ = 'newsletters'

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    body = db.Column(db.Text, nullable=False)
    child_id = db.Column(db.Integer, db.ForeignKey('child_profiles.id'), nullable=True)
    clinic_id = db.Column(db.Integer, db.ForeignKey('clinics.id'), nullable=False)
    target_age_min_years = db.Column(db.Integer, nullable=False, default=0)
    target_age_max_years = db.Column(db.Integer, nullable=False, default=21)
    is_published = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    child = db.relationship('ChildProfile', backref=db.backref('newsletters', lazy=True, cascade='all, delete-orphan'))
    clinic = db.relationship('Clinic', backref=db.backref('newsletters', lazy=True, cascade='all, delete-orphan'))

    def __repr__(self):
        return f'<Newsletter {self.title} child={self.child_id} clinic={self.clinic_id}>'


class NewsletterMedia(db.Model):
    """External image or video URL attached to a clinic newsletter."""
    __tablename__ = 'newsletter_media'

    id = db.Column(db.Integer, primary_key=True)
    newsletter_id = db.Column(db.Integer, db.ForeignKey('newsletters.id'), nullable=False)
    media_type = db.Column(db.String(10), nullable=False)
    source = db.Column(db.String(1000), nullable=False)
    caption = db.Column(db.String(300), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    newsletter = db.relationship(
        'Newsletter',
        backref=db.backref('media', lazy=True, cascade='all, delete-orphan', order_by='NewsletterMedia.id'),
    )

    @property
    def embed_url(self):
        return youtube_embed_url(self.source)

    @property
    def thumbnail_image(self):
        if self.media_type == 'image':
            return self.source
        if self.media_type == 'video':
            return youtube_thumbnail_url(self.source)
        return None

    def __repr__(self):
        return f'<NewsletterMedia newsletter={self.newsletter_id} type={self.media_type}>'


class NewsletterLike(db.Model):
    """Tracks when a parent marks a newsletter as helpful."""
    __tablename__ = 'newsletter_likes'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    newsletter_id = db.Column(db.Integer, db.ForeignKey('newsletters.id'), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship(
        'User',
        backref=db.backref('newsletter_likes', lazy=True, cascade='all, delete-orphan')
    )
    newsletter = db.relationship(
        'Newsletter',
        backref=db.backref('likes', lazy=True, cascade='all, delete-orphan')
    )

    __table_args__ = (
        db.UniqueConstraint('user_id', 'newsletter_id', name='uq_user_newsletter_like'),
    )


class NewsletterComment(db.Model):
    """A parent's comment on a clinic newsletter."""
    __tablename__ = 'newsletter_comments'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    newsletter_id = db.Column(db.Integer, db.ForeignKey('newsletters.id'), nullable=False)
    text = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship(
        'User',
        backref=db.backref('newsletter_comments', lazy=True, cascade='all, delete-orphan')
    )
    newsletter = db.relationship(
        'Newsletter',
        backref=db.backref(
            'comments',
            lazy=True,
            cascade='all, delete-orphan',
            order_by='NewsletterComment.created_at'
        )
    )


class ForumReport(db.Model):
    """A parent report for forum content awaiting moderation."""
    __tablename__ = 'forum_reports'

    id = db.Column(db.Integer, primary_key=True)
    reporter_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    post_id = db.Column(db.Integer, db.ForeignKey('forum_posts.id'), nullable=True)
    reply_id = db.Column(db.Integer, db.ForeignKey('forum_replies.id'), nullable=True)
    reason = db.Column(db.String(500), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    is_resolved = db.Column(db.Boolean, default=False, nullable=False)

    reporter = db.relationship('User', backref='forum_reports', lazy=True)
