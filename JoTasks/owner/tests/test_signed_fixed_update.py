"""Signed fixed installer: actual Ed25519 and data-only scratch, no host root."""
import base64
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from ops.runner import signed_fixed_update as signed
from ops.runner import fixed_update_handoff as handoff
import managed_update_intake as intake
from project_signed_review import encode,digest,OPENSSL
import test_managed_update_intake as fixture_module
from test_managed_update_intake import evidence
from test_managed_upgrade import upgrade


class FixedUpdateTests(unittest.TestCase):
    def setUp(self):
        f=fixture_module.DataIntakeTests("test_snapshot_is_independent_of_original_source_and_no_installer_written")
        f.setUp();self.addCleanup(f.doCleanups);self.fixture=f
        f.current_snapshot()
        package=f.f
        # The signed pilot permits only an ordinary presentation delta.
        path=package.package/"payload/owner/chatgpt_plan_responses.py"
        raw=(package.owner/"chatgpt_plan_responses.py").read_bytes()
        path.write_bytes(raw)
        package.manifest["files"]["owner/chatgpt_plan_responses.py"].update(
            size=len(raw),sha256=digest(raw))
        package.write()
        e=json.loads(evidence(package.review()))
        e.update(schema="jotasks-current-release-evidence-v1",base=package.owner.name,
                 release_decision="ATTENDED_REVIEW_REQUIRED")
        f.evidence=encode(e)
        self.snapshot=f.freeze();self.packet=handoff.packet(self.snapshot)
        self.root=package.package.parent
        self.key=self.root/"fixture.key"
        subprocess.run([OPENSSL,"genpkey","-algorithm","ED25519","-out",str(self.key)],
                       check=True,capture_output=True,timeout=5)
        self.public=subprocess.check_output([OPENSSL,"pkey","-in",str(self.key),
                     "-pubout","-outform","DER"],timeout=5)
        self.policy=encode(dict(schema=signed.POLICY_SCHEMA,enabled=True,
            key_sha256=digest(self.public),scope=["jocontrol_view.py"]))
        self.d=dict(schema=signed.DECISION_SCHEMA,policy_sha256=digest(self.policy),
            packet_sha256=digest(self.packet),previous_head=e["previous_head"],
            target_head=e["target_head"],issued_at=100,expires_at=200)

    def decision(self,**changes):
        d=self.d|changes
        msg=self.root/"message";msg.write_bytes(signed.DOMAIN+encode(d))
        sig=subprocess.check_output([OPENSSL,"pkeyutl","-sign","-inkey",str(self.key),
                    "-rawin","-in",str(msg)],timeout=5)
        return encode(d|{"signature":sig.hex()})

    def test_exact_signed_packet_and_staging_no_candidate_transaction(self):
        decision=self.decision()
        self.assertEqual(signed.authority(self.packet,decision,self.policy,self.public,now=150),
                         self.snapshot)
        wire=encode({"packet":base64.b64encode(self.packet).decode(),
                     "decision":base64.b64encode(decision).decode()})
        self.assertEqual(signed.input_envelope(wire),(self.packet,decision))
        parent=self.root/"protected";parent.mkdir(mode=0o700)
        stage,m=signed.claim_stage(self.snapshot,self.packet,decision,parent,upgrade,uid=os.getuid())
        self.assertEqual(upgrade.ManagedTransaction(m,stage).verify_payload(),dict(self.snapshot.payload))
        self.assertFalse((stage/"transaction.py").exists())
        self.assertFalse((stage/"state.json").exists())
        with self.assertRaises(FileExistsError):
            signed.claim_stage(self.snapshot,self.packet,decision,parent,upgrade,uid=os.getuid())

    def test_wrong_signature_expiry_policy_scope_and_packet_rejected(self):
        for decision in (self.decision(packet_sha256="0"*64),
                         self.decision(previous_head="0"*40),
                         self.decision(expires_at=149),
                         encode(json.loads(self.decision())|{"signature":"0"*128})):
            with self.subTest(decision=decision),self.assertRaises(ValueError):
                signed.authority(self.packet,decision,self.policy,self.public,now=150)
        for changes in ({"enabled":False},{"scope":["ops/runner/upgrade.py"]},
                        {"scope":["jocontrol_view.py","jotasks.py"]}):
            p=encode(json.loads(self.policy)|changes)
            with self.assertRaises(ValueError):
                signed.authority(self.packet,self.decision(policy_sha256=digest(p)),p,self.public,now=150)
        with self.assertRaises(ValueError):
            signed.authority(self.packet+b" ",self.decision(),self.policy,self.public,now=150)

    def test_inbox_only_regular_private_owner_file(self):
        directory=self.root/"inbox";directory.mkdir(mode=0o700)
        path=directory/"signed-update.json"
        self.assertIsNone(signed.inbox_bytes(path,uid=os.getuid()))
        path.write_bytes(b"data");path.chmod(0o600)
        self.assertEqual(signed.inbox_bytes(path,uid=os.getuid()),b"data")
        path.chmod(0o644)
        with self.assertRaises(ValueError):signed.inbox_bytes(path,uid=os.getuid())
        path.unlink();path.symlink_to(self.key)
        with self.assertRaises(OSError):signed.inbox_bytes(path,uid=os.getuid())
        path.unlink();os.mkfifo(path,0o600)
        with self.assertRaises(ValueError):signed.inbox_bytes(path,uid=os.getuid())

    def test_one_shot_units_pin_immutable_release_and_no_generic_root_command(self):
        fixed=Path("/opt/jotasks-managed/releases")/("a"*40)
        units=signed.unit_texts(fixed)
        self.assertEqual(set(units),{"jotasks-update.service","jotasks-update.timer"})
        self.assertIn("Type=oneshot",units["jotasks-update.service"])
        self.assertIn("ExecStart=/usr/bin/python3 -I -B "+str(fixed)+
                      "/ops/runner/signed_fixed_update.py --install-inbox",units["jotasks-update.service"])
        self.assertNotIn("/owner/",units["jotasks-update.service"])
        self.assertNotIn("Restart=",units["jotasks-update.service"])
        with self.assertRaises(ValueError):signed.unit_texts(Path("/tmp/source"))

    def test_nonroot_cannot_provision_or_disable(self):
        with patch.object(signed.os,"getuid",return_value=1000):
            with self.assertRaisesRegex(ValueError,"FIXED_UPDATE_LOCAL_ADMIN_REQUIRED"):
                signed.provision(self.public,Path("/unused"))
            with self.assertRaisesRegex(ValueError,"FIXED_UPDATE_LOCAL_ADMIN_REQUIRED"):
                signed.disable()

    def test_nonroot_cannot_dispatch_or_recover(self):
        with patch.object(signed.os,"getuid",return_value=1000):
            with self.assertRaisesRegex(ValueError,"FIXED_UPDATE_ROOT_REQUIRED"):
                signed.dispatch(self.packet,self.decision(),Path("/unused"))
            with self.assertRaisesRegex(ValueError,"FIXED_UPDATE_ROOT_REQUIRED"):
                signed.recover("a"*40,Path("/unused"))

    def test_policy_file_missing_blocks_before_any_dispatch(self):
        with patch.object(signed.os,"getuid",return_value=0),patch.object(signed.os,"geteuid",return_value=0), \
             patch("ops.runner.upgrade.protected"),patch.object(signed,"protected_config",side_effect=FileNotFoundError), \
             patch("ops.runner.fixed_update_handoff.verify_current") as verify, \
             patch("ops.runner.upgrade.ManagedTransaction.install") as install:
            with self.assertRaises(FileNotFoundError):
                signed.dispatch(self.packet,self.decision(),Path("/unused"))
            verify.assert_not_called();install.assert_not_called()


if __name__=="__main__":
    unittest.main()
