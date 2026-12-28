import os
import re
import sqlite3
import uuid
from datetime import datetime
import logging

from flask import Flask, flash, redirect, request
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager
from flask_wtf.csrf import CSRFProtect, CSRFError
from config import Config
from flask_socketio import SocketIO, join_room, leave_room

db = SQLAlchemy()
login_manager = LoginManager()
csrf = CSRFProtect()
socketio = SocketIO(cors_allowed_origins='*')


_FEVER_TEMPERATURE_COLUMNS = ('value', 'unit', 'value_celsius')


def _sqlite_table_sql_bounds(create_sql):
    quote_char = None
    depth = 0
    opening = None
    closing = None
    index = 0
    while index < len(create_sql):
        char = create_sql[index]
        if quote_char:
            if char == quote_char:
                if index + 1 < len(create_sql) and create_sql[index + 1] == quote_char:
                    index += 2
                    continue
                quote_char = None
        elif char in ('"', "'", '`'):
            quote_char = char
        elif char == '[':
            quote_char = ']'
        elif char == '(':
            if depth == 0 and opening is None:
                opening = index
            depth += 1
        elif char == ')':
            depth -= 1
            if depth == 0 and opening is not None:
                closing = index
                break
        index += 1
    if opening is None or closing is None:
        raise RuntimeError('Could not parse fever_readings table definition.')
    return opening, closing


def _split_sqlite_table_definitions(definitions_sql):
    definitions = []
    start = 0
    quote_char = None
    depth = 0
    index = 0
    while index < len(definitions_sql):
        char = definitions_sql[index]
        if quote_char:
            if char == quote_char:
                if index + 1 < len(definitions_sql) and definitions_sql[index + 1] == quote_char:
                    index += 2
                    continue
                quote_char = None
        elif char in ('"', "'", '`'):
            quote_char = char
        elif char == '[':
            quote_char = ']'
        elif char == '(':
            depth += 1
        elif char == ')':
            depth -= 1
        elif char == ',' and depth == 0:
            definitions.append(definitions_sql[start:index])
            start = index + 1
        index += 1
    definitions.append(definitions_sql[start:])
    return definitions


def _sqlite_definition_column_name(definition):
    match = re.match(
        r'^\s*(?:"((?:[^"]|"")*)"|`([^`]*)`|\[([^\]]*)\]|([A-Za-z_][A-Za-z0-9_]*))',
        definition,
    )
    if not match:
        return None
    return next(group for group in match.groups() if group is not None).replace('""', '"')


def _sqlite_nullable_table_sql(create_sql, temporary_name):
    opening, closing = _sqlite_table_sql_bounds(create_sql)
    prefix = create_sql[:opening]
    definitions = _split_sqlite_table_definitions(create_sql[opening + 1:closing])
    found_columns = set()
    rewritten = []
    for definition in definitions:
        name = _sqlite_definition_column_name(definition)
        if name in _FEVER_TEMPERATURE_COLUMNS:
            found_columns.add(name)
            definition, changes = re.subn(r'\bNOT\s+NULL\b', '', definition, count=1, flags=re.IGNORECASE)
            if changes != 1:
                raise RuntimeError(f'Could not remove NOT NULL from fever_readings.{name}.')
        rewritten.append(definition)
    if found_columns != set(_FEVER_TEMPERATURE_COLUMNS):
        raise RuntimeError('The fever_readings schema is missing a required temperature column.')

    table_match = re.search(
        r'(?is)(\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?)(?P<table>"fever_readings"|`fever_readings`|\[fever_readings\]|fever_readings)(?P<space>\s*)$',
        prefix,
    )
    if not table_match:
        raise RuntimeError('Could not identify fever_readings in its SQLite table definition.')
    prefix = (
        prefix[:table_match.start('table')]
        + f'"{temporary_name}"'
        + table_match.group('space')
    )
    suffix = create_sql[closing + 1:]
    return prefix + '(' + ','.join(rewritten) + ')' + suffix


def _migrate_sqlite_nullable_fever_temperatures(engine):
    with engine.connect() as engine_connection:
        database_rows = engine_connection.exec_driver_sql('PRAGMA database_list').fetchall()
        existing_table_info = engine_connection.exec_driver_sql(
            'PRAGMA table_info("fever_readings")'
        ).fetchall()
    if not existing_table_info:
        return
    existing_columns = {row[1]: row for row in existing_table_info}
    missing_columns = set(_FEVER_TEMPERATURE_COLUMNS) - set(existing_columns)
    if missing_columns:
        raise RuntimeError(
            'Cannot migrate fever_readings; missing columns: ' + ', '.join(sorted(missing_columns))
        )
    if not any(existing_columns[name][3] for name in _FEVER_TEMPERATURE_COLUMNS):
        return

    database_path = next((row[2] for row in database_rows if row[1] == 'main'), '')
    if not database_path:
        raise RuntimeError('The fever temperature migration requires a file-backed SQLite database.')
    database_path = os.path.abspath(database_path)

    with sqlite3.connect(database_path, isolation_level=None) as connection:
        table_info = connection.execute('PRAGMA table_info("fever_readings")').fetchall()
        columns = {row[1]: row for row in table_info}
        missing = set(_FEVER_TEMPERATURE_COLUMNS) - set(columns)
        if missing:
            raise RuntimeError(
                'Cannot migrate fever_readings; missing columns: ' + ', '.join(sorted(missing))
            )
        if not any(columns[name][3] for name in _FEVER_TEMPERATURE_COLUMNS):
            return

        create_sql = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='fever_readings'"
        ).fetchone()
        if not create_sql or not create_sql[0]:
            raise RuntimeError('Could not read fever_readings DDL from sqlite_master.')
        index_and_trigger_sql = [
            row[0] for row in connection.execute(
                "SELECT sql FROM sqlite_master "
                "WHERE tbl_name='fever_readings' AND type IN ('index', 'trigger') "
                "AND sql IS NOT NULL ORDER BY type, name"
            ).fetchall()
        ]
        existing_count = connection.execute('SELECT COUNT(*) FROM fever_readings').fetchone()[0]
        backup_path = (
            database_path + '.before-fever-nullable-' +
            datetime.utcnow().strftime('%Y%m%dT%H%M%S%fZ') + '.bak'
        )
        with sqlite3.connect(backup_path) as backup:
            connection.backup(backup)

        temporary_name = '__fever_readings_nullable_' + uuid.uuid4().hex
        temporary_sql = _sqlite_nullable_table_sql(create_sql[0], temporary_name)
        column_list = ', '.join('"' + row[1].replace('"', '""') + '"' for row in table_info)
        connection.execute('PRAGMA foreign_keys = OFF')
        try:
            connection.execute('BEGIN IMMEDIATE')
            connection.execute(temporary_sql)
            connection.execute(
                f'INSERT INTO "{temporary_name}" ({column_list}) '
                f'SELECT {column_list} FROM "fever_readings"'
            )
            copied_count = connection.execute(
                f'SELECT COUNT(*) FROM "{temporary_name}"'
            ).fetchone()[0]
            if copied_count != existing_count:
                raise RuntimeError(
                    f'Fever migration row-count mismatch: {existing_count} before, {copied_count} copied.'
                )
            connection.execute('DROP TABLE "fever_readings"')
            connection.execute(f'ALTER TABLE "{temporary_name}" RENAME TO "fever_readings"')
            for statement in index_and_trigger_sql:
                connection.execute(statement)
            final_count = connection.execute('SELECT COUNT(*) FROM fever_readings').fetchone()[0]
            if final_count != existing_count:
                raise RuntimeError(
                    f'Fever migration row-count mismatch: {existing_count} before, {final_count} after.'
                )
            violations = connection.execute('PRAGMA foreign_key_check').fetchall()
            if violations:
                raise RuntimeError(f'Fever migration produced foreign-key violations: {violations!r}')
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.execute('PRAGMA foreign_keys = ON')

        nullable_info = {
            row[1]: row[3]
            for row in connection.execute('PRAGMA table_info("fever_readings")').fetchall()
        }
        if any(nullable_info[name] for name in _FEVER_TEMPERATURE_COLUMNS):
            raise RuntimeError('Fever migration completed but temperature columns are still NOT NULL.')
        logging.getLogger(__name__).info(
            'Made fever temperature fields nullable in SQLite; preserved %s rows. Backup: %s',
            existing_count,
            backup_path,
        )


def _migrate_postgresql_nullable_fever_temperatures(engine):
    from sqlalchemy import text

    with engine.begin() as connection:
        for column in _FEVER_TEMPERATURE_COLUMNS:
            connection.execute(
                text(f'ALTER TABLE fever_readings ALTER COLUMN {column} DROP NOT NULL')
            )


def _migrate_postgresql_common_ailment_rls(engine):
    from sqlalchemy import text

    with engine.begin() as connection:
        connection.execute(text(
            'ALTER TABLE public.common_ailment_logs ENABLE ROW LEVEL SECURITY'
        ))
        connection.execute(text(
            'ALTER TABLE public.common_ailment_logs FORCE ROW LEVEL SECURITY'
        ))
        connection.execute(text(
            'REVOKE ALL ON TABLE public.common_ailment_logs FROM PUBLIC'
        ))
        connection.execute(text(
            'REVOKE ALL ON SEQUENCE '
            'public.common_ailment_logs_id_seq FROM PUBLIC'
        ))
        authenticated_role_exists = False
        for role in ('anon', 'authenticated'):
            role_exists = connection.execute(
                text('SELECT 1 FROM pg_roles WHERE rolname = :role'),
                {'role': role},
            ).first()
            if role_exists:
                if role == 'authenticated':
                    authenticated_role_exists = True
                connection.exec_driver_sql(
                    f'REVOKE ALL ON TABLE public.common_ailment_logs FROM {role}'
                )
                connection.exec_driver_sql(
                    'REVOKE ALL ON SEQUENCE '
                    f'public.common_ailment_logs_id_seq FROM {role}'
                )
        if not authenticated_role_exists:
            raise RuntimeError(
                'PostgreSQL RLS requires the authenticated database role.'
            )
        can_assume_authenticated = connection.execute(text(
            "SELECT pg_has_role(current_user, 'authenticated', 'MEMBER')"
        )).scalar()
        if not can_assume_authenticated:
            raise RuntimeError(
                'The application database role must be a member of authenticated '
                'to enforce common-ailment row security.'
            )

        connection.execute(
            text("SELECT pg_advisory_xact_lock(hashtext('paprep.common_ailment_rls'))")
        )
        policy_names = {
            row[0] for row in connection.execute(text(
                "SELECT policyname FROM pg_policies "
                "WHERE schemaname = 'public' AND tablename = 'common_ailment_logs'"
            )).all()
        }
        if 'common_ailment_logs_parent_access' not in policy_names:
            connection.execute(text("""
                CREATE POLICY common_ailment_logs_parent_access
                ON public.common_ailment_logs
                FOR ALL TO authenticated
                USING (
                    user_id = NULLIF(current_setting('app.user_id', true), '')::INTEGER
                    AND EXISTS (
                        SELECT 1
                        FROM public.child_profiles AS child
                        WHERE child.id = common_ailment_logs.child_id
                          AND child.user_id = common_ailment_logs.user_id
                    )
                )
                WITH CHECK (
                    user_id = NULLIF(current_setting('app.user_id', true), '')::INTEGER
                    AND EXISTS (
                        SELECT 1
                        FROM public.child_profiles AS child
                        WHERE child.id = common_ailment_logs.child_id
                          AND child.user_id = common_ailment_logs.user_id
                    )
                )
            """))
        connection.execute(text(
            'ALTER POLICY common_ailment_logs_parent_access '
            'ON public.common_ailment_logs TO authenticated'
        ))
        connection.execute(text(
            'GRANT SELECT, INSERT, UPDATE, DELETE '
            'ON TABLE public.common_ailment_logs TO authenticated'
        ))
        connection.execute(text(
            'GRANT USAGE ON SEQUENCE '
            'public.common_ailment_logs_id_seq TO authenticated'
        ))
        if 'common_ailment_logs_clinic_read' not in policy_names:
            connection.execute(text("""
                CREATE POLICY common_ailment_logs_clinic_read
                ON public.common_ailment_logs
                FOR SELECT TO authenticated
                USING (
                    EXISTS (
                        SELECT 1
                        FROM public.clinic_registrations AS registration
                        JOIN public.clinics AS clinic
                          ON clinic.id = registration.clinic_id
                        WHERE registration.user_id = common_ailment_logs.user_id
                          AND clinic.clinic_account_id =
                              NULLIF(current_setting('app.clinic_account_id', true), '')::INTEGER
                    )
                )
            """))
        connection.execute(text(
            'ALTER POLICY common_ailment_logs_clinic_read '
            'ON public.common_ailment_logs TO authenticated'
        ))


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)
    app.config['TEMPLATES_AUTO_RELOAD'] = True

    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1, x_prefix=1)

    db.init_app(app)
    csrf.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = 'auth.login'
    login_manager.login_message = 'Please log in to access PaPrep.'
    login_manager.login_message_category = 'info'

    from models import User

    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(User, int(user_id))

    # Register blueprints
    from routes.main import main_bp
    from routes.auth import auth_bp
    from routes.children import children_bp
    from routes.modules import modules_bp
    from routes.symptoms import symptoms_bp
    from routes.clinics import clinics_bp
    from routes.clinic_portal import clinic_portal_bp
    from routes.chat import chat_bp
    from routes.forum import forum_bp

    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(children_bp)
    app.register_blueprint(modules_bp)
    app.register_blueprint(symptoms_bp)
    app.register_blueprint(clinics_bp)
    app.register_blueprint(clinic_portal_bp)
    app.register_blueprint(chat_bp)
    app.register_blueprint(forum_bp)

    # Context processor: inject child context into all templates
    from flask_login import current_user

    @app.context_processor
    def inject_child_context():
        if current_user.is_authenticated:
            from flask import session as flask_session
            children = current_user.children
            active_child_id = flask_session.get('active_child_id')
            if not active_child_id and children:
                active_child_id = children[0].id
                flask_session['active_child_id'] = active_child_id
            active_child = next(
                (c for c in children if c.id == active_child_id),
                children[0] if children else None
            )
            return {
                'children': children,
                'active_child': active_child,
                'active_child_id': active_child_id,
            }
        return {
            'children': [],
            'active_child': None,
            'active_child_id': None,
        }

    @app.context_processor
    def inject_feature_help():
        from routes.chat import FEATURE_REGISTRY
        feature_id = request.args.get('help', '')
        feature = FEATURE_REGISTRY.get(feature_id)
        if feature:
            feature_path = feature['url'].rstrip('/')
            request_path = request.path.rstrip('/')
            if feature_path != request_path:
                feature = None
        return {'feature_help': feature}

    with app.app_context():
        db.create_all()
        if db.engine.dialect.name == 'sqlite':
            _migrate_sqlite_nullable_fever_temperatures(db.engine)
        elif db.engine.dialect.name == 'postgresql':
            _migrate_postgresql_common_ailment_rls(db.engine)
        try:
            from sqlalchemy import text, or_
            migrations = [
                "ALTER TABLE clinic_messages ADD COLUMN attachment_url VARCHAR(512)",
                "ALTER TABLE clinic_messages ADD COLUMN attachment_type VARCHAR(16)",
                "ALTER TABLE learning_modules ADD COLUMN clinic_account_id INTEGER",
                "ALTER TABLE parent_child_resources ADD COLUMN clinic_account_id INTEGER",
                "ALTER TABLE clinic_accounts ADD COLUMN totp_secret VARCHAR(32)",
                "ALTER TABLE clinic_accounts ADD COLUMN totp_enabled BOOLEAN DEFAULT FALSE",
                "ALTER TABLE users ADD COLUMN role VARCHAR(30) DEFAULT 'Parent'",
                "ALTER TABLE clinic_registrations ADD COLUMN child_id INTEGER",
                "ALTER TABLE clinic_registrations ADD COLUMN registered_at DATETIME",
                "ALTER TABLE forum_posts ADD COLUMN is_hidden BOOLEAN DEFAULT FALSE",
                "ALTER TABLE forum_replies ADD COLUMN is_hidden BOOLEAN DEFAULT FALSE",
                "ALTER TABLE diarrhea_episodes ADD COLUMN episodes_per_day INTEGER DEFAULT 1",
                "ALTER TABLE diarrhea_episodes ADD COLUMN consistency VARCHAR(20) DEFAULT 'loose'",
                "ALTER TABLE diarrhea_episodes ADD COLUMN blood_present BOOLEAN DEFAULT FALSE",
                "ALTER TABLE diarrhea_episodes ADD COLUMN dehydration_signs VARCHAR(20) DEFAULT 'none'",
                "ALTER TABLE diarrhea_episodes ADD COLUMN duration_days INTEGER DEFAULT 1",
                "ALTER TABLE diarrhea_episodes ADD COLUMN recorded_at TIMESTAMP",
                "ALTER TABLE diarrhea_episodes ADD COLUMN created_at TIMESTAMP",
                "ALTER TABLE respiratory_episodes ADD COLUMN symptom_type VARCHAR(30) DEFAULT 'cough'",
                "ALTER TABLE respiratory_episodes ADD COLUMN severity VARCHAR(20) DEFAULT 'mild'",
                "ALTER TABLE respiratory_episodes ADD COLUMN duration_days INTEGER DEFAULT 1",
                "ALTER TABLE respiratory_episodes ADD COLUMN fever_present BOOLEAN DEFAULT FALSE",
                "ALTER TABLE respiratory_episodes ADD COLUMN wheezing BOOLEAN DEFAULT FALSE",
                "ALTER TABLE respiratory_episodes ADD COLUMN difficulty_breathing BOOLEAN DEFAULT FALSE",
                "ALTER TABLE respiratory_episodes ADD COLUMN recorded_at TIMESTAMP",
                "ALTER TABLE respiratory_episodes ADD COLUMN created_at TIMESTAMP",
                "ALTER TABLE fever_readings ADD COLUMN recorded_at TIMESTAMP",
                "ALTER TABLE fever_readings ADD COLUMN created_at TIMESTAMP",
                "ALTER TABLE fever_readings ADD COLUMN non_blanching_rash BOOLEAN NOT NULL DEFAULT FALSE",
                "ALTER TABLE fever_readings ADD COLUMN bulging_soft_spot BOOLEAN NOT NULL DEFAULT FALSE",
                "ALTER TABLE fever_readings ADD COLUMN neck_stiffness BOOLEAN NOT NULL DEFAULT FALSE",
                "ALTER TABLE fever_readings ADD COLUMN seizure BOOLEAN NOT NULL DEFAULT FALSE",
                "ALTER TABLE newsletters ADD COLUMN target_age_min_years INTEGER",
                "ALTER TABLE newsletters ADD COLUMN target_age_max_years INTEGER",
            ]
            with db.engine.connect() as conn:
                for query in migrations:
                    try:
                        if db.engine.dialect.name == 'postgresql':
                            q = query.replace("ADD COLUMN", "ADD COLUMN IF NOT EXISTS")
                            conn.execute(text(q))
                        else:
                            conn.execute(text(query))
                    except Exception:
                        pass
                conn.commit()
            from models import Newsletter
            legacy_newsletters = Newsletter.query.filter(
                Newsletter.child_id.isnot(None),
                or_(
                    Newsletter.target_age_min_years.is_(None),
                    Newsletter.target_age_max_years.is_(None),
                ),
            ).all()
            for newsletter in legacy_newsletters:
                age_months = newsletter.child.age_months
                age_years = min(21, age_months // 12)
                newsletter.target_age_min_years = age_years
                newsletter.target_age_max_years = age_years
            if legacy_newsletters:
                db.session.commit()
        except Exception as e:
            app.logger.warning(f"Schema update notice: {e}")

        if db.engine.dialect.name == 'postgresql':
            _migrate_postgresql_nullable_fever_temperatures(db.engine)

    # Attach SocketIO to the app
    socketio.init_app(app)

    # Friendly handler for expired/invalid CSRF tokens (avoids raw 400 page)
    @app.errorhandler(CSRFError)
    def handle_csrf_error(e):
        flash('Your session has expired or the form was submitted twice. Please try again.', 'warning')
        referrer = request.referrer
        return redirect(referrer if referrer else '/')

    # Register WebSocket handlers
    from routes.chat import register_socket_events
    register_socket_events(socketio)

    @app.shell_context_processor
    def make_shell_context():
        from models import (User, ChildProfile, LearningModule, FeverReading,
                    RespiratoryEpisode, DiarrheaEpisode,
                            ClinicAccount, Clinic, ClinicSchedule, TimeSlot,
                            ClinicRegistration, ForumPost, ForumReply, ForumReport)
        return dict(
            db=db,
            User=User,
            ChildProfile=ChildProfile,
            LearningModule=LearningModule,
            FeverReading=FeverReading,
            RespiratoryEpisode=RespiratoryEpisode,
            DiarrheaEpisode=DiarrheaEpisode,
            ClinicAccount=ClinicAccount,
            Clinic=Clinic,
            ClinicSchedule=ClinicSchedule,
            TimeSlot=TimeSlot,
            ClinicRegistration=ClinicRegistration,
            ForumPost=ForumPost,
            ForumReply=ForumReply,
            ForumReport=ForumReport,
        )

    return app


if __name__ == '__main__':
    import os
    import sys
    import subprocess

    run_path = os.path.join(os.path.dirname(__file__), 'run.py')
    sys.exit(subprocess.call([sys.executable, run_path] + sys.argv[1:]))
