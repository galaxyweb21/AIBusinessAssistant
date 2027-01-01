"""Two-factor sign-in with an authenticator app (RFC 6238 TOTP), standard library only.

Works with Google Authenticator, Microsoft Authenticator, Authy, 1Password, etc.
Design notes:
  * secrets are stored encrypted (Fernet, key derived from SECRET_KEY - rotating SECRET_KEY means users must re-enrol)
  * a code is accepted once (``last_step``) and only within +/- 1 step (clock drift)
  * 8 single-use recovery codes, stored as SHA-256 hashes (they are random, so no salt is needed)
  * wrong codes are rate-limited per user, independent of the password throttle
"""
import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

from django.conf import settings
from django.core.cache import cache

STEP = 30
DIGITS = 6
SESSION_OK = "otp_ok"              # False = signed in with a password but the second step is still to do
SESSION_ENROL = "otp_must_enrol"   # True  = this role must set up 2FA before using the app


def _fernet():
    from cryptography.fernet import Fernet
    key = base64.urlsafe_b64encode(hashlib.sha256(("2fa|" + settings.SECRET_KEY).encode()).digest())
    return Fernet(key)


def new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def encrypt(secret):
    return _fernet().encrypt(secret.encode()).decode()


def decrypt(token):
    return _fernet().decrypt(token.encode()).decode()


def _hotp(secret, counter):
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % (10 ** DIGITS)
    return str(value).zfill(DIGITS)


def totp(secret, at=None):
    return _hotp(secret, int((time.time() if at is None else at) // STEP))


def check_code(secret, code, last_step=0, at=None):
    """Return the accepted time step, or None. A step at or before ``last_step`` is refused (replay)."""
    code = "".join(ch for ch in (code or "") if ch.isdigit())
    if len(code) != DIGITS:
        return None
    now_step = int((time.time() if at is None else at) // STEP)
    for step in (now_step - 1, now_step, now_step + 1):
        if step > last_step and hmac.compare_digest(_hotp(secret, step), code):
            return step
    return None


def provisioning_uri(secret, account, issuer="Business Assistant"):
    return (f"otpauth://totp/{quote(issuer)}:{quote(account)}?secret={secret}"
            f"&issuer={quote(issuer)}&algorithm=SHA1&digits={DIGITS}&period={STEP}")


def qr_svg(uri):
    """Inline SVG of the QR code, or '' when the optional ``segno`` package is not installed (the key is shown too)."""
    try:
        import segno
        return segno.make(uri, error="m").svg_inline(scale=5, border=2, dark="#000000", light="#ffffff", omitsize=False)
    except Exception:  # noqa: BLE001 - optional nicety
        return ""


# ---- recovery codes -------------------------------------------------------
def _norm(code):
    return "".join(ch for ch in (code or "").lower() if ch.isalnum())


def _hash(code):
    return hashlib.sha256(_norm(code).encode()).hexdigest()


def make_recovery_codes(n=8):
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    codes = ["".join(secrets.choice(alphabet) for _ in range(10)) for _ in range(n)]
    return [f"{c[:5]}-{c[5:]}" for c in codes]


def hash_codes(codes):
    return [_hash(c) for c in codes]


def use_recovery_code(two_factor, code):
    """Burn a recovery code if it matches. Returns True/False."""
    digest = _hash(code)
    for stored in list(two_factor.recovery_hashes):
        if hmac.compare_digest(stored, digest):
            two_factor.recovery_hashes = [h for h in two_factor.recovery_hashes if h != stored]
            two_factor.save(update_fields=["recovery_hashes"])
            return True
    return False


# ---- per-user attempt limit -----------------------------------------------
def _fail_key(user):
    return f"2fa-fail:{user.pk}"


def locked_out(user):
    return cache.get(_fail_key(user), 0) >= getattr(settings, "TWO_FACTOR_MAX_FAILURES", 5)


def note_failure(user):
    key, window = _fail_key(user), getattr(settings, "TWO_FACTOR_LOCK_SECONDS", 600)
    if cache.add(key, 1, window) is False:
        try:
            cache.incr(key)
        except ValueError:
            cache.set(key, 1, window)


def clear_failures(user):
    cache.delete(_fail_key(user))


# ---- policy ---------------------------------------------------------------
def required_roles():
    raw = getattr(settings, "TWO_FACTOR_REQUIRED_ROLES", "") or ""
    if isinstance(raw, str):
        raw = raw.split(",")
    return {r.strip() for r in raw if r.strip()}


def role_requires(user):
    """True when the user's staff role is one of TWO_FACTOR_REQUIRED_ROLES."""
    roles = required_roles()
    if not roles:
        return False
    from accounts.models import StaffProfile
    return StaffProfile.objects.filter(staff=user, is_active=True, role_type__in=roles).exists()
