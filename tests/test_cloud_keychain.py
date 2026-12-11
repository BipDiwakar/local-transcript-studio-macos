import sys
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from transcribe_local import cloud, server


def test_keychain_round_trip_with_different_adapter_calls(monkeypatch):
    stored = {}
    not_found = -25300
    query = {"class": "password", "service": cloud.SERVICE, "account": "groq"}

    def update(match, attributes):
        assert match == query
        if "value" not in stored:
            return not_found
        stored.update(attributes)
        return 0

    def add(attributes, _):
        assert attributes["service"] == cloud.SERVICE
        stored["value"] = attributes["value"]
        return 0, None

    def lookup(attributes, _):
        assert attributes == {**query, "return": True}
        return (0, stored["value"]) if "value" in stored else (not_found, None)

    def delete(match):
        assert match == query
        return 0 if stored.pop("value", None) is not None else not_found

    security = SimpleNamespace(
        errSecItemNotFound=not_found, errSecSuccess=0, kSecReturnData="return", kSecValueData="value",
        SecItemUpdate=update, SecItemAdd=add, SecItemCopyMatching=lookup, SecItemDelete=delete,
    )
    ns_data = SimpleNamespace(dataWithBytes_length_=lambda data, length: data[:length])
    monkeypatch.setitem(sys.modules, "Foundation", SimpleNamespace(NSData=ns_data))
    monkeypatch.setattr(cloud, "_keychain", lambda: (security, query))

    assert cloud.get_key() is None
    first, replacement = ("gsk_" + char * 24 for char in ("x", "y"))
    cloud.save_key(first)
    assert cloud.get_key() == first
    cloud.save_key(replacement)
    assert cloud.get_key() == replacement
    cloud.remove_key()
    assert cloud.get_key() is None
    cloud.remove_key()


def test_invalid_key_does_not_open_keychain(monkeypatch):
    monkeypatch.setattr(cloud, "_keychain", lambda: pytest.fail("Opened Keychain for an invalid key"))
    with pytest.raises(cloud.CloudError, match="Enter a valid Groq API key"):
        cloud.save_key("not a key")


def test_key_routes_recheck_saved_status_without_echoing_input(monkeypatch):
    stored = []
    monkeypatch.setattr(cloud, "get_key", lambda: stored[0] if stored else None)
    monkeypatch.setattr(cloud, "save_key", stored.append)
    monkeypatch.setattr(cloud, "remove_key", stored.clear)
    with TestClient(server.app, base_url="http://127.0.0.1") as client:
        assert client.get("/api/cloud/key").json() == {"configured": False}
        invalid = client.post("/api/cloud/key", json={"key": ["do not echo this"]})
        assert invalid.status_code == 400
        assert "do not echo this" not in invalid.text
        cross_origin = client.post("/api/cloud/key", json={"key": "fixture"}, headers={"Origin": "https://outside.invalid"})
        assert cross_origin.status_code == 403
        assert client.post("/api/cloud/key", json={"key": "fixture"}).json() == {"configured": True}
        assert client.get("/api/cloud/key").json() == {"configured": True}
        assert client.delete("/api/cloud/key").json() == {"configured": False}
    assert not stored
