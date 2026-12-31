"""Only synthetic authority and offline host checks; never provider I/O."""
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import chatgpt_plan_transport as t
from test_runner_upgrade import upgrade


def meta(uid=65534, mode=stat.S_IFREG|0o755, size=6, dev=7, ino=8):
    return SimpleNamespace(st_uid=uid,st_mode=mode,st_size=size,
                           st_dev=dev,st_ino=ino,st_nlink=1,st_ctime_ns=9)


class RootAttestationTests(unittest.TestCase):
    def generate(self, st, raw=b'binary', end=None, current=None, uid=0):
        stream=io.BytesIO(raw)
        with patch.object(upgrade.os,'getuid',return_value=uid), \
             patch.object(upgrade.os,'geteuid',return_value=uid), \
             patch.object(upgrade,'protected') as parents, \
             patch.object(upgrade.os,'open',return_value=17) as opened, \
             patch.object(upgrade.os,'fdopen',return_value=stream), \
             patch.object(upgrade.os,'fstat',side_effect=[st,end or st]), \
             patch.object(Path,'lstat',return_value=current or st), \
             patch.object(stream,'fileno',return_value=17):
            result=upgrade.root_curl_attestation('a'*40)
            parents.assert_called_once_with(Path('/usr/bin'))
            opened.assert_called_once_with(Path('/usr/bin/curl'),
                os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
            return json.loads(result)

    def test_root_attests_exact_file_not_execution(self):
        expected=dict(schema='jotasks-root-curl-attestation-v1',owner_head='a'*40,
            path='/usr/bin/curl',host_uid=0,device=7,inode=8,mode=0o755,size=6,ctime_ns=9,
            sha256=hashlib.sha256(b'binary').hexdigest())
        with patch.object(upgrade.subprocess,'run') as run:
            self.assertEqual(self.generate(meta(uid=0)),expected)
            run.assert_not_called()

    def test_unprivileged_unknown_owner_writable_nonregular_and_drift_rejected(self):
        cases=[
            dict(st=meta(uid=0),uid=1000),
            dict(st=meta(uid=65534)),
            dict(st=meta(uid=0,mode=stat.S_IFREG|0o775)),
            dict(st=meta(uid=0,mode=stat.S_IFREG|0o644)),
            dict(st=meta(uid=0,mode=stat.S_IFLNK|0o755)),
            dict(st=meta(uid=0),raw=b'short'),
            dict(st=meta(uid=0),end=meta(uid=0,ino=99)),
            dict(st=meta(uid=0),current=meta(uid=0,ino=99)),
        ]
        for case in cases:
            with self.subTest(case=case),self.assertRaises(ValueError):
                self.generate(**case)


class NamespaceTrustTests(unittest.TestCase):
    def test_identity_namespace_only(self):
        for mapping,overflow,uid,want in (
            ('1000 1000 1\n','65534',1000,65534),
            ('0 1000 1\n','65534',1000,None),
            ('1000 1000 1\n0 0 1\n','65534',1000,None),
            ('1000 1000 1\n','1000',1000,None),
            ('0 0 1\n','65534',0,None),
        ):
            with self.subTest(mapping=mapping,overflow=overflow), \
                 patch.object(t.os,'getuid',return_value=uid), \
                 patch.object(t.os,'geteuid',return_value=uid), \
                 patch.object(Path,'read_text',side_effect=[mapping,overflow]):
                if want is None:
                    with self.assertRaises(ValueError):t._namespace_owner()
                else:self.assertEqual(t._namespace_owner(),want)

    def test_parent_chain_is_not_trusted_just_because_uid_overflows(self):
        good=meta(mode=stat.S_IFDIR|0o755)
        for bad in (meta(mode=stat.S_IFLNK|0o755),
                    meta(mode=stat.S_IFDIR|0o775),
                    meta(uid=1000,mode=stat.S_IFDIR|0o755)):
            with patch.object(Path,'lstat',return_value=bad), \
                 patch.object(t.os,'access',return_value=False):
                with self.assertRaises(ValueError):t._sealed_parents(Path('/a/b'),65534)
        with patch.object(Path,'lstat',return_value=good), \
             patch.object(t.os,'access',return_value=True):
            with self.assertRaises(ValueError):t._sealed_parents(Path('/a/b'),65534)
        with patch.object(Path,'lstat',return_value=good), \
             patch.object(t.os,'access',return_value=False):
            t._sealed_parents(Path('/a/b'),65534)

    def test_bounded_file_reader_rejects_symlink_writable_and_hardlink(self):
        with tempfile.TemporaryDirectory() as root:
            p=Path(root)/'file';p.write_bytes(b'abc');p.chmod(0o644)
            with patch.object(t,'_sealed_parents'),patch.object(t.os,'access',return_value=False):
                raw,_=t._sealed_bytes(p,os.getuid(),8)
                self.assertEqual(raw,b'abc')
                with self.assertRaises(ValueError):t._sealed_bytes(p,os.getuid(),2)
                p.chmod(0o666)
                with self.assertRaises(ValueError):t._sealed_bytes(p,os.getuid(),8)
                p.chmod(0o644)
                other=p.with_name('other');os.link(p,other)
                with self.assertRaises(ValueError):t._sealed_bytes(p,os.getuid(),8)
                other.unlink();other.symlink_to(p)
                with self.assertRaises(OSError):t._sealed_bytes(other,os.getuid(),8)

    def test_exact_attestation_binding_and_negative_cases(self):
        head='a'*40
        with tempfile.TemporaryDirectory() as root:
            root=Path(root);managed=root/'managed';expected=managed/'releases'/head
            expected.mkdir(parents=True)
            alias=managed/'owner';alias.symlink_to(expected)
            path=root/'curl';release=root/'release.json';proof=root/'curl-transport.json'
            binary=b'binary';st=meta()
            value=dict(schema='jotasks-root-curl-attestation-v1',owner_head=head,
                path=str(path),host_uid=0,device=7,inode=8,mode=0o755,size=6,ctime_ns=9,
                sha256=hashlib.sha256(binary).hexdigest())
            real_lstat=Path.lstat
            def lstat(p):
                return meta(mode=stat.S_IFLNK|0o777) if p==alias else real_lstat(p)
            def check(v=value, *, payload=binary, file_present=True, manifest_changes=None,
                      proof_hash=None):
                raw=json.dumps(v,sort_keys=True).encode()
                manifest=dict(owner_head=head,hardware_action='NONE',files={
                    'curl-transport.json':dict(source='/root-generated',size=len(raw),
                                               sha256=proof_hash or hashlib.sha256(raw).hexdigest())})
                manifest.update(manifest_changes or {})
                def reader(p,*args):
                    if p==release:return json.dumps(manifest).encode(),meta()
                    if p==proof:
                        if not file_present:raise FileNotFoundError()
                        return raw,meta()
                    if p==path:return payload,st
                    raise AssertionError('unexpected path')
                with patch.multiple(t,CURL=str(path),RELEASE=release,MANAGED=managed,
                        __file__=str(expected/'chatgpt_plan_transport.py')), \
                     patch.object(t,'_namespace_owner',return_value=65534), \
                     patch.object(t,'_sealed_parents'), \
                     patch.object(t,'_sealed_bytes',side_effect=reader), \
                     patch.object(Path,'lstat',lstat):
                    t._namespace_curl(path)
            check()
            for v in (value|{'host_uid':65534},value|{'host_uid':False},
                      value|{'owner_head':'b'*40},value|{'inode':99},
                      value|{'mode':0o777},value|{'ctime_ns':10},value|{'sha256':'0'*64},
                      value|{'extra':'unknown'},value|{'path':'/other'}):
                with self.subTest(v=v),self.assertRaises(ValueError):check(v)
            for kwargs in (dict(payload=b'changed'),dict(proof_hash='f'*64),
                           dict(manifest_changes={'hardware_action':'OTHER'}),
                           dict(manifest_changes={'files':{}})):
                with self.subTest(kwargs=kwargs),self.assertRaises(ValueError):check(**kwargs)
            with self.assertRaises(FileNotFoundError):check(file_present=False)
            alias.unlink();alias.symlink_to(managed/'releases'/('b'*40))
            with self.assertRaises(ValueError):check()

    def test_unmapped_file_without_proof_cannot_execute_curl(self):
        with patch.object(Path,'stat',return_value=meta()), \
             patch.object(t,'_namespace_curl',side_effect=ValueError('UNTRUSTED_TRANSPORT')), \
             patch.object(t.subprocess,'run') as run:
            with self.assertRaises(ValueError):t._version()
            run.assert_not_called()
