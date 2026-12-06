import os
import tempfile

os.environ.setdefault("SECRET_KEY", "test")

from zenode.settings import *  # noqa: E402, F403

MEDIA_ROOT = tempfile.mkdtemp(prefix="zenode-media-")
MIDDLEWARE = [m for m in MIDDLEWARE if not m.startswith("whitenoise")]  # noqa: F405
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
