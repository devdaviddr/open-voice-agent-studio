"""TURN REST credentials and the ICE server list (voice/1.2.0 FR-11)."""

import base64
import hashlib
import hmac

from ovas_api.voice_ice import ice_servers, turn_credentials


def test_credentials_are_the_coturn_rest_hmac():
    username, credential = turn_credentials("s3cret", "sess-1", 3600, now=1000)
    assert username == "4600:sess-1"
    want = base64.b64encode(hmac.new(b"s3cret", b"4600:sess-1", hashlib.sha1).digest()).decode()
    assert credential == want


def test_no_secret_means_no_servers():
    assert ice_servers(secret=None, host="h", port=3478, session_id="x", ttl_seconds=60) == []
    assert ice_servers(secret="", host="h", port=3478, session_id="x", ttl_seconds=60) == []


def test_ipv6_hosts_are_bracketed():
    [s] = ice_servers(secret="k", host="fe80::1", port=3478, session_id="x", ttl_seconds=60)
    assert s["urls"] == ["turn:[fe80::1]:3478?transport=tcp"]
