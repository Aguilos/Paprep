import os
import glob
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from app import create_app, db
from config import Config
from routes.symptoms import _reading_guidance
from models import (
    ChildProfile,
    CommonAilmentLog,
    DiarrheaEpisode,
    FeverReading,
    HealthChecklist,
    RespiratoryEpisode,
    User,
)
import services.news_service as news_service
from services.recommendation_engine import (
    METHODOLOGY_INFO,
    evaluate_safety_rules,
    extract_child_features,
    recommend_for_child,
    score_conditions,
)


def _fake_child(age_months=14, name='Mateo'):
    if age_months < 12:
        bracket = '0–12 months'
    elif age_months < 24:
        bracket = '1–2 years'
    elif age_months < 36:
        bracket = '2–3 years'
    else:
        bracket = '3–4 years'
    return SimpleNamespace(
        id=999,
        name=name,
        age_months=age_months,
        age_display=f'{age_months // 12} yr' if age_months >= 12 else f'{age_months} mo',
        age_bracket=bracket,
    )


class RecommendationScoringUnitTests(unittest.TestCase):
    def setUp(self):
        news_service._NEWS_CACHE.clear()

    def test_every_result_has_plain_reason_from_child_data_with_and_without_logs(self):
        now = datetime(2026, 12, 27, 12, 0, 0)
        child_no_logs = _fake_child(age_months=26, name='NoLogs')
        f_empty = extract_child_features(
            child_no_logs, now=now, fever_readings=[], resp_episodes=[],
            diarr_episodes=[], checklists=[], module_progress=[],
        )
        with patch.dict(os.environ, {'NEWS_API_KEY': ''}):
            res_empty = recommend_for_child(child_no_logs, topic='all', limit=6, features=f_empty)
        self.assertEqual(len(res_empty['articles']), 6)
        for art in res_empty['articles']:
            self.assertTrue(art['reason'])
            self.assertIn('age 2', art['reason'])
            self.assertTrue(
                art['reason'].startswith('no '),
                f"Expected child-log baseline reason, got: {art['reason']}",
            )

        child_cough = _fake_child(age_months=14, name='Lukas')
        cough_ep = SimpleNamespace(
            symptom_type='cough', severity='moderate', duration_days=2,
            fever_present=False, wheezing=False, difficulty_breathing=False,
            recorded_at=now - timedelta(hours=3),
        )
        f_cough = extract_child_features(
            child_cough, now=now, fever_readings=[], resp_episodes=[cough_ep],
            diarr_episodes=[], checklists=[], module_progress=[],
        )
        with patch.dict(os.environ, {'NEWS_API_KEY': ''}):
            res_cough = recommend_for_child(child_cough, topic='auto', limit=6, features=f_cough)
        for art in res_cough['articles']:
            self.assertTrue(art['reason'])
            self.assertIn('age 1', art['reason'])
        self.assertIn('cough for 2 days', res_cough['articles'][0]['reason'])

    def test_changing_symptoms_duration_severity_age_and_past_logs_shifts_scores(self):
        now = datetime(2026, 12, 27, 12, 0, 0)
        toddler = _fake_child(age_months=24, name='Mia')
        infant = _fake_child(age_months=8, name='MiaInfant')

        ep_mild_1d = SimpleNamespace(
            symptom_type='cough', severity='mild', duration_days=1,
            fever_present=False, wheezing=False, difficulty_breathing=False,
            recorded_at=now - timedelta(hours=2),
        )
        ep_mod_1d = SimpleNamespace(
            symptom_type='cough', severity='moderate', duration_days=1,
            fever_present=False, wheezing=False, difficulty_breathing=False,
            recorded_at=now - timedelta(hours=2),
        )
        ep_mod_5d = SimpleNamespace(
            symptom_type='cough', severity='moderate', duration_days=5,
            fever_present=False, wheezing=False, difficulty_breathing=False,
            recorded_at=now - timedelta(hours=2),
        )
        past_cough = SimpleNamespace(
            symptom_type='cough', severity='mild', duration_days=2,
            fever_present=False, wheezing=False, difficulty_breathing=False,
            recorded_at=now - timedelta(days=5),
        )

        s_mild_1d = score_conditions(extract_child_features(toddler, now=now, fever_readings=[], resp_episodes=[ep_mild_1d], diarr_episodes=[], checklists=[], module_progress=[]))['cough']['score']
        s_mod_1d = score_conditions(extract_child_features(toddler, now=now, fever_readings=[], resp_episodes=[ep_mod_1d], diarr_episodes=[], checklists=[], module_progress=[]))['cough']['score']
        s_mod_5d = score_conditions(extract_child_features(toddler, now=now, fever_readings=[], resp_episodes=[ep_mod_5d], diarr_episodes=[], checklists=[], module_progress=[]))['cough']['score']
        s_recurrent = score_conditions(extract_child_features(toddler, now=now, fever_readings=[], resp_episodes=[ep_mod_5d, past_cough], diarr_episodes=[], checklists=[], module_progress=[]))['cough']['score']
        s_infant = score_conditions(extract_child_features(infant, now=now, fever_readings=[], resp_episodes=[ep_mod_1d], diarr_episodes=[], checklists=[], module_progress=[]))['cough']['score']

        self.assertGreater(s_mod_1d, s_mild_1d)     # severity up -> score up
        self.assertGreater(s_mod_5d, s_mod_1d)      # duration up -> score up
        self.assertGreater(s_recurrent, s_mod_5d)   # past logs up -> score up
        self.assertGreater(s_infant, s_mod_1d)      # younger age vulnerability -> score up

        # Adding diarrhea symptom raises diarrhea condition score above baseline
        diarr_ep = SimpleNamespace(
            episodes_per_day=5, consistency='watery', blood_present=False,
            dehydration_signs='mild', duration_days=2, recorded_at=now - timedelta(hours=1),
        )
        s_diarr_none = score_conditions(extract_child_features(toddler, now=now, fever_readings=[], resp_episodes=[], diarr_episodes=[], checklists=[], module_progress=[]))['diarrhea']['score']
        s_diarr_active = score_conditions(extract_child_features(toddler, now=now, fever_readings=[], resp_episodes=[], diarr_episodes=[diarr_ep], checklists=[], module_progress=[]))['diarrhea']['score']
        self.assertGreater(s_diarr_active, s_diarr_none + 30.0)

    def test_two_children_same_age_different_logs_get_different_results_and_reasons(self):
        now = datetime(2026, 12, 27, 12, 0, 0)
        child_a = _fake_child(age_months=18, name='ChildA')
        child_b = _fake_child(age_months=18, name='ChildB')

        cough_ep = SimpleNamespace(
            symptom_type='cough', severity='moderate', duration_days=3,
            fever_present=False, wheezing=True, difficulty_breathing=False,
            recorded_at=now - timedelta(hours=2),
        )
        diarr_ep = SimpleNamespace(
            episodes_per_day=6, consistency='watery', blood_present=False,
            dehydration_signs='moderate', duration_days=3,
            recorded_at=now - timedelta(hours=2),
        )

        f_a = extract_child_features(child_a, now=now, fever_readings=[], resp_episodes=[cough_ep], diarr_episodes=[], checklists=[], module_progress=[])
        f_b = extract_child_features(child_b, now=now, fever_readings=[], resp_episodes=[], diarr_episodes=[diarr_ep], checklists=[], module_progress=[])

        with patch.dict(os.environ, {'NEWS_API_KEY': ''}):
            res_a = recommend_for_child(child_a, topic='auto', limit=6, features=f_a)
            res_b = recommend_for_child(child_b, topic='auto', limit=6, features=f_b)

        self.assertEqual(res_a['top_conditions'][0]['key'], 'cough')
        self.assertEqual(res_b['top_conditions'][0]['key'], 'diarrhea')
        self.assertNotEqual(
            [a['title'] for a in res_a['articles']],
            [a['title'] for a in res_b['articles']],
        )
        self.assertIn('cough for 3 days', res_a['articles'][0]['reason'])
        self.assertIn('diarrhea for 3 days', res_b['articles'][0]['reason'])

    def test_new_and_existing_fixed_emergency_rules_pin_above_scoring(self):
        now = datetime(2026, 12, 27, 12, 0, 0)
        child = _fake_child(age_months=14, name='Mateo')

        for field_name, expected_label in (
            ('non_blanching_rash', 'non-blanching rash'),
            ('bulging_soft_spot', 'bulging soft spot'),
            ('neck_stiffness', 'neck stiffness'),
            ('seizure', 'seizure'),
        ):
            kwargs = {
                'value_celsius': 38.2,
                'non_blanching_rash': False,
                'bulging_soft_spot': False,
                'neck_stiffness': False,
                'seizure': False,
                'recorded_at': now - timedelta(hours=1),
                field_name: True,
            }
            reading = SimpleNamespace(**kwargs)
            features = extract_child_features(
                child, now=now, fever_readings=[reading],
                resp_episodes=[], diarr_episodes=[], checklists=[], module_progress=[],
            )
            alert = evaluate_safety_rules(features)
            self.assertIsNotNone(alert, f'Expected safety alert for {field_name}')
            self.assertIn(expected_label, alert['summary'])

            with patch.dict(os.environ, {'NEWS_API_KEY': ''}):
                result = recommend_for_child(child, topic='all', limit=6, features=features)
            self.assertTrue(result['articles'][0]['is_safety_pinned'])
            self.assertIn('Emergency rule:', result['articles'][0]['reason'])

    def test_infant_age_guardrail_penalizes_honey_article(self):
        now = datetime(2026, 12, 27, 12, 0, 0)
        infant = _fake_child(age_months=8, name='Baby Leo')
        cough_ep = SimpleNamespace(
            symptom_type='cough', severity='mild', duration_days=2,
            fever_present=False, wheezing=False, difficulty_breathing=False,
            recorded_at=now - timedelta(hours=2),
        )
        features = extract_child_features(
            infant, now=now, fever_readings=[], resp_episodes=[cough_ep],
            diarr_episodes=[], checklists=[], module_progress=[],
        )
        with patch.dict(os.environ, {'NEWS_API_KEY': ''}):
            result = recommend_for_child(infant, topic='cough', limit=6, features=features)

        top_titles = [a['title'].lower() for a in result['articles'][:3]]
        self.assertFalse(any('honey' in t for t in top_titles))

    def test_checklist_assessment_hydration_gap_boosts_hydration_scoring(self):
        now = datetime(2026, 12, 27, 12, 0, 0)
        child = _fake_child(age_months=26, name='Sofia')
        checklist = SimpleNamespace(
            date=now.date(),
            get_checked=lambda: ['lunch', 'dinner'],
            notes='warm today',
        )
        features = extract_child_features(
            child, now=now, fever_readings=[], resp_episodes=[],
            diarr_episodes=[], checklists=[checklist], module_progress=[],
        )
        cond_scores = score_conditions(features)
        self.assertGreater(cond_scores['nutrition']['score'], 35.0)
        self.assertIn('missed hydration check', cond_scores['nutrition']['reason'])

    def test_temperature_free_warning_is_emergency_and_not_a_normal_temperature(self):
        now = datetime(2026, 12, 27, 12, 0, 0)
        child = _fake_child(age_months=14)
        warning = SimpleNamespace(
            value_celsius=None,
            seizure=True,
            non_blanching_rash=False,
            bulging_soft_spot=False,
            neck_stiffness=False,
            recorded_at=now - timedelta(hours=1),
        )
        features = extract_child_features(
            child, now=now, fever_readings=[warning], resp_episodes=[],
            diarr_episodes=[], checklists=[], module_progress=[],
        )
        with patch.dict(os.environ, {'NEWS_API_KEY': ''}):
            result = recommend_for_child(child, topic='auto', limit=6, features=features)
        self.assertTrue(result['safety_alert']['is_emergency'])
        self.assertIn('seizure', result['safety_alert']['summary'])
        self.assertIn('no temperature recorded', result['top_conditions'][0]['reason'])
        guidance = _reading_guidance(child, [warning], now=now)
        self.assertEqual(guidance['severity'], 'emergency')

    def test_existing_fever_and_blood_in_stool_rules_remain_emergency(self):
        now = datetime(2026, 12, 27, 12, 0, 0)
        infant = _fake_child(age_months=2)
        infant_fever = SimpleNamespace(
            value_celsius=38.2, recorded_at=now - timedelta(hours=1),
            non_blanching_rash=False, bulging_soft_spot=False,
            neck_stiffness=False, seizure=False,
        )
        infant_features = extract_child_features(
            infant, now=now, fever_readings=[infant_fever], resp_episodes=[],
            diarr_episodes=[], checklists=[], module_progress=[],
        )
        self.assertIn('infant under 3 months', evaluate_safety_rules(infant_features)['summary'])

        child = _fake_child(age_months=36)
        high_fever = SimpleNamespace(
            value_celsius=40.0, recorded_at=now - timedelta(hours=1),
            non_blanching_rash=False, bulging_soft_spot=False,
            neck_stiffness=False, seizure=False,
        )
        fever_features = extract_child_features(
            child, now=now, fever_readings=[high_fever], resp_episodes=[],
            diarr_episodes=[], checklists=[], module_progress=[],
        )
        self.assertIn(
            'very high fever 40.0°C',
            evaluate_safety_rules(fever_features)['summary'],
        )

        bloody_diarrhea = SimpleNamespace(
            episodes_per_day=2, consistency='loose', blood_present=True,
            dehydration_signs='none', duration_days=1,
            recorded_at=now - timedelta(hours=1),
        )
        diarrhea_features = extract_child_features(
            child, now=now, fever_readings=[], resp_episodes=[],
            diarr_episodes=[bloody_diarrhea], checklists=[], module_progress=[],
        )
        self.assertIn('blood in stool', evaluate_safety_rules(diarrhea_features)['summary'])

    def test_postgresql_nullable_migration_is_repeatable(self):
        from app import _migrate_postgresql_nullable_fever_temperatures

        class FakeConnection:
            def __init__(self):
                self.statements = []

            def execute(self, statement):
                self.statements.append(str(statement))

        class FakeTransaction:
            def __init__(self, connection):
                self.connection = connection

            def __enter__(self):
                return self.connection

            def __exit__(self, exc_type, exc_value, traceback):
                return False

        class FakeEngine:
            def __init__(self):
                self.connection = FakeConnection()

            def begin(self):
                return FakeTransaction(self.connection)

        engine = FakeEngine()
        _migrate_postgresql_nullable_fever_temperatures(engine)
        first_run = list(engine.connection.statements)
        _migrate_postgresql_nullable_fever_temperatures(engine)
        self.assertEqual(engine.connection.statements, first_run * 2)
        self.assertEqual(len(first_run), 3)
        self.assertTrue(all('DROP NOT NULL' in statement for statement in first_run))

    def test_postgresql_common_ailment_rls_migration_is_repeatable(self):
        from app import _migrate_postgresql_common_ailment_rls

        class FakeResult:
            def __init__(self, rows=()):
                self.rows = list(rows)

            def first(self):
                return self.rows[0] if self.rows else None

            def all(self):
                return self.rows

            def scalar(self):
                return self.rows[0][0] if self.rows else None

        class FakeConnection:
            def __init__(self):
                self.statements = []
                self.policies = set()

            def execute(self, statement, params=None):
                sql = str(statement)
                self.statements.append(sql)
                if 'SELECT 1 FROM pg_roles' in sql:
                    return FakeResult([(1,)])
                if 'pg_has_role' in sql:
                    return FakeResult([(True,)])
                if 'SELECT policyname FROM pg_policies' in sql:
                    return FakeResult([(name,) for name in sorted(self.policies)])
                if 'CREATE POLICY' in sql:
                    policy_name = sql.split('CREATE POLICY', 1)[1].split()[0]
                    self.policies.add(policy_name)
                return FakeResult()

            def exec_driver_sql(self, statement):
                self.statements.append(statement)
                return FakeResult()

        class FakeTransaction:
            def __init__(self, connection):
                self.connection = connection

            def __enter__(self):
                return self.connection

            def __exit__(self, exc_type, exc_value, traceback):
                return False

        class FakeEngine:
            def __init__(self):
                self.connection = FakeConnection()

            def begin(self):
                return FakeTransaction(self.connection)

        engine = FakeEngine()
        _migrate_postgresql_common_ailment_rls(engine)
        _migrate_postgresql_common_ailment_rls(engine)

        statements = engine.connection.statements
        self.assertIn(
            'ALTER TABLE public.common_ailment_logs FORCE ROW LEVEL SECURITY',
            statements,
        )
        self.assertIn(
            'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE '
            'public.common_ailment_logs TO authenticated',
            statements,
        )
        self.assertIn(
            'GRANT USAGE ON SEQUENCE '
            'public.common_ailment_logs_id_seq TO authenticated',
            statements,
        )
        self.assertIn(
            'ALTER POLICY common_ailment_logs_parent_access '
            'ON public.common_ailment_logs TO authenticated',
            statements,
        )
        self.assertIn(
            'ALTER POLICY common_ailment_logs_clinic_read '
            'ON public.common_ailment_logs TO authenticated',
            statements,
        )
        self.assertEqual(
            sum('CREATE POLICY' in statement for statement in statements),
            2,
        )
        self.assertEqual(
            engine.connection.policies,
            {
                'common_ailment_logs_parent_access',
                'common_ailment_logs_clinic_read',
            },
        )


class RecommendationIntegrationAndMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fd, cls.db_path = tempfile.mkstemp(suffix='.sqlite')
        os.close(fd)
        cls.original_uri = Config.SQLALCHEMY_DATABASE_URI
        cls.original_options = Config.SQLALCHEMY_ENGINE_OPTIONS
        Config.SQLALCHEMY_DATABASE_URI = f'sqlite:///{cls.db_path}'
        Config.SQLALCHEMY_ENGINE_OPTIONS = {
            key: value for key, value in cls.original_options.items()
            if key != 'connect_args'
        }
        cls.app = create_app()
        cls.app.config['WTF_CSRF_ENABLED'] = False
        with cls.app.app_context():
            db.drop_all()
            db.create_all()
            user = User(email='rec-test@example.com', first_name='Ana', last_name='Reyes')
            user.set_password('password123')
            child = ChildProfile(
                name='Marco',
                date_of_birth=date.today() - timedelta(days=420),  # ~14 months (age 1)
            )
            user.children.append(child)
            db.session.add(user)
            db.session.commit()
            cls.child_id = child.id

    @classmethod
    def tearDownClass(cls):
        with cls.app.app_context():
            db.session.remove()
            db.engine.dispose()
        if os.path.exists(cls.db_path):
            os.remove(cls.db_path)
        Config.SQLALCHEMY_DATABASE_URI = cls.original_uri
        Config.SQLALCHEMY_ENGINE_OPTIONS = cls.original_options

    def setUp(self):
        news_service._NEWS_CACHE.clear()
        with self.app.app_context():
            FeverReading.query.delete()
            CommonAilmentLog.query.delete()
            RespiratoryEpisode.query.delete()
            DiarrheaEpisode.query.delete()
            HealthChecklist.query.delete()
            db.session.commit()
        self.client = self.app.test_client()
        self.client.post('/auth/login', data={'email': 'rec-test@example.com', 'password': 'password123'})
        with self.client.session_transaction() as sess:
            sess['active_child_id'] = self.child_id

    def test_parent_symptom_and_new_red_flag_form_inputs_update_recommendations(self):
        with patch.dict(os.environ, {'NEWS_API_KEY': ''}):
            post_resp = self.client.post('/fever-tracker', data={
                '_form_type': 'cough',
                'symptom_type': 'cough',
                'severity': 'moderate',
                'duration_days': '2',
            }, follow_redirects=True)
            self.assertEqual(post_resp.status_code, 200)
            self.assertIn(b'Safety-Gated Multi-Factor Weighted Scoring', post_resp.data)
            self.assertIn(b'cough for 2 days', post_resp.data)

            dash = self.client.get('/dashboard')
            self.assertEqual(dash.status_code, 200)
            self.assertIn(b'cough for 2 days (moderate), age 1', dash.data)

            api_resp = self.client.get('/api/recommendations?topic=auto')
            self.assertEqual(api_resp.status_code, 200)
            payload = api_resp.get_json()
            self.assertTrue(payload['ok'])
            self.assertEqual(payload['top_conditions'][0]['key'], 'cough')
            self.assertIn('cough for 2 days', payload['articles'][0]['reason'])
            self.assertIn('score_breakdown', payload['articles'][0])
            self.assertGreater(payload['articles'][0]['score_breakdown']['condition'], 0)

            breathing_resp = self.client.post('/fever-tracker', data={
                '_form_type': 'cough',
                'symptom_type': 'cough',
                'severity': 'severe',
                'duration_days': '3',
                'difficulty_breathing': 'on',
            })
            self.assertEqual(breathing_resp.status_code, 302)
            breathing_api = self.client.get('/api/recommendations?topic=auto').get_json()
            self.assertTrue(breathing_api['safety_alert']['is_emergency'])
            self.assertTrue(breathing_api['articles'][0]['is_safety_pinned'])
            self.assertIn('difficulty breathing', breathing_api['safety_alert']['summary'])

            # Submit fever form with new red-flag checkboxes (non-blanching rash + neck stiffness)
            rf_resp = self.client.post('/fever-tracker', data={
                '_form_type': 'fever',
                'value': '38.3',
                'unit': 'C',
                'non_blanching_rash': 'on',
                'neck_stiffness': 'on',
            }, follow_redirects=True)
            self.assertEqual(rf_resp.status_code, 200)
            self.assertIn(b'Emergency warning signs reported', rf_resp.data)
            self.assertIn(b'non-blanching rash', rf_resp.data)
            self.assertIn(b'neck stiffness', rf_resp.data)
            self.assertIn(b'seek emergency care now', rf_resp.data)

            emerg_api = self.client.get('/api/recommendations?topic=auto').get_json()
            self.assertIsNotNone(emerg_api['safety_alert'])
            self.assertTrue(emerg_api['safety_alert']['is_emergency'])
            self.assertIn('non-blanching rash', emerg_api['safety_alert']['summary'])
            self.assertTrue(emerg_api['articles'][0]['is_safety_pinned'])

    def test_unified_checklist_drives_api_reasons_and_score_breakdown(self):
        response = self.client.post('/fever-tracker', data={
            '_form_type': 'common_ailment',
            'submission_token': '77777777-7777-4777-8777-777777777777',
            'symptoms': ['cough', 'runny_stuffy_nose'],
            'severity': 'moderate',
            'duration_days': '2',
            'value': '',
            'unit': 'C',
            'dehydration_signs': 'none',
        }, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Care topics that may be related', response.data)
        self.assertIn(b'May be related to', response.data)

        with patch.dict(os.environ, {'NEWS_API_KEY': ''}):
            payload = self.client.get('/api/recommendations?topic=auto').get_json()
        self.assertTrue(payload['ok'])
        top_condition_keys = {
            condition['key'] for condition in payload['top_conditions']
        }
        self.assertTrue({'cough', 'colds'}.issubset(top_condition_keys))
        self.assertIn('for 2 days', payload['articles'][0]['reason'])
        self.assertIn('age 1', payload['articles'][0]['reason'])
        breakdown = payload['articles'][0]['score_breakdown']
        self.assertGreater(breakdown['condition'], 0)
        self.assertIn('age_fit', breakdown)
        self.assertIn('symptoms', breakdown)
        self.assertIn('severity', breakdown)
        self.assertIn('duration', breakdown)
        self.assertIn('past_logs', breakdown)

    def _assert_non_fever_form_warning_sign_triggers_emergency(
        self, form_data, warning_field, warning_label
    ):
        response = self.client.post(
            '/fever-tracker', data=form_data, follow_redirects=True
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Emergency Safety Rule Triggered', response.data)

        with self.app.app_context():
            warning = FeverReading.query.filter_by(**{warning_field: True}).one()
            self.assertIsNone(warning.value)
            self.assertIsNone(warning.unit)
            self.assertIsNone(warning.value_celsius)

        result = self.client.get('/api/recommendations?topic=auto').get_json()
        self.assertTrue(result['safety_alert']['is_emergency'])
        self.assertIn(warning_label, result['safety_alert']['summary'])
        self.assertTrue(result['articles'][0]['is_safety_pinned'])

    def test_cough_form_saves_warning_sign_and_triggers_emergency(self):
        self._assert_non_fever_form_warning_sign_triggers_emergency({
            '_form_type': 'cough',
            'symptom_type': 'cough',
            'severity': 'moderate',
            'duration_days': '2',
            'seizure': 'on',
        }, 'seizure', 'seizure')

    def test_colds_form_saves_warning_sign_and_triggers_emergency(self):
        self._assert_non_fever_form_warning_sign_triggers_emergency({
            '_form_type': 'cough',
            'symptom_type': 'runny/stuffy nose',
            'severity': 'mild',
            'duration_days': '1',
            'non_blanching_rash': 'on',
        }, 'non_blanching_rash', 'non-blanching rash')

    def test_diarrhea_form_saves_warning_sign_and_triggers_emergency(self):
        self._assert_non_fever_form_warning_sign_triggers_emergency({
            '_form_type': 'diarrhea',
            'episodes_per_day': '2',
            'consistency': 'loose',
            'dehydration_signs': 'none',
            'duration_days': '1',
            'neck_stiffness': 'on',
        }, 'neck_stiffness', 'neck stiffness')

    def test_warning_sign_checkbox_ids_are_unique_in_the_unified_tracker_form(self):
        page = self.client.get('/fever-tracker')
        self.assertEqual(page.status_code, 200)
        for field in (
            'non_blanching_rash',
            'bulging_soft_spot',
            'neck_stiffness',
            'seizure',
        ):
            control_id = f'warning_{field}'
            self.assertEqual(
                page.data.count(f'id="{control_id}"'.encode()),
                1,
            )
            self.assertIn(f'for="{control_id}"'.encode(), page.data)
            self.assertIn(
                f'name="symptoms" value="{field}"'.encode(),
                page.data,
            )

    def test_temperature_is_optional_only_for_warning_signs_and_api_accepts_it(self):
        blank_without_sign = self.client.post('/fever-tracker', data={
            '_form_type': 'fever',
            'value': '',
        }, follow_redirects=True)
        self.assertEqual(blank_without_sign.status_code, 200)
        self.assertIn(
            b'Enter a valid temperature, or select at least one emergency warning sign.',
            blank_without_sign.data,
        )
        with self.app.app_context():
            self.assertEqual(FeverReading.query.count(), 0)

        saved = self.client.post('/fever-tracker', data={
            '_form_type': 'fever',
            'value': '',
            'seizure': 'on',
        }, follow_redirects=True)
        self.assertEqual(saved.status_code, 200)
        self.assertIn(b'No temperature recorded', saved.data)
        with self.app.app_context():
            reading = FeverReading.query.one()
            self.assertIsNone(reading.value)
            self.assertIsNone(reading.unit)
            self.assertIsNone(reading.value_celsius)
            self.assertTrue(reading.seizure)

        api_saved = self.client.post('/api/fever/readings', json={'neck_stiffness': True})
        self.assertEqual(api_saved.status_code, 201)
        api_readings = self.client.get('/api/fever/readings').get_json()['readings']
        self.assertIsNone(api_readings[0]['value'])
        self.assertIsNone(api_readings[0]['unit'])
        alert = self.client.get('/api/recommendations?topic=auto').get_json()['safety_alert']
        self.assertIn('seizure', alert['summary'])
        self.assertIn('neck stiffness', alert['summary'])
        api_rejected = self.client.post('/api/fever/readings', json={})
        self.assertEqual(api_rejected.status_code, 400)
        with self.app.app_context():
            self.assertEqual(FeverReading.query.count(), 2)

    def test_warning_sign_persists_across_later_normal_entries_for_72_hours(self):
        now = datetime.utcnow()
        with self.app.app_context():
            db.session.add(FeverReading(
                child_id=self.child_id,
                value=None,
                unit=None,
                value_celsius=None,
                seizure=True,
                recorded_at=now - timedelta(hours=71),
            ))
            db.session.add_all([
                FeverReading(
                    child_id=self.child_id,
                    value=36.5,
                    unit='C',
                    value_celsius=36.5,
                    recorded_at=now - timedelta(minutes=30 + index),
                )
                for index in range(31)
            ])
            db.session.commit()

        tracker = self.client.get('/fever-tracker')
        self.assertIn(b'Emergency warning signs reported', tracker.data)
        self.assertIn(b'seizure', tracker.data)
        dashboard = self.client.get('/api/recommendations?topic=auto').get_json()
        self.assertTrue(dashboard['safety_alert']['is_emergency'])
        self.assertIn('seizure', dashboard['safety_alert']['summary'])
        dashboard_page = self.client.get('/dashboard')
        self.assertIn(b'Emergency Safety Rule Triggered', dashboard_page.data)

        with self.app.app_context():
            warning = FeverReading.query.filter_by(seizure=True).one()
            warning.recorded_at = datetime.utcnow() - timedelta(hours=73)
            db.session.commit()
        expired_tracker = self.client.get('/fever-tracker')
        self.assertNotIn(b'Emergency warning signs reported', expired_tracker.data)
        expired_api = self.client.get('/api/recommendations?topic=auto').get_json()
        self.assertIsNone(expired_api['safety_alert'])

    def test_emergency_temperature_persists_after_later_normal_reading_until_72_hours(self):
        now = datetime.utcnow()
        with self.app.app_context():
            high_reading = FeverReading(
                child_id=self.child_id,
                value=40.0,
                unit='C',
                value_celsius=40.0,
                recorded_at=now - timedelta(hours=71),
            )
            db.session.add_all([
                high_reading,
                FeverReading(
                    child_id=self.child_id,
                    value=36.5,
                    unit='C',
                    value_celsius=36.5,
                    recorded_at=now - timedelta(minutes=30),
                ),
            ])
            db.session.commit()

        dashboard = self.client.get('/api/recommendations?topic=auto').get_json()
        self.assertIn('very high fever 40.0°C', dashboard['safety_alert']['summary'])
        tracker = self.client.get('/fever-tracker')
        self.assertIn(b'Emergency temperature reading', tracker.data)

        with self.app.app_context():
            high_reading = FeverReading.query.filter_by(value_celsius=40.0).one()
            high_reading.recorded_at = datetime.utcnow() - timedelta(hours=73)
            db.session.commit()
        expired_dashboard = self.client.get('/api/recommendations?topic=auto').get_json()
        self.assertIsNone(expired_dashboard['safety_alert'])
        expired_tracker = self.client.get('/fever-tracker')
        self.assertNotIn(b'Emergency temperature reading', expired_tracker.data)

    def test_startup_sqlite_rebuild_preserves_schema_data_and_creates_backup(self):
        fd, mig_db = tempfile.mkstemp(suffix='.sqlite')
        os.close(fd)
        saved_uri = Config.SQLALCHEMY_DATABASE_URI
        saved_options = Config.SQLALCHEMY_ENGINE_OPTIONS
        backup_paths = []
        try:
            conn = sqlite3.connect(mig_db)
            conn.execute('CREATE TABLE child_profiles (id INTEGER PRIMARY KEY)')
            conn.execute('INSERT INTO child_profiles (id) VALUES (1)')
            conn.execute('''
                CREATE TABLE fever_readings (
                    id INTEGER PRIMARY KEY,
                    child_id INTEGER NOT NULL REFERENCES child_profiles(id),
                    value FLOAT NOT NULL,
                    unit VARCHAR(2) NOT NULL,
                    value_celsius FLOAT NOT NULL,
                    method VARCHAR(20),
                    non_blanching_rash BOOLEAN NOT NULL DEFAULT FALSE,
                    bulging_soft_spot BOOLEAN NOT NULL DEFAULT FALSE,
                    neck_stiffness BOOLEAN NOT NULL DEFAULT FALSE,
                    seizure BOOLEAN NOT NULL DEFAULT FALSE,
                    recorded_at DATETIME NOT NULL,
                    created_at DATETIME NOT NULL
                )
            ''')
            conn.execute('CREATE INDEX ix_fever_readings_child_id ON fever_readings(child_id)')
            conn.execute('CREATE TABLE fever_audit (reading_id INTEGER, new_value FLOAT)')
            conn.execute('''
                CREATE TABLE fever_notes (
                    id INTEGER PRIMARY KEY,
                    reading_id INTEGER NOT NULL REFERENCES fever_readings(id),
                    note TEXT
                )
            ''')
            conn.execute('''
                CREATE TRIGGER fever_reading_update_audit
                AFTER UPDATE OF value ON fever_readings
                BEGIN
                    INSERT INTO fever_audit (reading_id, new_value) VALUES (NEW.id, NEW.value);
                END
            ''')
            conn.executemany('''
                INSERT INTO fever_readings (
                    id, child_id, value, unit, value_celsius, method, seizure,
                    recorded_at, created_at
                )
                VALUES (?, 1, ?, 'C', ?, 'oral', ?, '2026-12-27 08:00:00', '2026-12-27 08:00:00')
            ''', [(1, 38.4, 38.4, 0), (2, 39.1, 39.1, 1)])
            conn.execute('INSERT INTO fever_notes (id, reading_id, note) VALUES (1, 1, "kept")')
            rows_before = conn.execute('SELECT COUNT(*) FROM fever_readings').fetchone()[0]
            row_snapshot = conn.execute(
                'SELECT id, child_id, value, unit, value_celsius, seizure FROM fever_readings ORDER BY id'
            ).fetchall()
            conn.commit()
            conn.close()
            self.assertEqual(rows_before, 2)

            Config.SQLALCHEMY_DATABASE_URI = f'sqlite:///{mig_db}'
            Config.SQLALCHEMY_ENGINE_OPTIONS = {
                k: v for k, v in saved_options.items() if k != 'connect_args'
            }

            app1 = create_app()
            with app1.app_context():
                with db.engine.connect() as engine_connection:
                    actual_db_path = engine_connection.exec_driver_sql(
                        'PRAGMA database_list'
                    ).fetchone()[2]
                    migrated_value = {
                        col[1]: col[3]
                        for col in engine_connection.exec_driver_sql(
                            'PRAGMA table_info(fever_readings)'
                        ).fetchall()
                    }['value']
                db.engine.dispose()
            self.assertEqual(os.path.normcase(os.path.abspath(actual_db_path)), os.path.normcase(mig_db))
            self.assertEqual(migrated_value, 0)
            backup_paths = glob.glob(mig_db + '.before-fever-nullable-*.bak')
            self.assertEqual(len(backup_paths), 1)

            backup_conn = sqlite3.connect(backup_paths[0])
            backup_cols = {
                col[1]: col
                for col in backup_conn.execute('PRAGMA table_info(fever_readings)').fetchall()
            }
            self.assertEqual(backup_cols['value'][3], 1)
            self.assertEqual(
                backup_conn.execute('SELECT COUNT(*) FROM fever_readings').fetchone()[0],
                rows_before,
            )
            backup_conn.close()

            app2 = create_app()
            with app2.app_context():
                db.engine.dispose()
            self.assertEqual(glob.glob(mig_db + '.before-fever-nullable-*.bak'), backup_paths)

            conn = sqlite3.connect(mig_db)
            conn.execute('PRAGMA foreign_keys=ON')
            cols = {col[1]: col for col in conn.execute('PRAGMA table_info(fever_readings)').fetchall()}
            for col in ('value', 'unit', 'value_celsius'):
                self.assertEqual(cols[col][3], 0, f'{col} should allow NULL')
            for col in ('non_blanching_rash', 'bulging_soft_spot', 'neck_stiffness', 'seizure'):
                self.assertEqual(cols[col][3], 1, f'{col} should remain NOT NULL')
                self.assertEqual(str(cols[col][4]).upper(), 'FALSE')
            self.assertEqual(
                conn.execute('SELECT COUNT(*) FROM fever_readings').fetchone()[0],
                rows_before,
            )
            self.assertEqual(
                conn.execute(
                    'SELECT id, child_id, value, unit, value_celsius, seizure FROM fever_readings ORDER BY id'
                ).fetchall(),
                row_snapshot,
            )
            self.assertTrue(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='index' AND name='ix_fever_readings_child_id'"
            ).fetchone())
            self.assertTrue(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='trigger' AND name='fever_reading_update_audit'"
            ).fetchone())
            self.assertEqual(
                conn.execute('PRAGMA foreign_key_list(fever_readings)').fetchone()[2],
                'child_profiles',
            )
            self.assertEqual(
                conn.execute('PRAGMA foreign_key_list(fever_notes)').fetchone()[2],
                'fever_readings',
            )
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM fever_notes').fetchone()[0], 1)
            conn.execute('UPDATE fever_readings SET value=38.6 WHERE id=1')
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM fever_audit').fetchone()[0], 1)
            self.assertEqual(conn.execute('PRAGMA foreign_key_check').fetchall(), [])
            conn.close()
        finally:
            Config.SQLALCHEMY_DATABASE_URI = saved_uri
            Config.SQLALCHEMY_ENGINE_OPTIONS = saved_options
            if os.path.exists(mig_db):
                os.remove(mig_db)
            for backup_path in backup_paths + glob.glob(mig_db + '.before-fever-nullable-*.bak'):
                if os.path.exists(backup_path):
                    os.remove(backup_path)


if __name__ == '__main__':
    unittest.main()
