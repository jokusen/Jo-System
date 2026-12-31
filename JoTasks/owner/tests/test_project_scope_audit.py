"""Actual HTTPS owner scope audit using temporary DB and synthetic credentials/GETs."""
import copy
import http.cookies as cookies
import json
import re
import time
import unittest
from unittest.mock import patch

import jocontrol_approval_http as http
import jotasks
import project_scope_audit as audit
import project_work_binding as b
import project_work_reader as reader
import software_change_contract as c
import test_project_review_forms as forms

KEY=b"x"*32
PASSWORD="fixture-password-only"
TOKEN="a"*48


class ProjectScopeAuditTests(unittest.TestCase):
    def setUp(self):
        ui=forms.ProjectReviewFormsTests("test_authenticated_preview_register_and_no_dispatch")
        ui.setUp()
        self.addCleanup(ui.doCleanups)
        self.ui=ui
        self.addCleanup(http.discard,TOKEN)
        jotasks.SESSIONS.clear()
        jotasks.SESSIONS[TOKEN]=time.time()+300
        ui.ui.cookies=cookies.SimpleCookie("jt_session="+TOKEN)
        self.csrf=jotasks.jocontrol_forms.csrf_token(TOKEN)
        self.read=self.enterContext(patch.object(reader,"read_review",side_effect=ui.read))
        self.key=self.enterContext(patch.object(http,"read_key",return_value=KEY))
        self.pw=self.enterContext(patch.object(jotasks,"verify_password",side_effect=lambda x:x==PASSWORD))
        status,_,_=ui.ui.request("/development/handoff/project-register",ui.confirm|{"csrf":self.csrf})
        self.assertEqual(status,200)
        self.job=jotasks.list_jobs()[0]["id"]
        self.form={"csrf":self.csrf,"job_id":str(self.job)}

    def row(self):
        with jotasks.db() as conn:
            return dict(conn.execute("SELECT * FROM jobs WHERE id=?",(self.job,)).fetchone())

    def preview(self):
        status,_,page=self.ui.ui.request("/development/project-scope/preview",self.form)
        self.assertEqual(status,200)
        self.assertIn(self.ui.expected["scope_sha256"],page)
        m=re.search(r"UMFANG #\d+ [a-f0-9]{12} [a-f0-9]{8}",page)
        self.assertIsNotNone(m)
        return self.form|{"confirmation":m[0],"password":PASSWORD}

    def confirm(self,form):
        return self.ui.ui.request("/development/project-scope/confirm",form)[0]

    def test_exact_reauthenticated_audit_once_and_still_paused(self):
        before=self.row()
        form=self.preview()
        self.assertEqual(self.confirm(form),303)
        after=self.row()
        self.assertEqual({k:v for k,v in before.items() if k!="result"},
                         {k:v for k,v in after.items() if k!="result"})
        record=json.loads(after["result"])
        self.assertEqual(b.original_review(record),self.ui.expected)
        self.assertEqual(record["local_scope_audit"]["decision"],audit.DECISION)
        self.assertFalse(record["local_scope_audit"]["execution_authorized"])
        self.assertNotIn("mac_sha256",after["result"])
        self.assertNotIn(PASSWORD,after["result"])
        self.assertNotIn("approval_id\"",after["result"])
        self.assertFalse(jotasks.run_next())
        self.assertEqual(self.confirm(form),409)
        self.assertEqual(self.row(),after)
        self.assertIn("Lokaler Umfangsnachweis gespeichert",self.ui.ui.request()[2])

    def test_wrong_password_consumes_preview(self):
        before=self.row();form=self.preview()
        self.assertEqual(self.confirm(form|{"password":"wrong-password-value"}),409)
        self.assertEqual(self.confirm(form),409)
        self.assertEqual(self.row(),before)

    def test_origin_csrf_and_auth_before_preview_read(self):
        n=self.read.call_count
        path="/development/project-scope/preview"
        self.assertEqual(self.ui.ui.request(path,self.form,origin="https://foreign")[0],403)
        self.assertEqual(self.ui.ui.request(path,self.form|{"csrf":"bad"})[0],403)
        self.assertEqual(self.ui.ui.request(path,self.form,use_cookies=False)[0],401)
        self.assertEqual(self.read.call_count,n)

    def test_key_change_and_expired_preview(self):
        before=self.row();form=self.preview()
        self.key.return_value=b"y"*32
        self.assertEqual(self.confirm(form),409)
        self.key.return_value=KEY
        form=self.preview()
        with patch.object(http.time,"monotonic",return_value=time.monotonic()+121):
            self.assertEqual(self.confirm(form),409)
        self.assertEqual(self.row(),before)

    def test_remote_drift_or_logout_never_records(self):
        before=self.row();form=self.preview()
        self.read.side_effect=lambda *a: (None,None,self.ui.expected|{"expected_head_sha":"0"*40})
        self.assertEqual(self.confirm(form),409)
        self.read.side_effect=self.ui.read
        form=self.preview()
        def revoked(*args):
            result=self.ui.read(*args)
            jotasks.SESSIONS.clear()
            return result
        self.read.side_effect=revoked
        self.assertEqual(self.confirm(form),409)
        self.assertEqual(self.row(),before)

    def test_private_receipt_mac_and_row_compare_and_swap(self):
        before=self.row()
        row,record,original=jotasks._project_scope_inputs(self.job)
        expected=audit.draft(self.job,record,original)
        receipt=audit.sign_receipt(expected,key=KEY,now=100)
        for supplied in (receipt|{"mac_sha256":"0"*64},
                         receipt|{"expires_at":99},receipt|{"draft":expected|{"job_id":99}}):
            with self.assertRaises(c.ContractRejected):
                with jotasks.db() as conn:
                    audit.consume(conn,self.job,expected_row=row,current_binding=original,
                                  receipt=supplied,key=KEY,now=101)
            self.assertEqual(self.row(),before)
        with jotasks.db() as conn:
            conn.execute("UPDATE jobs SET status='done' WHERE id=?",(self.job,))
        with self.assertRaises(c.ContractRejected):
            with jotasks.db() as conn:
                audit.consume(conn,self.job,expected_row=row,current_binding=original,
                              receipt=receipt,key=KEY,now=101)

    def test_audit_cannot_change_binding_or_authority(self):
        self.assertEqual(self.confirm(self.preview()),303)
        record=json.loads(self.row()["result"])
        for change in ({"execution_authorized":True},{"checked_at":0},
                       {"draft":record["local_scope_audit"]["draft"]|{"head":"0"*40}}):
            bad=copy.deepcopy(record)
            bad["local_scope_audit"].update(change)
            with self.assertRaises(c.ContractRejected):b.original_review(bad)


if __name__=="__main__":
    unittest.main()
