"""macOS Keychain storage for the Groq credential."""

import re

SERVICE = "Local Transcript Studio - Groq"


class CloudError(RuntimeError):
    pass


def _keychain():
    try:
        import Security as sec
    except ImportError as exc:
        raise CloudError("macOS Keychain is unavailable in this runtime.") from exc
    return sec, {sec.kSecClass: sec.kSecClassGenericPassword,
                 sec.kSecAttrService: SERVICE, sec.kSecAttrAccount: "groq"}


def get_key() -> str | None:
    sec, query = _keychain()
    status, data = sec.SecItemCopyMatching({**query, sec.kSecReturnData: True}, None)
    if status == sec.errSecItemNotFound:
        return None
    if status != sec.errSecSuccess:
        raise CloudError("Could not read the Groq key. Unlock your login Keychain and try again.")
    try:
        key = bytes(data).decode("ascii")
    except (TypeError, UnicodeError) as exc:
        raise CloudError("Replace the invalid Groq key in Settings.") from exc
    if not valid_key(key):
        raise CloudError("Replace the invalid Groq key in Settings.")
    return key


def valid_key(key: str) -> bool:
    return bool(re.fullmatch(r"gsk_[A-Za-z0-9_-]{20,180}", key))


def save_key(key: str) -> None:
    if not valid_key(key):
        raise CloudError("Enter a valid Groq API key.")
    sec, query = _keychain()
    from Foundation import NSData

    encoded = key.encode("ascii")
    data = NSData.dataWithBytes_length_(encoded, len(encoded))
    attributes = {sec.kSecValueData: data}
    status = sec.SecItemUpdate(query, attributes)
    if status == sec.errSecItemNotFound:
        status, _ = sec.SecItemAdd({**query, **attributes}, None)
    if status != sec.errSecSuccess:
        raise CloudError("Could not save the key to your login Keychain.")


def remove_key() -> None:
    sec, query = _keychain()
    if sec.SecItemDelete(query) not in (sec.errSecSuccess, sec.errSecItemNotFound):
        raise CloudError("Could not remove the key from your login Keychain.")
