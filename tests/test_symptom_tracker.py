import os
import tempfile
import unittest
from datetime import date, datetime, timedelta
from types import SimpleNamespace

_db_file = tempfile.NamedTemporaryFile(suffix='.sqlite', delete=False)
_db_file.close()
os.environ['DATABASE_URL'] = f'sqlite:///{_db_file.name}'

from app import create_app, db
from models import (
    ChildProfile,
    CommonAilmentLog,
    DiarrheaEpisode,
    FeverReading,
    RespiratoryEpisode,
    User,
)
from routes.symptoms import (
    _common_ailment_guidance,
    _diarrhea_guidance,
    _respiratory_guidance,
)
from services.recommendation_engine import (
    evaluate_safety_rules,
    extract_child_features,
)


class SymptomTrackerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config['WTF_CSRF_ENABLED'] = False
        with cls.app.app_context():
            db.drop_all()
            db.create_all()
            user = User(email='symptoms@example.com', first_name='Test', last_name='Parent')
            user.set_password('password123')
            user.children.extend([
                ChildProfile(name='Child One', date_of_birth=date(2022, 1, 1)),
                ChildProfile(name='Child Two', date_of_birth=date(2023, 1, 1)),
            ])
            db.session.add(user)
            db.session.commit()
            cls.user_id = user.id
            cls.child_one_id = user.children[0].id
            cls.child_two_id = user.children[1].id

    def setUp(self):
        with self.app.app_context():
            for model in (
                CommonAilmentLog,
                DiarrheaEpisode,
                FeverReading,
                RespiratoryEpisode,
            ):
                model.query.delete()
            db.session.commit()
        self.client = self.app.test_client()
        self.client.post('/auth/login', data={'email': 'symptoms@example.com', 'password': 'password123'})
        with self.client.session_transaction() as session:
            session['active_child_id'] = self.child_one_id

    def _submit_common_ailment(self, symptoms, token, **extra):
        data = {
            '_form_type': 'common_ailment',
            'submission_token': token,
            'symptoms': symptoms,
            'severity': 'moderate',
            'duration_days': '2',
            'value': '',
            'unit': 'C',
            'dehydration_signs': 'none',
        }
        data.update(extra)
        return self.client.post(
            '/fever-tracker', data=data, follow_redirects=True
        )

    def test_cough_cold_entry_creation_and_emergency_guidance(self):
        response = self.client.post('/fever-tracker', data={
            '_form_type': 'cough',
            'symptom_type': 'cough', 'severity': 'moderate', 'duration_days': '1',
            'difficulty_breathing': 'on',
        })
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            episode = RespiratoryEpisode.query.one()
            self.assertEqual(episode.child_id, self.child_one_id)
            self.assertEqual(_respiratory_guidance(episode)['severity'], 'emergency')

    def test_diarrhea_entry_creation_and_emergency_guidance(self):
        response = self.client.post('/fever-tracker', data={
            '_form_type': 'diarrhea',
            'episodes_per_day': '2', 'consistency': 'watery',
            'dehydration_signs': 'none', 'duration_days': '1', 'blood_present': 'on',
        })
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            episode = DiarrheaEpisode.query.one()
            self.assertEqual(episode.child_id, self.child_one_id)
            self.assertEqual(_diarrhea_guidance(episode)['severity'], 'emergency')

    def test_guidance_thresholds(self):
        with self.app.app_context():
            respiratory = RespiratoryEpisode(severity='mild', duration_days=1, difficulty_breathing=False, wheezing=False, fever_present=False)
            self.assertEqual(_respiratory_guidance(respiratory)['severity'], 'general')
            respiratory.wheezing = True
            self.assertEqual(_respiratory_guidance(respiratory)['severity'], 'high')
            diarrhea = DiarrheaEpisode(episodes_per_day=3, consistency='loose', dehydration_signs='none', duration_days=1, blood_present=False)
            self.assertEqual(_diarrhea_guidance(diarrhea)['severity'], 'monitor')
            diarrhea.dehydration_signs = 'moderate'
            self.assertEqual(_diarrhea_guidance(diarrhea)['severity'], 'high')

    def test_entries_are_isolated_to_active_child(self):
        with self.app.app_context():
            db.session.add(RespiratoryEpisode(
                child_id=self.child_one_id, symptom_type='cough', severity='mild', duration_days=1,
            ))
            db.session.commit()
        with self.client.session_transaction() as session:
            session['active_child_id'] = self.child_two_id
        # /cough-cold-tracker now redirects to /fever-tracker?tab=cough
        response = self.client.get('/fever-tracker', query_string={'tab': 'cough'})
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'No symptoms or temperature readings have been logged.', response.data)
        with self.app.app_context():
            self.assertEqual(RespiratoryEpisode.query.filter_by(child_id=self.child_two_id).count(), 0)

    def test_unified_checklist_saves_multiple_symptoms_once_and_keeps_blank_temperature_unknown(self):
        response = self._submit_common_ailment(
            ['fever', 'cough'],
            '11111111-1111-4111-8111-111111111111',
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Guidance for this report', response.data)

        with self.app.app_context():
            child = db.session.get(ChildProfile, self.child_one_id)
            logs = CommonAilmentLog.query.filter_by(child_id=child.id).all()
            self.assertEqual(len(logs), 1)
            log = logs[0]
            self.assertEqual(set(log.symptoms), {'fever', 'cough'})
            self.assertEqual(log.duration_days, 2)
            self.assertEqual(log.severity, 'moderate')
            self.assertIsNone(log.value)
            self.assertIsNone(log.unit)
            self.assertIsNone(log.value_celsius)
            self.assertEqual(FeverReading.query.count(), 0)
            self.assertEqual(RespiratoryEpisode.query.count(), 0)
            features = extract_child_features(
                child,
                now=datetime.utcnow(),
                fever_readings=[],
                resp_episodes=[],
                diarr_episodes=[],
                common_ailment_logs=logs,
                checklists=[],
                module_progress=[],
            )
            self.assertEqual(features['illness_log_count_14d'], 1)
            self.assertEqual(features['cough']['count_14d'], 1)
            self.assertEqual(features['fever']['count_14d'], 1)
            self.assertIsNone(features['fever']['latest_temperature'])

    def test_repeated_submission_token_does_not_create_a_second_log(self):
        token = '22222222-2222-4222-8222-222222222222'
        first = self._submit_common_ailment(['cough'], token)
        second = self._submit_common_ailment(['cough'], token)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        with self.app.app_context():
            self.assertEqual(
                CommonAilmentLog.query.filter_by(child_id=self.child_one_id).count(),
                1,
            )

    def test_cold_and_breathing_difficulty_inputs_are_saved_and_emergency_pinned(self):
        page = self.client.get('/fever-tracker')
        self.assertIn(b'value="runny_stuffy_nose"', page.data)
        response = self._submit_common_ailment(
            ['runny_stuffy_nose', 'cough', 'difficulty_breathing'],
            '33333333-3333-4333-8333-333333333333',
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Emergency Safety Rule Triggered', response.data)
        with self.app.app_context():
            log = CommonAilmentLog.query.one()
            self.assertTrue(log.has_symptom('runny_stuffy_nose'))
            self.assertTrue(log.difficulty_breathing)

        result = self.client.get('/api/recommendations?topic=auto').get_json()
        self.assertTrue(result['safety_alert']['is_emergency'])
        self.assertIn('difficulty breathing', result['safety_alert']['summary'])
        self.assertTrue(result['articles'][0]['is_safety_pinned'])

    def test_blood_in_stool_and_severe_dehydration_trigger_emergency(self):
        response = self._submit_common_ailment(
            ['diarrhea', 'blood_in_stool'],
            '44444444-4444-4444-8444-444444444444',
            dehydration_signs='severe',
            diarrhea_episodes_per_day='6',
            diarrhea_consistency='watery',
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Emergency Safety Rule Triggered', response.data)
        with self.app.app_context():
            log = CommonAilmentLog.query.one()
            self.assertTrue(log.blood_present)
            self.assertEqual(log.dehydration_signs, 'severe')
            features = extract_child_features(
                db.session.get(ChildProfile, self.child_one_id),
                now=datetime.utcnow(),
                fever_readings=[],
                resp_episodes=[],
                diarr_episodes=[],
                common_ailment_logs=[log],
                checklists=[],
                module_progress=[],
            )
            alert = evaluate_safety_rules(features)
            self.assertIn('blood in stool', alert['summary'])
            self.assertIn('severe dehydration', alert['summary'])

    def test_active_warning_survives_later_blank_report_and_expires_after_72_hours(self):
        self._submit_common_ailment(
            ['seizure'],
            '55555555-5555-4555-8555-555555555555',
        )
        self._submit_common_ailment(
            ['cough'],
            '66666666-6666-4666-8666-666666666666',
        )
        dashboard = self.client.get('/api/recommendations?topic=auto').get_json()
        self.assertTrue(dashboard['safety_alert']['is_emergency'])
        self.assertIn('seizure', dashboard['safety_alert']['summary'])
        tracker = self.client.get('/fever-tracker')
        self.assertIn(b'Emergency Safety Rule Triggered', tracker.data)

        with self.app.app_context():
            warning = next(
                log for log in CommonAilmentLog.query.all()
                if log.has_symptom('seizure')
            )
            warning.recorded_at = datetime.utcnow() - timedelta(hours=73)
            db.session.commit()
        expired = self.client.get('/api/recommendations?topic=auto').get_json()
        self.assertIsNone(expired['safety_alert'])
        self.assertNotIn(
            b'Emergency Safety Rule Triggered',
            self.client.get('/fever-tracker').data,
        )

    def test_fever_and_continuous_crying_in_separate_reports_trigger_urgent_guidance(self):
        now = datetime.utcnow()
        fever_token = '77777777-7777-4777-8777-777777777777'
        crying_token = '88888888-8888-4888-8888-888888888888'
        fever_response = self._submit_common_ailment(
            ['fever'],
            fever_token,
            recorded_at=(now - timedelta(hours=71)).isoformat(),
        )
        self.assertEqual(fever_response.status_code, 200)

        crying_response = self._submit_common_ailment(
            ['continuous_crying'],
            crying_token,
            recorded_at=now.isoformat(),
        )
        self.assertEqual(crying_response.status_code, 200)
        self.assertIn(
            b'Continuous crying with fever needs urgent assessment',
            crying_response.data,
        )
        self.assertIn(b'pending pediatrician review', crying_response.data)

        with self.app.app_context():
            fever_log = CommonAilmentLog.query.filter_by(
                submission_token=fever_token
            ).one()
            fever_log.recorded_at = now - timedelta(hours=73)
            db.session.commit()

        expired_fever_response = self.client.get('/fever-tracker')
        self.assertIn(
            b'Crying concern recorded for clinician review',
            expired_fever_response.data,
        )
        self.assertNotIn(
            b'Continuous crying with fever needs urgent assessment',
            expired_fever_response.data,
        )

    def test_severe_symptom_gets_same_day_guidance_and_keeps_emergency_urgency(self):
        vomiting_response = self._submit_common_ailment(
            ['vomiting'],
            '99999999-9999-4999-8999-999999999999',
            severity='severe',
        )
        self.assertEqual(vomiting_response.status_code, 200)
        self.assertIn(b'severity-high', vomiting_response.data)
        self.assertIn(b'Contact a clinic today', vomiting_response.data)
        self.assertIn(b'pending pediatrician review', vomiting_response.data)

        breathing_response = self._submit_common_ailment(
            ['difficulty_breathing'],
            'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
            severity='severe',
        )
        self.assertEqual(breathing_response.status_code, 200)
        self.assertIn(b'Emergency Safety Rule Triggered', breathing_response.data)
        self.assertIn(b'severity-emergency', breathing_response.data)
        self.assertIn(b'pending pediatrician review', breathing_response.data)

    def test_new_tummy_and_cry_guidance_is_source_flagged_and_age_scoped(self):
        now = datetime.utcnow()
        child_under_five = SimpleNamespace(age_months=48)
        febrile_cry = CommonAilmentLog(
            symptoms=['continuous_crying', 'fever'],
            severity='moderate',
            duration_days=1,
            value=None,
            unit=None,
            value_celsius=None,
            dehydration_signs='none',
        )
        cry_guidance = _common_ailment_guidance(
            febrile_cry, child_under_five, {'safety_alert': None}, [febrile_cry], now
        )
        self.assertEqual(cry_guidance['severity'], 'high')
        self.assertIn('pending pediatrician review', cry_guidance['review_note'])

        older_child = SimpleNamespace(age_months=60)
        older_cry_guidance = _common_ailment_guidance(
            febrile_cry, older_child, {'safety_alert': None}, [febrile_cry], now
        )
        self.assertEqual(older_cry_guidance['severity'], 'monitor')
        self.assertIn('pediatrician review', older_cry_guidance['review_note'])

        hard_tummy = CommonAilmentLog(
            symptoms=['hard_swollen_tummy'],
            severity='mild',
            duration_days=1,
            value=None,
            unit=None,
            value_celsius=None,
            dehydration_signs='none',
        )
        tummy_guidance = _common_ailment_guidance(
            hard_tummy, child_under_five, {'safety_alert': None}, [hard_tummy], now
        )
        self.assertEqual(tummy_guidance['severity'], 'high')
        self.assertIn('pending pediatrician review', tummy_guidance['review_note'])

        gas = CommonAilmentLog(
            symptoms=['trapped_wind'],
            severity='mild',
            duration_days=1,
            value=None,
            unit=None,
            value_celsius=None,
            dehydration_signs='none',
        )
        gas_guidance = _common_ailment_guidance(
            gas, child_under_five, {'safety_alert': None}, [gas], now
        )
        self.assertNotEqual(gas_guidance['severity'], 'high')


if __name__ == '__main__':
    unittest.main()
