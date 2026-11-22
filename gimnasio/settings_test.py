"""Configuración exclusiva para tests; PostgreSQL conserva las garantías de concurrencia."""
import os
from secrets import token_urlsafe

os.environ["DEBUG"] = "True"
os.environ.setdefault("SECRET_KEY", token_urlsafe(64))

from .settings import *  # noqa: F403,E402

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
