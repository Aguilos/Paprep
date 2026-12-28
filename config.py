import os
from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
env_path = os.path.join(BASE_DIR, '.env')
load_dotenv(env_path)

from datetime import timedelta
from urllib.parse import quote, unquote

BASE_DIR = os.path.abspath(os.path.dirname(__file__))


def get_database_uri():
    database_url = os.environ.get('DATABASE_URL', '').strip()
    if not database_url:
        return f"sqlite:///{os.path.join(BASE_DIR, 'paprep.db')}"

    # Normalize older postgres:// URLs to the SQLAlchemy-compatible form.
    if database_url.startswith('postgres://'):
        database_url = database_url.replace('postgres://', 'postgresql://', 1)

    # Safely handle special characters in password (such as '@' or '#')
    if database_url.startswith('postgresql://'):
        try:
            prefix, rest = database_url.split('://', 1)
            if '@' in rest:
                last_at = rest.rfind('@')
                user_pass = rest[:last_at]
                host_db = rest[last_at + 1:]
                if ':' in user_pass:
                    user, password = user_pass.split(':', 1)
                    unquoted_pass = unquote(password)
                    quoted_pass = quote(unquoted_pass, safe='')
                    database_url = f"{prefix}://{user}:{quoted_pass}@{host_db}"
        except Exception:
            pass

    return database_url


def resolve_app_env(app_env, database_uri):
    if app_env:
        normalized = app_env.strip().lower()
        if normalized not in {'test', 'local-sqlite', 'local-supabase', 'production'}:
            raise RuntimeError(
                'APP_ENV must be test, local-sqlite, local-supabase, or production.'
            )
        return normalized
    return 'production' if database_uri.startswith('postgresql') else 'local-sqlite'


def require_secret_key(secret_key):
    if not secret_key or not secret_key.strip():
        raise RuntimeError(
            'SECRET_KEY must be set in the environment before starting PaPrep.'
        )
    return secret_key.strip()


def get_cookie_settings(app_env):
    cookie_names = {
        'test': ('paprep_test_session', 'paprep_test_remember'),
        'local-sqlite': ('paprep_sqlite_session', 'paprep_sqlite_remember'),
        'local-supabase': ('paprep_supabase_session', 'paprep_supabase_remember'),
        'production': ('paprep_production_session', 'paprep_production_remember'),
    }
    session_cookie_name, remember_cookie_name = cookie_names[app_env]
    secure = app_env == 'production'
    return {
        'SESSION_COOKIE_NAME': session_cookie_name,
        'REMEMBER_COOKIE_NAME': remember_cookie_name,
        'SESSION_COOKIE_SECURE': secure,
        'REMEMBER_COOKIE_SECURE': secure,
    }



class Config:
    SQLALCHEMY_DATABASE_URI = get_database_uri()
    APP_ENV = resolve_app_env(
        os.environ.get('APP_ENV', ''),
        SQLALCHEMY_DATABASE_URI,
    )
    SECRET_KEY = require_secret_key(os.environ.get('SECRET_KEY', ''))
    COOKIE_SETTINGS = get_cookie_settings(APP_ENV)
    
    # Gemini AI configuration
    GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY')
    GEMINI_MODEL = os.environ.get('GEMINI_MODEL', 'gemini-3.6-flash')
    NEWS_API_KEY = os.environ.get('NEWS_API_KEY')
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        'pool_pre_ping': True,   # Discard stale connections before use
        'pool_recycle': 1800,    # Recycle connections every 30 min
        'pool_size': 10,         # Max persistent connections in pool
        'max_overflow': 20,      # Extra connections allowed under load
    }

    if SQLALCHEMY_DATABASE_URI.startswith('postgresql'):
        if 'sslmode=' not in SQLALCHEMY_DATABASE_URI:
            SQLALCHEMY_ENGINE_OPTIONS['connect_args'] = {'sslmode': 'require'}

    WTF_CSRF_ENABLED = True
    WTF_CSRF_TIME_LIMIT = None
    PERMANENT_SESSION_LIFETIME = timedelta(days=7)
    PASSWORD_RESET_TOKEN_TTL = timedelta(minutes=30)
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    SESSION_COOKIE_NAME = COOKIE_SETTINGS['SESSION_COOKIE_NAME']
    SESSION_COOKIE_SECURE = COOKIE_SETTINGS['SESSION_COOKIE_SECURE']
    REMEMBER_COOKIE_NAME = COOKIE_SETTINGS['REMEMBER_COOKIE_NAME']
    REMEMBER_COOKIE_SECURE = COOKIE_SETTINGS['REMEMBER_COOKIE_SECURE']
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = 'Lax'
    UPLOAD_FOLDER = os.path.join(BASE_DIR, 'static', 'uploads', 'modules')
    GIVEN_MODULES_FOLDER = os.path.join(BASE_DIR, 'given_modules_assets')
    CHATBOT_MODULE_POLICY_PATH = os.path.join(BASE_DIR, 'chatbot_modules.json')
    CHATBOT_LOCAL_TEST_MODE = os.environ.get('PAPREP_CHATBOT_LOCAL_TEST_MODE', '').strip() == '1'
    MAX_CONTENT_LENGTH = 50 * 1024 * 1024  # 50 MB max upload
