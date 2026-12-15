"""One-use WebAuthn ceremonies scoped to the trusted Serve account and HTTPS origin."""

import json
import secrets
import sqlite3
import time
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone
from threading import Lock

from webauthn import (generate_authentication_options, generate_registration_options,
                      options_to_json, verify_authentication_response, verify_registration_response)
from webauthn.helpers.structs import (AuthenticatorSelectionCriteria, PublicKeyCredentialDescriptor,
                                     ResidentKeyRequirement, UserVerificationRequirement)

from auto_pay import _binding
from scheduling.model import SchedulingError

REQUIRED = UserVerificationRequirement.REQUIRED


class PhoneApproval:
    def __init__(self, config, settings):
        self.origin = "https://" + settings["host"]
        self.rp = settings["host"].split(":")[0]
        self.login = settings["login"]
        self.path = config.with_suffix(".passkey.sqlite")
        self.pending = {}
        self.lock = Lock()

    def _key(self, db):
        db.execute("""CREATE TABLE IF NOT EXISTS phone_key (
            slot INTEGER PRIMARY KEY CHECK(slot=1), origin TEXT, login TEXT,
            credential BLOB, public_key BLOB, counter INTEGER)""")
        row = db.execute("SELECT origin,login,credential,public_key,counter FROM phone_key").fetchone()
        if row and row[:2] != (self.origin, self.login):
            raise SchedulingError("This passkey belongs to another account or address.")
        return row[2:] if row else None

    def begin(self, task=None):
        with self.lock, closing(sqlite3.connect(self.path)) as db:
            key = self._key(db)
            now = time.monotonic()
            self.pending = {k:v for k,v in self.pending.items() if v[0] > now}
            if len(self.pending) >= 32:
                raise SchedulingError("Too many open reviews. Try again in two minutes.")
            if key:
                options = generate_authentication_options(
                    rp_id=self.rp, user_verification=REQUIRED,
                    allow_credentials=[PublicKeyCredentialDescriptor(id=key[0])])
            else:
                options = generate_registration_options(
                    rp_id=self.rp, rp_name="Parking Scheduler", user_name="Parking Scheduler owner",
                    user_id=secrets.token_bytes(32), authenticator_selection=AuthenticatorSelectionCriteria(
                        user_verification=REQUIRED, resident_key=ResidentKeyRequirement.REQUIRED))
            token = secrets.token_urlsafe(32)
            # Registration and test challenges can never carry a payable task.
            self.pending[token] = (now + 120, options.challenge, key is None, task if key else None)
            return dict(token=token, register=key is None, options=json.loads(options_to_json(options)))

    def finish(self, data):
        if set(data) != {"token", "credential", "action"}:
            raise SchedulingError("Unexpected approval details.")
        with self.lock, closing(sqlite3.connect(self.path)) as db, db:
            entry = self.pending.pop(data["token"], None)
            if not entry or entry[0] <= time.monotonic():
                raise SchedulingError("Review expired or already used. Check Tasks before trying again.")
            _, challenge, register, task = entry
            action = "register" if register else "authorize" if task else "test"
            if data["action"] != action:
                raise SchedulingError("Review action changed. Start again.")
            db.execute("BEGIN IMMEDIATE")
            key = self._key(db)
            if register != (key is None):
                raise SchedulingError("Passkey changed. Start again.")
            args = dict(credential=data["credential"], expected_challenge=challenge,
                        expected_origin=self.origin, expected_rp_id=self.rp,
                        require_user_verification=True)
            try:
                if register:
                    result = verify_registration_response(**args)
                else:
                    result = verify_authentication_response(
                        **args, credential_public_key=key[1], credential_current_sign_count=key[2])
                    if result.credential_id != key[0]:
                        raise ValueError
            except Exception:
                raise SchedulingError("Passkey verification failed. Nothing scheduled.") from None
            if register:
                db.execute("INSERT INTO phone_key VALUES (1,?,?,?,?,?)",
                           (self.origin, self.login, result.credential_id,
                            result.credential_public_key, result.sign_count))
                return None
            db.execute("UPDATE phone_key SET counter=?", (result.new_sign_count,))
            if task:
                if task.scheduled_at <= datetime.now(timezone.utc):
                    raise SchedulingError("Start time has passed. Nothing scheduled.")
                return replace(task, payment_approval=_binding(task))
