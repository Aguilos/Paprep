import unittest

from config import Config, get_cookie_settings, require_secret_key, resolve_app_env


class SecurityConfigurationTests(unittest.TestCase):
    def test_test_configuration_uses_isolated_non_secure_cookie_names(self):
        self.assertEqual(Config.APP_ENV, 'test')
        self.assertEqual(Config.SESSION_COOKIE_NAME, 'paprep_test_session')
        self.assertEqual(Config.REMEMBER_COOKIE_NAME, 'paprep_test_remember')
        self.assertFalse(Config.SESSION_COOKIE_SECURE)
        self.assertFalse(Config.REMEMBER_COOKIE_SECURE)
        self.assertTrue(Config.REMEMBER_COOKIE_HTTPONLY)

    def test_secret_key_is_required(self):
        for value in ('', '   ', None):
            with self.subTest(value=value):
                with self.assertRaisesRegex(RuntimeError, 'SECRET_KEY must be set'):
                    require_secret_key(value)

    def test_cookie_names_are_distinct_per_environment(self):
        environments = ('test', 'local-sqlite', 'local-supabase', 'production')
        session_names = set()
        remember_names = set()

        for environment in environments:
            settings = get_cookie_settings(environment)
            session_names.add(settings['SESSION_COOKIE_NAME'])
            remember_names.add(settings['REMEMBER_COOKIE_NAME'])
            self.assertEqual(
                settings['SESSION_COOKIE_SECURE'],
                environment == 'production',
            )
            self.assertEqual(
                settings['REMEMBER_COOKIE_SECURE'],
                environment == 'production',
            )

        self.assertEqual(len(session_names), len(environments))
        self.assertEqual(len(remember_names), len(environments))

    def test_environment_defaults_follow_database_driver(self):
        self.assertEqual(
            resolve_app_env('', 'sqlite:///C:/temp/paprep.sqlite'),
            'local-sqlite',
        )
        self.assertEqual(
            resolve_app_env('', 'postgresql://db.example/paprep'),
            'production',
        )
        self.assertEqual(
            resolve_app_env('local-supabase', 'postgresql://db.example/paprep'),
            'local-supabase',
        )

    def test_unknown_environment_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, 'APP_ENV must be'):
            resolve_app_env('staging-ish', 'sqlite:///C:/temp/paprep.sqlite')


if __name__ == '__main__':
    unittest.main()
