import os
import sys
import tempfile
import types
import unittest
import json
from datetime import date
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from app import create_app, db
from config import Config
from models import ChildProfile, User
from routes.chat import _CHATBOT_DEPLOYMENT_MARKERS, _chatbot_test_modules_enabled


class ChatbotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        file_descriptor, cls.db_path = tempfile.mkstemp(suffix='.sqlite')
        os.close(file_descriptor)
        cls.original_database_uri = Config.SQLALCHEMY_DATABASE_URI
        cls.original_engine_options = Config.SQLALCHEMY_ENGINE_OPTIONS
        Config.SQLALCHEMY_DATABASE_URI = f'sqlite:///{cls.db_path}'
        Config.SQLALCHEMY_ENGINE_OPTIONS = {
            key: value for key, value in cls.original_engine_options.items()
            if key != 'connect_args'
        }
        cls.app = create_app()
        cls.app.testing = True
        cls.app.config['WTF_CSRF_ENABLED'] = False
        cls.app.config['CHATBOT_LOCAL_TEST_MODE'] = False
        with cls.app.app_context():
            db.drop_all()
            db.create_all()
            user = User(
                email='chatbot-test@example.com',
                first_name='TEST',
                last_name='Parent',
            )
            user.set_password('password123')
            user.children.append(
                ChildProfile(name='TEST Child', date_of_birth=date(2023, 1, 1))
            )
            db.session.add(user)
            db.session.commit()

    @classmethod
    def tearDownClass(cls):
        with cls.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()
        if os.path.exists(cls.db_path):
            os.remove(cls.db_path)
        Config.SQLALCHEMY_DATABASE_URI = cls.original_database_uri
        Config.SQLALCHEMY_ENGINE_OPTIONS = cls.original_engine_options

    def setUp(self):
        self.app.config['CHATBOT_LOCAL_TEST_MODE'] = False
        self.client = self.app.test_client()
        self.client.post(
            '/auth/login',
            data={'email': 'chatbot-test@example.com', 'password': 'password123'},
        )

    def _fake_gemini(self, reply='Based on the module, introduce foods as described there.'):
        model = Mock()
        model.generate_content.return_value = types.SimpleNamespace(text=reply)
        genai = types.SimpleNamespace(
            configure=Mock(),
            GenerativeModel=Mock(return_value=model),
        )
        return genai, model

    def _local_test_environment(self):
        return {
            'PAPREP_ENVIRONMENT': 'local',
            **{marker: '' for marker in _CHATBOT_DEPLOYMENT_MARKERS},
        }

    def test_production_allowlist_is_empty_and_unapproved_question_is_not_generated(self):
        with open(Config.CHATBOT_MODULE_POLICY_PATH, encoding='utf-8') as policy_file:
            policy = json.load(policy_file)
        self.assertEqual(policy['approved_module_ids'], [])
        genai, _ = self._fake_gemini()
        with patch.dict(sys.modules, {'google.generativeai': genai}):
            response = self.client.post(
                '/chat/bot',
                json={'text': 'How should I prepare my baby for solid foods?'},
            )
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertIn('No module is currently approved', payload['text'])
        self.assertFalse(any(item['label'].startswith('Open Nutrition Guide') for item in payload['shortcuts']))
        genai.configure.assert_not_called()

    def test_local_test_modules_produce_cited_answer_without_sending_parent_data(self):
        self.app.config['CHATBOT_LOCAL_TEST_MODE'] = True
        genai, model = self._fake_gemini()
        question = 'My child TEST PRIVATE NAME is starting solid foods. What does the guide say?'
        with patch.dict(os.environ, self._local_test_environment()):
            with patch.dict(sys.modules, {'google.generativeai': genai}):
                response = self.client.post('/chat/bot', json={'text': question})

        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertIn('Pending pediatrician review', payload['text'])
        self.assertIn('Source:', payload['text'])
        self.assertTrue(any(item['label'].startswith('Open Nutrition Guide') for item in payload['shortcuts']))
        model.generate_content.assert_called_once()
        prompt = model.generate_content.call_args.args[0]
        self.assertNotIn('TEST PRIVATE NAME', prompt)
        self.assertIn('Module: Nutrition Guide', prompt)

    def test_uncovered_childcare_question_and_off_topic_question_do_not_call_gemini(self):
        self.app.config['CHATBOT_LOCAL_TEST_MODE'] = True
        genai, _ = self._fake_gemini()
        with patch.dict(os.environ, self._local_test_environment()):
            with patch.dict(sys.modules, {'google.generativeai': genai}):
                uncovered = self.client.post(
                    '/chat/bot',
                    json={'text': 'What does PaPrep say about infant eczema?'},
                ).get_json()
                off_topic = self.client.post(
                    '/chat/bot',
                    json={'text': 'Can you help me plan a stock portfolio?'},
                ).get_json()

        self.assertIn("couldn't find this topic", uncovered['text'])
        self.assertIn("can't help with that topic", off_topic['text'])
        genai.configure.assert_not_called()

    def test_english_and_tagalog_danger_signs_precede_feature_navigation(self):
        for question, expected in (
            ('My baby is having a seizure; find a clinic', 'Emergency warning'),
            ('Hirap huminga ang sanggol ko; hanapin ang clinic', 'Babala sa emergency'),
        ):
            with self.subTest(question=question):
                response = self.client.post('/chat/bot', json={'text': question})
                payload = response.get_json()
                self.assertEqual(response.status_code, 200)
                self.assertIn(expected, payload['text'])
                self.assertEqual(
                    [item['label'] for item in payload['shortcuts']],
                    ['Open symptom checklist', 'Contact clinic'],
                )

    def test_local_module_override_is_disabled_for_deployment_and_non_sqlite(self):
        self.app.config['CHATBOT_LOCAL_TEST_MODE'] = True
        with self.app.app_context():
            with patch.dict(os.environ, {'PAPREP_ENVIRONMENT': 'production'}):
                self.assertFalse(_chatbot_test_modules_enabled())
            with patch.dict(os.environ, {}, clear=False):
                original_uri = self.app.config['SQLALCHEMY_DATABASE_URI']
                try:
                    self.app.config['SQLALCHEMY_DATABASE_URI'] = 'postgresql://localhost/test'
                    self.assertFalse(_chatbot_test_modules_enabled())
                finally:
                    self.app.config['SQLALCHEMY_DATABASE_URI'] = original_uri

    def test_symptom_checklist_and_clinic_navigation_offer_correct_routes(self):
        for question, path in (
            ('Open the symptom checklist', '/fever-tracker?help=common-ailments'),
            ('Contact a clinic', '/clinics/?help=find-a-clinic'),
        ):
            with self.subTest(question=question):
                payload = self.client.post('/chat/bot', json={'text': question}).get_json()
                self.assertEqual(payload['shortcuts'][0]['url'], path)


if __name__ == '__main__':
    unittest.main()
