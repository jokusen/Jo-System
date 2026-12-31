"""Execute generated rollback logic against temporary paths, never root/systemd."""
import ast
from pathlib import Path
import tempfile
import types
import unittest

class InstallerTests(unittest.TestCase):
    def setUp(self):
        source=(Path(__file__).resolve().parents[1]/'ops/runner/build_installer.py').read_text()
        tree=ast.parse(source)
        node=next(n for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='script' for t in n.targets))
        template=node.value.func.value.value
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.dest=self.root/'installed';self.dest.mkdir()
        unit=self.root/'service';self.events=[]
        generated=template.replace('RELEASE_LITERAL',repr({'files':{}})).replace('/var/lib/jotasks-runner',str(self.root/'state'))
        self.generated=generated
        self.ns={'__name__':'installer_test'};exec(compile(generated,'generated-installer','exec'),self.ns)
        self.ns.update(DEST=self.dest,UNIT=unit,SOCKET_UNIT=self.root/'socket-unit',command=lambda args:self.events.append(args),
            userrun=lambda *args:self.events.append(('user',args)))
        self.ns['subprocess']=types.SimpleNamespace(run=lambda *args,**kw:types.SimpleNamespace(returncode=3),DEVNULL=-3)
    def test_partial_copy_rollback_does_not_execute_missing_activation(self):
        (self.dest/'daemon.py').write_text('partial')
        # Simulate root ownership; preserve all other real filesystem metadata.
        real=self.ns['os'].geteuid()
        self.assertEqual(self.dest.stat().st_uid,real)
        source=self.ns['rollback'].__code__
        # This test runs as UID1000. Provide root-owned path metadata solely for
        # the fixed DEST assertion; all mutations are real temporary files.
        from unittest.mock import patch
        original=Path.stat
        def metadata(path,*args,**kwargs):
            st=original(path,*args,**kwargs)
            if path==self.dest:
                fields=list(st);fields[4]=0
                return self.ns['os'].stat_result(fields)
            return st
        with patch.object(Path,'stat',metadata):self.ns['rollback']()
        self.assertFalse(self.dest.exists())
        self.assertFalse(any(e[0]=='user' for e in self.events))

    def test_generated_install_directory_is_traversable_under_private_umask(self):
        # Execute the actual generated setup statements, not a test copy of
        # their requested modes. mkdir(mode=0755) alone is masked to0700.
        import os,stat
        self.dest.rmdir()
        tree=ast.parse(self.generated)
        main=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='main')
        start=next(i for i,n in enumerate(main.body) if isinstance(n,ast.Expr) and isinstance(n.value,ast.Call) and isinstance(n.value.func,ast.Attribute) and isinstance(n.value.func.value,ast.Name) and n.value.func.value.id=='DEST' and n.value.func.attr=='mkdir')
        end=next(i for i in range(start,len(main.body)) if isinstance(main.body[i],ast.Try))
        previous=os.umask(0o077)
        try:exec(compile(ast.Module(body=main.body[start:end],type_ignores=[]),'generated-setup','exec'),self.ns)
        finally:os.umask(previous)
        self.assertEqual(stat.S_IMODE(self.dest.stat().st_mode),0o755)
        self.assertEqual(self.dest.stat().st_mode & 0o022,0)

    def test_repair_requires_known_release_and_unchanged_root_files(self):
        import hashlib,json,os
        from unittest.mock import patch
        payload=self.dest/'daemon.py';payload.write_bytes(b'approved')
        release={'owner_head':'6e0b16736f1f7d59251ffff361e270dafccf10e4','files':{'daemon.py':{'sha256':hashlib.sha256(b'approved').hexdigest()}}}
        (self.dest/'release.json').write_text(json.dumps(release))
        original=Path.stat
        def root_metadata(path,*args,**kwargs):
            value=original(path,*args,**kwargs)
            if path==self.dest or self.dest in path.parents:
                fields=list(value);fields[4]=0;return os.stat_result(fields)
            return value
        with patch.object(Path,'stat',root_metadata):
            self.ns['verify_previous_installation']()
            payload.write_bytes(b'modified')
            with self.assertRaisesRegex(ValueError,'CHANGED_REPAIR_BASE'):self.ns['verify_previous_installation']()
            release['owner_head']='0'*40;(self.dest/'release.json').write_text(json.dumps(release))
            with self.assertRaisesRegex(ValueError,'UNEXPECTED_REPAIR_BASE'):self.ns['verify_previous_installation']()
        self.assertEqual(self.events,[])

    def test_rollback_removes_only_both_fixed_units_after_stopping_them(self):
        self.dest.rmdir()
        unit=self.ns['UNIT'];unit.write_text('fixed service')
        socket_unit=self.root/'socket-unit';socket_unit.write_text('fixed socket')
        self.ns['SOCKET_UNIT']=socket_unit
        calls=[]
        self.ns['subprocess'].run=lambda args,**kw:(calls.append(args) or types.SimpleNamespace(returncode=3))
        self.ns['rollback']()
        self.assertFalse(unit.exists());self.assertFalse(socket_unit.exists())
        self.assertTrue(any('stop' in args and 'jotasks-runner.socket' in args and 'jotasks-runner.service' in args for args in calls))
