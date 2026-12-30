"""Signed ID-badge payloads: "<employee_code>.<signature>".

The signature is an HMAC of the employee code made with BADGE_SECRET, so nobody can print a
badge for a code they invented. It does NOT stop someone photographing a real badge; for that
use a second factor or a rotating code.
"""
import hashlib
import hmac
import os

SIG_LEN = 12


def _secret():
    return os.environ.get("BADGE_SECRET", "").encode("utf-8")


def sign_code(employee_code, secret=None):
    key = secret if secret is not None else _secret()
    if not key:
        raise ValueError("BADGE_SECRET is not set")
    sig = hmac.new(key, employee_code.encode("utf-8"), hashlib.sha256).hexdigest()[:SIG_LEN]
    return f"{employee_code}.{sig}"


def verify_payload(payload, secret=None):
    """Return the employee code if the payload is valid, else None.
    With no BADGE_SECRET configured, plain unsigned codes are accepted (legacy mode)."""
    key = secret if secret is not None else _secret()
    payload = (payload or "").strip()
    if not key:
        return payload or None
    code, sep, sig = payload.rpartition(".")
    if not sep or not code or len(sig) != SIG_LEN:
        return None
    expected = hmac.new(key, code.encode("utf-8"), hashlib.sha256).hexdigest()[:SIG_LEN]
    return code if hmac.compare_digest(sig, expected) else None