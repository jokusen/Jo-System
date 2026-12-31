"""One explicit, serialized OAuth renewal, with no inference or billing action.

A refresh rotates the credential. An ambiguous exchange is not blindly retried.
A durable non-secret pending marker blocks subsequent use until reconciliation.
"""
import json
import os
from pathlib import Path
import secrets
import time

import chatgpt_plan_catalog as catalog
from ops import chatgpt_plan_signin as login

PENDING = "refresh.pending"


def status(state):
    return {"state": state, "dispatch_authorized": False, "model_calls": False}


def valid_token(value):
    return type(value) is str and 1 <= len(value) <= 65536 and all(33 <= ord(c) <= 126 for c in value)


def checked_access(token, record, *, fetch=login.issuer_json):
    import jwt
    metadata = fetch("GET", "/.well-known/openid-configuration")
    if (metadata.get("issuer") != login.ISSUER or
            metadata.get("jwks_uri") != login.ISSUER + "/.well-known/jwks.json"):
        raise ValueError("ISSUER")
    header = jwt.get_unverified_header(token)
    if header.get("alg") != "RS256" or type(header.get("kid")) is not str:
        raise ValueError("SIGNATURE")
    keys = fetch("GET", "/.well-known/jwks.json")["keys"]
    matches = [k for k in keys if k.get("kid") == header["kid"] and
               k.get("use", "sig") == "sig" and k.get("alg", "RS256") == "RS256"]
    if len(matches) != 1:
        raise ValueError("KEY")
    key = jwt.PyJWK.from_dict(matches[0], algorithm="RS256").key
    claims = jwt.decode(token, key, algorithms=["RS256"], issuer=login.ISSUER,
                        audience=login.RESOURCE, leeway=5,
                        options={"require": ["iss", "aud", "exp", "iat", "sub", "client_id", "scope"]})
    if (claims["sub"] != record["subject"] or claims["client_id"] != record["client_id"]
            or type(claims["scope"]) is not str or not login.SCOPES.issubset(claims["scope"].split())):
        raise ValueError("ACCOUNT_BINDING")
    return claims


def replacement(reply, old, now, *, verify=checked_access):
    if type(reply) is not dict:
        raise ValueError("REPLY")
    for field in ("access_token", "refresh_token"):
        if not valid_token(reply.get(field)) or reply[field] == old[field]:
            raise ValueError("REPLACEMENT")
    if (type(reply.get("scope")) is not str
            or set(reply["scope"].split()) != set(old["scopes"])
            or str(reply.get("token_type")).lower() != "bearer"
            or type(reply.get("expires_in")) is not int or not 1 <= reply["expires_in"] <= 3600
            or type(reply.get("earliest_refresh_at")) is not int
            or not now <= reply["earliest_refresh_at"] <= now + reply["expires_in"]):
        raise ValueError("REPLY_POLICY")
    claims = verify(reply["access_token"], old)
    if type(claims.get("exp")) is not int or not now < claims["exp"] <= now + reply["expires_in"] + 30:
        raise ValueError("EXPIRY")
    # Retain the previously verified ID token as a reauthorization hint only.
    # It is never used for API requests or as proof of a current session.
    return old | dict(access_token=reply["access_token"], refresh_token=reply["refresh_token"],
                      saved_at=now, expires_in=min(reply["expires_in"], claims["exp"] - now),
                      earliest_refresh_at=reply["earliest_refresh_at"])


def replace_private(fd, record):
    name = ".renew-" + secrets.token_hex(16)
    tmp = os.open(name, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, 0o600, dir_fd=fd)
    try:
        with os.fdopen(tmp, "wb") as stream:
            raw = json.dumps(record, sort_keys=True).encode()
            if len(raw) > login.MAX_JSON:
                raise ValueError("RECORD_LIMIT")
            stream.write(raw); stream.flush(); os.fsync(stream.fileno())
        os.replace(name, "credentials.json", src_dir_fd=fd, dst_dir_fd=fd)
        os.fsync(fd)
    finally:
        try:
            os.unlink(name, dir_fd=fd)
        except FileNotFoundError:
            pass


def renew_if_due(path=None, *, exchange=login.issuer_json, verify=checked_access, clock=time.time):
    path = Path.home()/".config/jotasks-reference/chatgpt-plan" if path is None else Path(path)
    try:
        with catalog.existing_store(path, exclusive=True) as fd:
            if PENDING in os.listdir(fd):
                return status("RENEWAL_RECONCILIATION_REQUIRED")
            now = int(clock())
            old = catalog.read_record(fd, now)
            if (not valid_token(old.get("refresh_token")) or type(old.get("subject")) is not str
                    or not old["subject"] or type(old.get("earliest_refresh_at")) is not int
                    or not old["saved_at"] <= old["earliest_refresh_at"] <= old["saved_at"]+old["expires_in"]):
                return status("RENEWAL_METADATA_UNVERIFIED")
            if now < max(old["earliest_refresh_at"], old["saved_at"]+old["expires_in"]-120):
                return status("NOT_DUE")
            # Do not rotate credentials if validation dependencies are missing.
            import jwt
            import cryptography
            login.write_once(fd, PENDING, {"schema":"jotasks-renewal-pending-v1","started_at":now})
            try:
                reply = exchange("POST", "/api/accounts/oauth/token", {
                    "grant_type":"refresh_token", "client_id":old["client_id"],
                    "refresh_token":old["refresh_token"], "resource":login.RESOURCE})
                updated = replacement(reply,old,int(clock()),verify=verify)
                replace_private(fd,updated)
                os.unlink(PENDING,dir_fd=fd);os.fsync(fd)
                return status("RENEWED")
            except Exception:
                # The issuer may already have rotated the previous token.
                # Preserve evidence and never retry it without reconciliation.
                return status("RENEWAL_RECONCILIATION_REQUIRED")
    except FileNotFoundError:
        return status("LOGIN_REQUIRED")
    except BlockingIOError:
        return status("SESSION_BUSY")
    except (OSError,ValueError,TypeError,KeyError,AttributeError,ImportError):
        return status("RENEWAL_UNVERIFIED")


if __name__ == "__main__":
    import sys
    if sys.argv[1:] != ["--renew-if-due"]:
        raise SystemExit(2)
    print(json.dumps(renew_if_due(),sort_keys=True))
