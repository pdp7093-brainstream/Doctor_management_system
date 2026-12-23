import base64
import hashlib

from cryptography.fernet import Fernet
from django.conf import settings
from django.db import models


def cipher():
    key = settings.EMAIL_SETTINGS_KEY
    if not key:
        digest = hashlib.sha256(b'notifications.smtp_password:' + settings.SECRET_KEY.encode()).digest()
        key = base64.urlsafe_b64encode(digest)
    return Fernet(key)


class EncryptedPassword(str):
    """Keep the encrypted token intact through database reads, caching and resaves."""

    def reveal(self):
        return cipher().decrypt(self.encode()).decode()


class SMTPPasswordField(models.TextField):
    def from_db_value(self, value, expression, connection):
        return EncryptedPassword(value) if value else ''

    def get_prep_value(self, value):
        if not value or isinstance(value, EncryptedPassword):
            return value
        return cipher().encrypt(value.encode()).decode()
