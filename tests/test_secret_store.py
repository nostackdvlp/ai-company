"""Проверки шифрования секретов без обращения к реальным ключам."""
import os
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet

from app import secret_store


class SecretStoreTests(unittest.TestCase):
    def test_round_trip(self):
        key = Fernet.generate_key().decode("ascii")
        with patch.dict(os.environ, {"APP_MASTER_KEY": key}):
            encrypted = secret_store.encrypt_secret("not-a-real-api-key")
            self.assertTrue(secret_store.is_encrypted(encrypted))
            self.assertNotIn("not-a-real-api-key", encrypted)
            self.assertEqual(secret_store.decrypt_secret(encrypted), "not-a-real-api-key")

    def test_missing_master_key_fails_closed(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "APP_MASTER_KEY"):
                secret_store.encrypt_secret("secret")

    def test_wrong_master_key_cannot_decrypt(self):
        key1 = Fernet.generate_key().decode("ascii")
        key2 = Fernet.generate_key().decode("ascii")
        with patch.dict(os.environ, {"APP_MASTER_KEY": key1}):
            encrypted = secret_store.encrypt_secret("secret")
        with patch.dict(os.environ, {"APP_MASTER_KEY": key2}):
            with self.assertRaisesRegex(RuntimeError, "не удалось расшифровать"):
                secret_store.decrypt_secret(encrypted)


if __name__ == "__main__":
    unittest.main()
