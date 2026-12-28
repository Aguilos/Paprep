import os
import secrets


os.environ['APP_ENV'] = 'test'
os.environ.setdefault('SECRET_KEY', secrets.token_urlsafe(48))
