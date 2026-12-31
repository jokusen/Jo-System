"""One-use cryptographic review transport, fixture only.

The private signing key and the trusted verifier's pinned public key must
eventually be provisioned by an independent protected installation. This
module does not install a key, issue an approval, publish a receipt, resume
a process or execute a workload. A matching signature is not authorization.
"""
from contextlib import ExitStack, contextmanager
import fcntl
import hashlib
import json
import os
import re
import secrets
import subprocess
import threading
import time

import project_prelaunch_contract as contract
import project_prelaunch_decision as decision
import project_host_evidence as custody

SCHEMA = "jotasks-signed-prelaunch-review-fixture-v1"
DOMAIN = b"JoTasks signed prelaunch review fixture v1\0"
MAX_ENVELOPE = 4096
ED25519_SPKI = bytes.fromhex("302a300506032b6570032100")
OPENSSL = "/usr/bin/openssl"

def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")

def digest(raw):
    return hashlib.sha256(raw).hexdigest()

def validate_key(key, pin):
    if (type(key) is not bytes or len(key) != 44 or not key.startswith(ED25519_SPKI)
            or not contract.matches(contract.DIGEST, pin) or digest(key) != pin):
        raise ValueError("REVIEW_KEY_PIN")

@contextmanager
def sealed_fd(raw):
    fd = os.memfd_create("jotasks-review-fixture", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    try:
        if os.write(fd, raw) != len(raw):
            raise ValueError("REVIEW_WRITE")
        os.lseek(fd, 0, os.SEEK_SET)
        seals = fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL
        fcntl.fcntl(fd, fcntl.F_ADD_SEALS, seals)
        if fcntl.fcntl(fd, fcntl.F_GET_SEALS) & seals != seals:
            raise ValueError("REVIEW_SEALS")
        yield fd
    finally:
        os.close(fd)

def verify_signature(key, message, signature):
    # No mutable named temporary files, shell, caller argv or OpenSSL config.
    if len(signature) != 64 or not 0 < len(message) <= MAX_ENVELOPE:
        raise ValueError("REVIEW_SIGNATURE_SIZE")
    with ExitStack() as stack:
        k, m, s = [stack.enter_context(sealed_fd(x)) for x in (key, message, signature)]
        paths = [f"/proc/self/fd/{fd}" for fd in (k, m, s)]
        try:
            r = subprocess.run([OPENSSL, "pkeyutl", "-verify", "-pubin", "-keyform", "DER",
                "-inkey", paths[0], "-rawin", "-in", paths[1], "-sigfile", paths[2]],
                pass_fds=(k,m,s), cwd="/", env={"PATH":"/usr/bin:/bin","LANG":"C","OPENSSL_CONF":"/dev/null"},
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=3, check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError("REVIEW_VERIFIER_UNAVAILABLE") from exc
        if r.returncode != 0:
            raise ValueError("REVIEW_BAD_SIGNATURE")

def clock_sample():
    return time.time_ns(), time.clock_gettime_ns(time.CLOCK_BOOTTIME)

class FixtureChallenge:
    """Single in-process challenge. Not a security boundary against its UID."""

    def __init__(self, intent, measured, *, key, pin, now, boot_now, boot, revoked):
        validate_key(key, pin)
        verdict = contract.review(intent, measured, measured, now=now, boot_now=boot_now,
                                  boot=boot, consumed=False, revoked=revoked)
        if verdict["result"] != "MATCH_REVIEW_ONLY":
            raise ValueError(verdict["result"])
        self._intent, self._measured, self._key = intent, measured, key
        self._issued = (now, boot_now)
        self._challenge = encode({"schema":SCHEMA, "nonce":secrets.token_hex(32),
            "intent_digest":decision.digest(intent), "observation_digest":decision.digest(measured),
            "key_sha256":pin, "checked_at":now, "checked_boot":boot_now})
        self._lock = threading.Lock()
        self._spent = False

    def __copy__(self):
        raise TypeError("Challenge cannot be copied")

    def __deepcopy__(self, memo):
        raise TypeError("Challenge cannot be copied")

    def __reduce__(self):
        raise TypeError("Challenge cannot be serialized")

    @property
    def challenge(self):
        return self._challenge

    def consume(self, raw, intent, measured, current, *, now, boot_now, boot, revoked):
        # Even a denied attempt consumes this challenge. No retry after uncertainty.
        with self._lock:
            if self._spent:
                raise ValueError("REVIEW_CHALLENGE_SPENT")
            self._spent = True
        started = clock_sample()
        if intent != self._intent or measured != self._measured:
            raise ValueError("REVIEW_CHALLENGE_BINDING")
        if (not contract.integer(now,1) or not contract.integer(boot_now,1)
                or not 0 <= now-self._issued[0] < contract.MAX_AGE
                or not 0 <= boot_now-self._issued[1] < contract.MAX_AGE
                or abs((now-self._issued[0])-(boot_now-self._issued[1])) > 2):
            raise ValueError("REVIEW_CHALLENGE_CLOCK")
        if type(raw) is not bytes or not 0 < len(raw) <= MAX_ENVELOPE:
            raise ValueError("REVIEW_ENVELOPE_SIZE")
        v = json.loads(raw.decode("utf-8"), object_pairs_hook=custody.unique)
        if (type(v) is not dict or set(v) != {"schema","challenge_sha256","decision","signature"}
                or v["schema"] != SCHEMA or v["challenge_sha256"] != digest(self._challenge)
                or type(v["decision"]) is not dict
                or type(v["signature"]) is not str or re.fullmatch("[0-9a-f]{128}",v["signature"]) is None
                or raw != encode(v)):
            raise ValueError("REVIEW_ENVELOPE_SCOPE")
        signed = {k:v[k] for k in ("schema","challenge_sha256","decision")}
        verify_signature(self._key, DOMAIN+encode(signed), bytes.fromhex(v["signature"]))
        d = v["decision"]
        ident, _ = decision.validate(encode(d), intent, measured, current, now=now,
                                     boot_now=boot_now, boot=boot, revoked=revoked)
        wall = d["checked_at"]-self._issued[0]
        mono = d["checked_boot"]-self._issued[1]
        if min(wall,mono)<0 or abs(wall-mono)>2:
            raise ValueError("REVIEW_BEFORE_CHALLENGE_OR_CLOCK")
        ended = clock_sample()
        elapsed = tuple(b-a for a,b in zip(started,ended))
        if min(elapsed)<0 or abs(elapsed[0]-elapsed[1])>2_000_000_000:
            raise ValueError("REVIEW_VERIFICATION_CLOCK_CHANGED")
        # Conservatively round elapsed time upward. Caller-provided times
        # are fixture facts; production still needs independent fresh reads.
        advance=(max(elapsed)+999_999_999)//1_000_000_000
        if advance>=min(d["expires_at"]-now,d["expires_boot"]-boot_now,
                        intent.expires_at-now,intent.expires_boot-boot_now,
                        contract.MAX_AGE-(now-self._issued[0]),
                        contract.MAX_AGE-(boot_now-self._issued[1])):
            raise ValueError("REVIEW_EXPIRED_DURING_VERIFICATION")
        decision.validate(encode(d),intent,measured,current,now=now+advance,
                          boot_now=boot_now+advance,boot=boot,revoked=revoked)
        return ident, digest(raw)
