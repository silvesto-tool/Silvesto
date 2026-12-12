#### key pair (user/passwd) and url lib

import os, sys
import json
from cryptography.fernet import Fernet

try:
	sys.path.insert(0, "../tradinglib")
except ImportError:
	pass
 
from tradinglib import tools

KEYRING_SERVICE = "silvesto-tool"
KEYRING_MARKER = b"stored-in-os-keyring"     # content of secret.key while the key is in the keyring


class Ksp(tools.Tools):

    def __init__(self, storage_path="database", secrets_path="database"):
        """Load or generate the Fernet encryption key and decrypt the credentials file."""
        self.storage_path = self.get_path( path=storage_path, file_name='') 
        self.secrets_path = self.get_path( path=secrets_path, file_name='') 
        self.key_file = os.path.join(self.secrets_path, "secret.key") 
        self.data_file = os.path.join(self.storage_path, "credentials.json") 

        # Load or generate key
        self.key = self._load_or_create_key()
        self.fernet = Fernet(self.key)

        # Load credentials
        self.credentials = self._load_credentials()

    def _load_or_create_key(self):
        """Return the Fernet key from secret.key or the OS keyring; create one on first use."""
        if os.path.exists(self.key_file):
            with open(self.key_file, "rb") as keyfile:
                key = keyfile.read()
            return self._key_from_keyring() if key.strip() == KEYRING_MARKER else key
        if os.path.exists(self.data_file):
            # A new key could not read the stored entries and would hide the real problem.
            raise RuntimeError(
                f"{self.data_file} exists but its key {self.key_file} is missing. Restore "
                "secret.key from a backup, or delete credentials.json and enter the API keys again.")
        key = Fernet.generate_key()
        self._write_key_file(key)
        return key

    def _write_key_file(self, content: bytes):
        """Replace secret.key in one step, so an interruption never leaves half a key."""
        tmp = self.key_file + ".tmp"
        with open(tmp, "wb") as keyfile:
            keyfile.write(content)
        os.replace(tmp, self.key_file)

    def _keyring_account(self) -> str:
        """Keyring entry of this data folder (several installations can share one computer)."""
        return os.path.normcase(os.path.abspath(self.secrets_path))

    def _key_from_keyring(self) -> bytes:
        try:
            import keyring
        except ImportError as e:
            raise RuntimeError("The key is stored in the OS keyring, but the package 'keyring' "
                               "is not installed in this Python environment.") from e
        value = keyring.get_password(KEYRING_SERVICE, self._keyring_account())
        if not value:
            raise RuntimeError("The OS keyring has no key for this data folder. It belongs to the "
                               "user and computer that ran /to_keyring, and to the folder path.")
        return value.encode()

    def key_to_keyring(self):
        """Move the key to the OS keyring; secret.key keeps only a marker."""
        import keyring
        keyring.set_password(KEYRING_SERVICE, self._keyring_account(), self.key.decode().strip())
        if self._key_from_keyring() != self.key.strip():
            raise RuntimeError("The keyring did not return the stored key; secret.key is unchanged.")
        self._write_key_file(KEYRING_MARKER)

    def key_to_file(self):
        """Move the key back to secret.key and remove the keyring entry."""
        import keyring
        self._write_key_file(self.key)
        if keyring.get_password(KEYRING_SERVICE, self._keyring_account()):
            keyring.delete_password(KEYRING_SERVICE, self._keyring_account())

    def _load_credentials(self):
        """Decrypt and return the credentials dict from credentials.json, or {} when absent."""
        if os.path.exists(self.data_file):
            with open(self.data_file, "rb") as file:
                encrypted_data = file.read()
                decrypted_data = self.fernet.decrypt(encrypted_data)
                return json.loads(decrypted_data)
        return {}

    def _get_all_credentials(self):
        """Return the full credentials dict (all stored API entries)."""
        return self.credentials

    def _save_credentials(self):
        """Encrypt the current credentials dict and write it to credentials.json."""
        encrypted_data = self.fernet.encrypt(json.dumps(self.credentials).encode())
        with open(self.data_file, "wb") as file:
            file.write(encrypted_data)

    def add_ksp(self, api, user, password, url):
        """Add or overwrite an API credential entry and persist the change."""
        self.credentials[api] = {"user": user, "password": password, "url": url}
        self._save_credentials()

    def get_ksp(self, api):
        """Return the stored credential dict for api, or (None, None, None) when not found."""
        return self.credentials.get(api, (None, None, None))

    def delete_ksp(self, api):
        """Remove the credential entry for api and persist the change."""
        if api in self.credentials:
            del self.credentials[api]
            self._save_credentials()

def main(argv=None) -> int:
    """CLI: python -m tradinglib.ksplib /to_keyring | /to_file"""
    argv = sys.argv[1:] if argv is None else argv
    if argv == ["/to_keyring"]:
        Ksp().key_to_keyring()
        print("The key is now in the OS keyring of this user; secret.key holds only a marker.")
    elif argv == ["/to_file"]:
        Ksp().key_to_file()
        print("The key is back in secret.key; the keyring entry was removed.")
    else:
        print(main.__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
