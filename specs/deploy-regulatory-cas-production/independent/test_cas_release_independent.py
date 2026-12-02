"""Independent verifier tests for the CAS-only release scripts. LOCAL ONLY.

Scripts are never run as tools: they are AST-split (definitions vs. the final try-block), executed in
a private namespace with mocked systemd/PG/HTTP/sudo, against temporary directories and local Git
(fixtures cloned from repo.git). No network, no SSH, no .env.
Run: python -B -m unittest discover -s tests/independent -p 'test_cas_release_independent.py' -q
"""
import ast
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
OPS = ROOT / 'ops'
REPO = ROOT / 'repo.git'
BUNDLE_SRC = ROOT / 'artifacts/search-tools-cas-09610a1-to-168ae95.bundle'
BASE = '09610a19931a1b862dd4f8b7020c170efbab65f5'
TARGET = '168ae957b3ad08fb18692018e7e0235a96281723'
SECRET = 'FICTIONAL_CREDENTIAL_MUST_NOT_PRINT'
LIVE_NAME = 'search-tools-pg-release-20261005T101557Z-09610a1-clean'
NEW_NAME = 'search-tools-pg-release-20261006T010000Z-168ae95-clean'
DROPIN = 'zzzzzzzzzzzzzz-cas-168ae95.conf'


def split_script(filename, args=('--production',)):
    path = OPS / filename
    tree = ast.parse(path.read_text(), filename=str(path))
    main = next(n for n in tree.body if isinstance(n, ast.Try))
    prefix = [n for n in tree.body[:tree.body.index(main)] if not isinstance(n, ast.Expr)]
    ns = {}
    with mock.patch.object(sys, 'argv', [str(path), *args]):
        exec(compile(ast.Module(body=prefix, type_ignores=[]), str(path), 'exec'), ns)
    return ns, compile(ast.Module(body=[main], type_ignores=[]), str(path), 'exec')


def git_out(*args):
    r = subprocess.run(['git', *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    if r.returncode:
        raise AssertionError('git fixture failed: ' + r.stderr.decode())
    return r.stdout


def blob(rev, name):
    return git_out('--git-dir=' + str(REPO), 'show', rev + ':' + name)


def tree_digest(path):
    out = {}
    for p in sorted(Path(path).rglob('*')):
        if '.git/index' in str(p) or p.name.endswith('.lock'):
            continue
        if p.is_symlink():
            out[str(p)] = 'L:' + os.readlink(p)
        elif p.is_file():
            out[str(p)] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


# ============================================================ Q1 ==========
class Q1Lock(unittest.TestCase):
    def test_constants_and_flag_gate(self):
        for f in ('prepare_cas_release.py', 'switch_cas_release.py'):
            for bad in ((), ('--staging',), ('--production', '--x'), ('production',), ('--production=1',)):
                with self.subTest(f=f, args=bad), self.assertRaisesRegex(SystemExit, 'PRODUCTION_ONLY'):
                    split_script(f, bad)
            ns, _ = split_script(f)
            self.assertEqual((ns['BASE'], ns['TARGET']), (BASE, TARGET))
            self.assertEqual(ns['WEB'], 'search-tools-pg.service')
            self.assertEqual(ns['WORKER'], 'search-tools-import-worker.service')
            self.assertEqual(ns['DROPIN_NAME'], DROPIN)
            self.assertEqual(str(ns['LIVE']), '/opt/' + LIVE_NAME)
            self.assertEqual(str(ns['CHECKPOINT_DIR']), '/var/backups/search-tools-production/cas-release-168ae95')
        p, _ = split_script('prepare_cas_release.py')
        self.assertRegex(p['CANDIDATE'].name, r'^search-tools-pg-release-\d{8}T\d{6}Z-168ae95-clean$')

    def test_dropin_sorts_after_all_known_dropins(self):
        for old in ('zzzzzzzzzz-rme-2ec9b6c.conf', 'zzzzzzzzzzz-ui-1d47a17.conf',
                    'zzzzzzzzzzzzz-qto-09610a1.conf'):
            self.assertGreater(DROPIN.encode(), old.encode(), old)
        # adversarial: a name that is NOT smaller must be detected by the rule used in activate
        self.assertFalse(DROPIN.encode() > 'zzzzzzzzzzzzzzz-later.conf'.encode())

    def test_larger_or_equal_dropin_blocks_install_without_partial_write(self):
        for existing in ('zzzzzzzzzzzzzzz-later.conf', DROPIN):
            with self.subTest(existing=existing), tempfile.TemporaryDirectory() as t:
                s, _ = split_script('switch_cas_release.py')
                t = Path(t)
                sysd = t / 'sysd'
                for u in (s['WEB'], s['WORKER']):
                    (sysd / (u + '.d')).mkdir(parents=True)
                (sysd / (s['WORKER'] + '.d') / existing).write_text('foreign')
                cp = t / 'cp'
                new = t / NEW_NAME
                new.mkdir()
                lau = Path(str(new) + '-launchers-rme')
                for u, r in ((s['WEB'], 'web'), (s['WORKER'], 'worker')):
                    (cp / (u + '.d')).mkdir(parents=True)
                    (cp / (u + '.d') / DROPIN).write_bytes(s['dropin_content'](new, lau / (r + '.py')))
                s.update(SYSTEMD_ROOT=sysd, CHECKPOINT_DIR=cp, CANDIDATE=new)
                with mock.patch.object(s['os'], 'fsync'), self.assertRaises(s['GateFailure']) as cm:
                    s['activate_production_release']({'launchers_new': str(lau)})
                self.assertEqual(str(cm.exception), 'PRODUCTION_DROPIN_LAST_UNUSED')
                self.assertFalse((sysd / (s['WEB'] + '.d') / DROPIN).exists())


# ============================================================ Q2 ==========
class PrepareFixture(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory(prefix='cas-ind-')
        self.addCleanup(self._t.cleanup)
        self.root = Path(self._t.name).resolve()
        self.p, self.main = split_script('prepare_cas_release.py')
        self.live = self.root / LIVE_NAME
        self.new = self.root / NEW_NAME
        self.shared = self.root / 'venv'
        (self.shared / 'bin').mkdir(parents=True)
        (self.shared / 'bin/python').write_bytes(b'x')
        self.backups = self.root / 'backups'
        self.backups.mkdir()
        self.cp = self.backups / 'cas-release-168ae95'
        self.bundle = self.root / 'b.bundle'
        shutil.copyfile(BUNDLE_SRC, self.bundle)
        self.make_live(BASE)
        self.lau = self.root / (LIVE_NAME + '-launchers-qto')
        self.lau.mkdir()
        for r in ('web', 'worker'):
            f = self.lau / (r + '.py')
            f.write_text("root='%s'; marker='%s'\nother=1\n" % (self.live, SECRET))
            f.chmod(0o640)
        self.calls = []

    def make_live(self, rev):
        git_out('init', '--quiet', str(self.live))
        git_out('-C', str(self.live), 'fetch', '--quiet', str(REPO), rev)
        git_out('-C', str(self.live), 'checkout', '--quiet', '--detach', rev)
        (self.live / '.venv').symlink_to(self.shared, target_is_directory=True)
        self.live.chmod(0o755)

    def gitrun(self, *args, **kw):
        self.calls.append(args)
        assert args[0] == 'git'
        r = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
        if r.returncode:
            raise self.p['GateFailure'](kw.get('gate', 'DEPLOY_USER_COMMAND'))
        return r.stdout.decode().strip()

    def run_prepare(self, **over):
        ns = self.p
        ns.update(LIVE=self.live, CANDIDATE=self.new, BACKUP_ROOT=self.backups, CHECKPOINT_DIR=self.cp,
                  STATE=self.cp / 'prepared.json', BUNDLE=self.bundle, as_deploy=self.gitrun,
                  service_info=lambda name: self.lau / ('web.py' if name == ns['WEB'] else 'worker.py'))
        ns.update(over)
        out = io.StringIO()
        owner = types.SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid())
        code = None
        with mock.patch('pwd.getpwnam', return_value=owner), \
                mock.patch.object(shutil, 'disk_usage', return_value=types.SimpleNamespace(free=10 * 1024 ** 3)), \
                mock.patch.object(subprocess, 'run', side_effect=lambda a, *x, **k: (_ for _ in ()).throw(
                    AssertionError('direct subprocess not allowed: ' + str(a[0])))) if False else contextlib.nullcontext(), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                exec(self.main, ns)
            except SystemExit as e:
                code = e.code
        self.assertNotIn(SECRET, out.getvalue())
        return code, out.getvalue()


class Q2Prepare(PrepareFixture):
    def test_success_is_immutable_and_exact(self):
        before = tree_digest(self.live)
        head_before = git_out('-C', str(self.live), 'rev-parse', 'HEAD').strip()
        code, out = self.run_prepare()
        self.assertIsNone(code, out)
        self.assertIn('PREPARE complete', out)
        self.assertEqual(tree_digest(self.live), before)
        self.assertEqual(git_out('-C', str(self.live), 'rev-parse', 'HEAD').strip(), head_before.strip())
        self.assertEqual(git_out('-C', str(self.new), 'rev-parse', 'HEAD').decode().strip(), TARGET)
        self.assertEqual(git_out('-C', str(self.new), 'symbolic-ref', '-q', 'HEAD') if False else
                         subprocess.run(['git', '-C', str(self.new), 'symbolic-ref', '-q', 'HEAD'],
                                        stdout=subprocess.PIPE).returncode, 1)  # detached
        self.assertEqual(git_out('-C', str(self.new), 'status', '--porcelain', '--untracked-files=all'), b'')
        self.assertEqual((self.new / '.venv').resolve(), self.shared)
        self.assertEqual(oct(self.new.stat().st_mode & 0o7777), oct(self.live.stat().st_mode & 0o7777))
        # only git was ever invoked; nothing touches systemd/psql
        self.assertTrue(all(c[0] == 'git' for c in self.calls))
        # launchers: only path replaced, manifest consistent, mode kept
        nl = Path(str(self.new) + '-launchers-rme')
        st = json.loads((self.cp / 'prepared.json').read_text())
        for r in ('web', 'worker'):
            data = (nl / (r + '.py')).read_text()
            self.assertEqual(data, "root='%s'; marker='%s'\nother=1\n" % (self.new, SECRET))
            self.assertEqual(st['launcher_hashes'][r + '.py'], hashlib.sha256(data.encode()).hexdigest())
            self.assertEqual((nl / (r + '.py')).stat().st_mode & 0o777, 0o640)
        # exactly two staged drop-ins with exact content
        staged = sorted(p.relative_to(self.cp).as_posix() for p in self.cp.rglob('*') if p.is_file())
        self.assertEqual(staged, sorted(['prepared.json',
                                         self.p['WEB'] + '.d/' + DROPIN, self.p['WORKER'] + '.d/' + DROPIN]))
        want = ('[Service]\nWorkingDirectory=%s\nExecStart=\nExecStart="%s" "-I" "-B" "%s"\n'
                % (self.new, self.new / '.venv/bin/python', nl / 'web.py')).encode()
        self.assertEqual((self.cp / (self.p['WEB'] + '.d') / DROPIN).read_bytes(), want)
        self.assertEqual((st['baseline_commit'], st['target_commit']), (BASE, TARGET))

    def test_candidate_contains_required_files_and_unchanged_deps(self):
        self.run_prepare()
        for f in ('regulatory.py', 'regulatory_manual.py', 'regulatory_import_jobs.py', 'admin_regulatory.py',
                  'static/regulatory_manual.js', 'templates/_user_nav.html', 'templates/admin_regulatory.html',
                  'sql/migration_033_regulatory_manual_edit.sql'):
            self.assertTrue((self.new / f).is_file(), f)
        for path in ('requirements.txt', 'sql/'):
            self.assertEqual(git_out('--git-dir=' + str(REPO), 'diff', '--name-only', BASE, TARGET, '--', path), b'')

    # --- negatives ---
    def stops(self, gate, **over):
        before = tree_digest(self.live)
        code, out = self.run_prepare(**over)
        self.assertEqual(code, 1, out)
        self.assertIn('gate=' + gate, out)
        self.assertNotIn('PREPARE complete', out)
        self.assertEqual(tree_digest(self.live), before)
        return out

    def test_wrong_baseline_head(self):
        shutil.rmtree(self.live)
        parent = git_out('--git-dir=' + str(REPO), 'rev-parse', BASE + '~1').decode().strip()
        self.make_live(parent)
        self.stops('LIVE_BASELINE_COMMIT')
        self.assertFalse(self.new.exists())

    def test_dirty_baseline(self):
        (self.live / 'stray.txt').write_text('x')
        self.stops('LIVE_CHECKOUT_CLEAN')
        (self.live / 'stray.txt').unlink()
        (self.live / 'regulatory.py').write_text('tampered')
        self.stops('LIVE_CHECKOUT_CLEAN')

    def test_existing_checkpoint_or_candidate(self):
        self.cp.mkdir()
        self.stops('PRODUCTION_CHECKPOINT_UNUSED')
        self.cp.rmdir()
        self.new.mkdir()
        self.stops('PREPARE_ARTIFACTS_ABSENT')

    def test_wrong_bundle_head_constant(self):
        self.stops('BUNDLE_TARGET_HEAD', TARGET='0' * 40)

    def test_corrupt_bundle(self):
        data = self.bundle.read_bytes()
        self.bundle.write_bytes(data[:len(data) // 2])
        before = tree_digest(self.live)
        code, out = self.run_prepare()
        self.assertEqual(code, 1)
        self.assertRegex(out, r'gate=(BUNDLE_VERIFY|CANDIDATE_FETCH_BUNDLE)')
        self.assertNotIn('PREPARE complete', out)
        self.assertEqual(tree_digest(self.live), before)
        self.assertFalse(self.cp.exists())

    def test_bundle_symlink_rejected(self):
        link = self.root / 'l.bundle'
        link.symlink_to(self.bundle)
        before = tree_digest(self.live)
        code, out = self.run_prepare(BUNDLE=link)
        self.assertEqual(code, 1)
        self.assertIn('UNEXPECTED_', out)  # O_NOFOLLOW refusal, never fetched
        self.assertFalse(self.new.exists())

    def hook(self, needle, result):
        orig = self.gitrun

        def run(*args, **kw):
            if all(n in args for n in needle):
                return result() if callable(result) else result
            return orig(*args, **kw)
        self.p['as_deploy'] = run
        return run

    def test_migrations_changed(self):
        run = self.hook(('diff', 'sql/'), 'sql/migration_034.sql')
        self.stops('MIGRATIONS_UNCHANGED', as_deploy=run)

    def test_requirements_changed(self):
        run = self.hook(('diff', 'requirements.txt'), 'requirements.txt')
        self.stops('REQUIREMENTS_UNCHANGED', as_deploy=run)

    def test_missing_file_in_candidate(self):
        orig = self.gitrun

        def run(*args, **kw):
            r = orig(*args, **kw)
            if 'checkout' in args:
                (self.new / 'regulatory_manual.py').unlink()
            if 'status' in args and str(self.new) in args:
                return ''
            return r
        self.stops('CANDIDATE_FILES_PRESENT', as_deploy=run)

    def test_launcher_without_old_release_reference_or_with_extra_file(self):
        (self.lau / 'web.py').write_text('nothing\n')
        self.stops('LAUNCHER_OLD_RELEASE_REFERENCE')
        shutil.rmtree(self.new, ignore_errors=True)
        (self.lau / 'web.py').write_text("root='%s'\n" % self.live)
        (self.lau / 'data.json').write_text('{}')
        shutil.rmtree(self.new, ignore_errors=True)
        self.stops('LAUNCHER_COPY_NON_PYTHON_OR_SYMLINK')

    def test_no_privilege_sudo_denied_never_reaches_mutation(self):
        def denied(*a, **k):
            raise self.p['GateFailure'](k.get('gate', 'DEPLOY_USER_COMMAND'))
        self.stops('LIVE_COMMIT_READ', as_deploy=denied)
        self.assertFalse(self.new.exists() or self.cp.exists())

    def test_secret_exception_is_not_printed(self):
        def boom(*a, **k):
            raise RuntimeError(SECRET)
        code, out = self.run_prepare(as_deploy=boom)
        self.assertEqual(code, 1)
        self.assertRegex(out, r'gate=UNEXPECTED_[A-Z_]+')

    def test_candidate_not_dirty_by_venv_symlink_and_never_writes_live(self):
        self.run_prepare()
        # source never contains a systemd write / service control verb
        src = (OPS / 'prepare_cas_release.py').read_text()
        for bad in ('daemon-reload', "'stop'", "'restart'", 'psql', 'pg_dump', 'pg_restore'):
            self.assertNotIn(bad, src)
        self.assertEqual(re.findall(r"'systemctl',\s*'(\w+)'", src), ['show', 'show'])
        tree = ast.parse(src)
        uses = [n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == 'SYSTEMD_ROOT']
        self.assertEqual(len(uses), 1)  # assignment only


# ============================================================ Q6 static =====
class Q6Static(unittest.TestCase):
    def test_gate_failures_are_literals(self):
        for f in ('prepare_cas_release.py', 'switch_cas_release.py'):
            tree = ast.parse((OPS / f).read_text())
            for n in ast.walk(tree):
                if isinstance(n, ast.Call) and getattr(n.func, 'id', '') == 'GateFailure':
                    for a in n.args:
                        ok = isinstance(a, ast.Constant) or (isinstance(a, ast.Name) and a.id == 'gate') or (isinstance(a, ast.IfExp) and isinstance(a.body, ast.Constant) and isinstance(a.orelse, ast.Constant)) or (
                            isinstance(a, ast.BinOp) and all(isinstance(x, (ast.Constant, ast.Name, ast.Call))
                                                             for x in (a.left, a.right)))
                        self.assertTrue(ok, f + ':' + str(n.lineno))

    def test_no_env_file_reads_or_credential_printing(self):
        for f in ('prepare_cas_release.py', 'switch_cas_release.py'):
            src = (OPS / f).read_text()
            self.assertNotIn('.env"', src)
            self.assertNotIn("'.env'", src)
        # SQL is read-only: no write verbs inside any SQL string literal of the switch
        tree = ast.parse((OPS / 'switch_cas_release.py').read_text())
        sql = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
               and re.match(r'\s*(SELECT|SHOW)', n.value)]
        self.assertGreater(len(sql), 5)
        for s in sql:
            self.assertIsNone(re.search(r'\b(INSERT|UPDATE|DELETE|ALTER|CREATE|DROP|TRUNCATE|COPY|VACUUM|GRANT)\b',
                                        s, re.I), s)

    def test_query_forces_read_only_session(self):
        s, _ = split_script('switch_cas_release.py')
        seen = {}

        def fake(args, env=None, **k):
            seen['env'] = env
            return types.SimpleNamespace(returncode=0, stdout='1\n')
        with mock.patch.object(subprocess, 'run', fake):
            s['query']({'PGDATABASE': 'x'}, 'SELECT 1')
        self.assertIn('default_transaction_read_only=on', seen['env']['PGOPTIONS'])

    def test_runbook(self):
        rb = (ROOT / 'RUNBOOK.md').read_text()
        self.assertIn('Chưa chạy', rb)
        for m in re.finditer(r'\bssh (\S+)', rb):
            self.assertEqual(m.group(1).strip('`'), 'python')
        for m in re.finditer(r'\bscp \S+ (\S+)', rb):
            self.assertTrue(m.group(1).startswith('python:'), m.group(0))
        self.assertNotRegex(rb, r'\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b')
        for name, h in (('search-tools-cas-09610a1-to-168ae95.bundle', ROOT / 'artifacts/search-tools-cas-09610a1-to-168ae95.bundle'),
                        ('prepare_cas_release.py', OPS / 'prepare_cas_release.py'),
                        ('switch_cas_release.py', OPS / 'switch_cas_release.py')):
            digest = hashlib.sha256(h.read_bytes()).hexdigest()
            self.assertIn(digest, rb, name)
        self.assertIn('ROLLBACK_UNCONFIRMED', rb)
        self.assertIn('PO', rb)


# ============================================================ Q3-Q5 =========
class SwitchFlow(unittest.TestCase):
    css_target = blob(TARGET, 'static/regulatory_manual.js')
    css_base = blob(BASE, 'static/regulatory_manual.js')

    def build(self):
        self._t = tempfile.TemporaryDirectory(prefix='cas-ind-sw-')
        self.addCleanup(self._t.cleanup)
        r = self.root = Path(self._t.name).resolve()
        s, main = split_script('switch_cas_release.py')
        self.s, self.main = s, main
        self.old, self.new = r / LIVE_NAME, r / NEW_NAME
        self.shared = r / 'venv'
        for d in (self.old, self.new, self.shared / 'bin'):
            d.mkdir(parents=True)
        (self.shared / 'bin/python').write_bytes(b'x')
        for d in (self.old, self.new):
            (d / '.venv').symlink_to(self.shared, target_is_directory=True)
            d.chmod(0o755)
        (self.new / 'static').mkdir()
        (self.new / 'static/regulatory_manual.js').write_bytes(self.css_target)
        self.dest = Path(str(self.new) + '-launchers-rme')
        self.dest.mkdir()
        hashes = {}
        for role in ('web', 'worker'):
            (self.dest / (role + '.py')).write_text('x=%s\n' % role)
            hashes[role + '.py'] = hashlib.sha256((self.dest / (role + '.py')).read_bytes()).hexdigest()
        self.cp = r / 'cp'
        self.systemd = r / 'systemd'
        for u in (s['WEB'], s['WORKER']):
            (self.cp / (u + '.d')).mkdir(parents=True)
            (self.systemd / (u + '.d')).mkdir(parents=True)
            (self.systemd / (u + '.d') / 'zzzzzzzzzzzzz-qto-09610a1.conf').write_text('[Service]\n#old\n')
        for u, role in ((s['WEB'], 'web'), (s['WORKER'], 'worker')):
            (self.cp / (u + '.d') / DROPIN).write_bytes(s['dropin_content'](self.new, self.dest / (role + '.py')))
        self.state = {'profile': 'production', 'web': s['WEB'], 'worker': s['WORKER'], 'owner': s['OWNER'],
                      'live': str(self.old), 'candidate': str(self.new), 'baseline_commit': BASE,
                      'target_commit': TARGET, 'database_name': s['DATABASE'], 'dropin_name': DROPIN,
                      'launchers_new': str(self.dest), 'launcher_hashes': hashes,
                      'venv_target': str(self.shared)}
        (self.cp / 'prepared.json').write_text(json.dumps(self.state))
        s.update(LIVE=self.old, OLD_LIVE=self.old, CANDIDATE=None, CHECKPOINT_DIR=self.cp,
                 STATE=self.cp / 'prepared.json', MILESTONE=self.cp / 'switch-state.json',
                 SYSTEMD_ROOT=self.systemd, BACKUP_ROOT=r)

    def installed(self, unit):
        return (self.systemd / (unit + '.d') / DROPIN).exists()

    def flow(self, fault=None, mutate_state=None, euid=0):
        self.build()
        s, run = self.s, {}
        if mutate_state:
            mutate_state(self)
        running = {s['WEB']: True, s['WORKER']: True}
        self.running, self.trace, self.commands, self.sql = running, [], [], []
        queue = {'v': '0|0'}
        counts = {'v': '10|20|30|2|5'}
        served = {'css': self.css_target, 'status': 200, 'login': 200}
        F = lambda name: fault == name
        trace = self.trace

        def checked(args, **kw):
            self.commands.append(list(args))
            if args[0] != 'systemctl':
                raise AssertionError('non-systemctl command: ' + args[0])
            act = args[1]
            if act in ('stop', 'start'):
                names = args[2:]
                trace.append(act + ':' + ','.join('web' if n == s['WEB'] else 'worker' for n in names))
                if act == 'start' and F('start_fail') and any(self.installed(n) for n in names):
                    raise s['GateFailure']('FIXTURE_START_FAIL')
                if act == 'start' and F('start_fail_always') and trace.count('start:web,worker') > 0 and \
                        any(t.startswith('start') for t in trace[:-1]):
                    raise s['GateFailure']('FIXTURE_START_FAIL')
                for n in names:
                    running[n] = act == 'start'
                if act == 'stop' and names == [s['WORKER']]:
                    if F('queue_after_worker_stop'):
                        queue['v'] = '1|0'
                    if F('tamper_after_stop'):
                        pass
                if act == 'start' and F('crash_after_start') and any(self.installed(n) for n in names):
                    self._crash = True
                return ''
            if act == 'daemon-reload':
                trace.append('reload')
                return ''
            assert act == 'show'
            u = args[2]
            if 'WorkingDirectory' in args:
                if F('wrong_wd') and self.installed(u):
                    return str(self.old)
                return str(self.new if self.installed(u) else self.old)
            if 'ExecStart' in args:
                role = 'web' if u == s['WEB'] else 'worker'
                py = str(self.new / '.venv/bin/python')
                return '{ path=%s ; argv[]=%s -I -B %s ; pid=1 ; }' % (py, py, self.dest / (role + '.py'))
            return 'ActiveState=%s\nMainPID=%s' % (('active', '9') if running[u] else ('inactive', '0'))

        def query(pg, q, **kw):
            self.sql.append(q)
            if q == 'SELECT current_database()':
                return 'other_db' if F('wrong_db') else s['DATABASE']
            if q == 'SHOW server_version':
                return '14.9'
            if 'regulatory_rule_manual_keys' in q:
                return '|'.join(['f'] + ['t'] * 8) if F('schema_missing') else '|'.join(['t'] * 9)
            if 'tgenabled' in q:
                return '1'
            if 'pg_index' in q:
                return '3'
            if q.startswith("SELECT to_regclass('"):
                return 't'
            if "status='queued'" in q:
                return queue['v']
            if 'FROM products' in q:
                return counts['v']
            raise AssertionError('unexpected SQL ' + q)

        pidn = {'n': 0}

        def unit(name, active=True):
            if active != running[name]:
                raise s['GateFailure']('FIXTURE_STATE')
            if not active:
                return 0
            if F('crash_after_start') and getattr(self, '_crash', False) and self.installed(name):
                pidn['n'] += 1
                if pidn['n'] > 2:
                    raise s['GateFailure']('WEB_ACTIVE_PID')
            exp = self.new if self.installed(name) else self.old
            if s['LIVE'] != exp:
                raise s['GateFailure']('FIXTURE_LIVE')
            return 11 if name == s['WEB'] else 12

        def git(*a, **k):
            self.commands.append(['git'] + list(a))
            if 'status' in a:
                return '?? .venv' if str(self.old) in a else ''
            return TARGET if str(self.new) in a else BASE

        def blob_run(args, **k):
            return types.SimpleNamespace(returncode=0, stdout=self.css_target)

        class Resp:
            def __init__(i, url):
                new = self.installed(s['WEB']) and running[s['WEB']]
                i.url = url
                i.status = 500 if (new and F('http500')) else 200
                if F('baseline_http500') and not new:
                    i.status = 500
                i.body = self.css_base if (new and F('old_asset')) else self.css_target
            def __enter__(i): return i
            def __exit__(i, *a): pass
            def read(i): return i.body

        def fp(planned_switch=False):
            if F('config_changed_after_stop') and not running[s['WEB']]:
                return ('changed', planned_switch)
            return ('same', planned_switch)

        def dsn(pid):
            if F('db_mismatch_baseline') and pid == 12:
                return b'postgresql://a:b@h/other'
            if F('db_mismatch_new') and self.installed(s['WEB']):
                return b'postgresql://a:b@h/other'
            return ('postgresql://u:%s@h/%s' % (SECRET, s['DATABASE'])).encode()

        n = {'snap': 0}

        def snapshot(pg):
            n['snap'] += 1
            return '10|20|30|2|6' if (F('counts_change') and n['snap'] > 2) else counts['v']

        clock = {'t': 0.0}
        s.update(checked=checked, query=query, unit=unit, as_deploy=git, snapshot=snapshot,
                 assert_worker_cgroup_empty=lambda: None, stray_worker_count=lambda: 0,
                 listening_ports=lambda pid: {5001}, env_dsn=dsn, environment_source_fingerprint=fp)
        orig_activate = s['activate_production_release']
        if F('partial_install'):
            real_open = os.open
            cnt = {'n': 0}

            def op(path, flags, *a):
                if str(path).endswith(DROPIN) and flags & os.O_CREAT:
                    cnt['n'] += 1
                    if cnt['n'] == 2:
                        raise OSError(SECRET)
                return real_open(path, flags, *a)
            patch_open = mock.patch.object(os, 'open', op)
        else:
            patch_open = contextlib.nullcontext()
        if F('tamper_then_fail'):
            def act(state):
                orig_activate(state)
                (self.systemd / (s['WEB'] + '.d') / DROPIN).write_text('[Service]\nsomeone edited\n')
                raise s['GateFailure']('FIXTURE_AFTER_INSTALL')
            s['activate_production_release'] = act
        if F('signal_during_start'):
            def chk(args, **kw):
                if args[:2] == ['systemctl', 'start'] and any(self.installed(x) for x in args[2:]):
                    s['interrupted'](signal.SIGTERM, None)
                return checked(args, **kw)
            s['checked'] = chk
        if F('secret_exception'):
            def snap2(pg):
                if self.installed(s['WEB']) and running[s['WEB']]:
                    raise ValueError(SECRET)
                return snapshot(pg)
            s['snapshot'] = snap2
        out = io.StringIO()
        code = None
        with mock.patch.object(os, 'geteuid', return_value=euid), \
                mock.patch.object(subprocess, 'run', blob_run), \
                mock.patch.object(s['time'], 'sleep', lambda x: clock.__setitem__('t', clock['t'] + x)), \
                mock.patch.object(s['time'], 'monotonic', lambda: clock['t']), \
                mock.patch.object(s['signal'], 'signal', lambda *a: None), \
                mock.patch('urllib.request.build_opener', return_value=types.SimpleNamespace(
                    open=lambda url, **k: Resp(url))), \
                patch_open, contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                exec(self.main, s)
            except SystemExit as e:
                code = e.code
        self.out = out.getvalue()
        self.assertNotIn(SECRET, self.out)
        self.assertEqual([c for c in self.commands if c[0] not in ('systemctl', 'git')], [])
        return code


class Q3Q4Q5(SwitchFlow):
    def old_still_running_untouched(self):
        self.assertTrue(all(self.running.values()))
        self.assertFalse(self.installed(self.s['WEB']) or self.installed(self.s['WORKER']))

    def rolled_back(self, gate):
        self.assertIn('gate=' + gate, self.out)
        self.assertIn('ROLLBACK DONE', self.out)
        self.assertNotIn('SWITCH PASS', self.out)
        self.old_still_running_untouched()
        self.assertEqual(self.s['LIVE'], self.old)
        for u in (self.s['WEB'], self.s['WORKER']):  # pre-existing drop-in never removed
            self.assertTrue((self.systemd / (u + '.d') / 'zzzzzzzzzzzzz-qto-09610a1.conf').exists())
        self.assertEqual(self.trace[-1], 'start:web,worker')

    # ---- pass path (Q3 order, Q4, no writes)
    def test_pass_order_and_read_only(self):
        self.assertIsNone(self.flow())
        self.assertIn('PRODUCTION CAS SWITCH PASS', self.out)
        self.assertEqual(self.trace, ['stop:worker', 'stop:web', 'reload', 'start:web,worker'])
        for q in self.sql:
            self.assertIsNone(re.search(r'\b(INSERT|UPDATE|DELETE|ALTER|CREATE|DROP|TRUNCATE)\b', q, re.I), q)
        self.assertTrue(self.installed(self.s['WEB']) and self.installed(self.s['WORKER']))
        self.assertEqual(self.s['LIVE'], self.new)

    def test_asset_check_discriminates_real_blobs(self):
        self.assertNotEqual(self.css_base, self.css_target)  # the check is meaningful for this release
        self.assertNotIn("'static/quote_to_order.js'", (OPS / 'switch_cas_release.py').read_text())

    # ---- Q3 negatives
    def test_not_root_stops_before_anything(self):
        self.assertEqual(self.flow(euid=1000), 1)
        self.assertIn('gate=ROOT_REQUIRED', self.out)
        self.assertEqual(self.commands, [])

    def test_queue_after_worker_stop_rolls_back(self):
        self.assertEqual(self.flow('queue_after_worker_stop'), 1)
        self.rolled_back('QUEUE_EMPTY_REGULATORY_IMPORT_JOBS')
        self.assertNotIn('stop:web', self.trace[:self.trace.index('stop:worker') + 1])

    def test_db_mismatch_before_stop_no_outage(self):
        self.assertEqual(self.flow('db_mismatch_baseline'), 1)
        self.assertIn('gate=LIVE_WEB_WORKER_DB_MATCH', self.out)
        self.assertEqual(self.trace, [])
        self.assertIn('production unchanged', self.out)

    def test_wrong_database_or_schema_before_stop(self):
        for f, g in (('wrong_db', 'CONNECTED_DB_IDENTITY'), ('schema_missing', 'SCHEMA_033_COMPLETE'),
                     ('baseline_http500', 'BASELINE_LOGIN_HTTP_200')):
            with self.subTest(f=f):
                self.assertEqual(self.flow(f), 1)
                self.assertIn('gate=' + g, self.out)
                self.assertEqual(self.trace, [])

    def test_staged_dropin_content_tampered(self):
        def m(t):
            (t.cp / (t.s['WORKER'] + '.d') / DROPIN).write_text('[Service]\nWorkingDirectory=/tmp\n')
        self.assertEqual(self.flow(mutate_state=m), 1)
        self.rolled_back('PRODUCTION_STAGED_DROPIN_CONTENT')

    def test_launcher_tampered_after_prepare_blocks_before_stop(self):
        def m(t):
            (t.dest / 'web.py').write_text('evil\n')
        self.assertEqual(self.flow(mutate_state=m), 1)
        self.assertIn('gate=PRODUCTION_LAUNCHER_HASH', self.out)
        self.assertEqual(self.trace, [])

    def test_checkpoint_for_other_release_rejected(self):
        def m(t):
            t.state['target_commit'] = BASE
            (t.cp / 'prepared.json').write_text(json.dumps(t.state))
        self.assertEqual(self.flow(mutate_state=m), 1)
        self.assertIn('gate=PRODUCTION_CHECKPOINT_MATCH', self.out)
        self.assertEqual(self.trace, [])

    def test_effective_workdir_wrong(self):
        self.assertEqual(self.flow('wrong_wd'), 1)
        self.rolled_back('PRODUCTION_NEW_WORKING_DIRECTORY')

    def test_config_source_changed_after_stop(self):
        self.assertEqual(self.flow('config_changed_after_stop'), 1)
        self.rolled_back('ENVIRONMENT_SOURCE_UNCHANGED')
        self.assertNotIn('reload', self.trace)

    # ---- Q4 negatives
    def test_old_asset_after_switch(self):
        self.assertEqual(self.flow('old_asset'), 1)
        self.rolled_back('NEW_UI_ASSET_HASH')

    def test_http_error_after_switch(self):
        self.assertEqual(self.flow('http500'), 1)
        self.rolled_back('NEW_LOGIN_HTTP_200')

    def test_process_dies_after_start(self):
        self.assertEqual(self.flow('crash_after_start'), 1)
        self.assertIn('ROLLBACK DONE', self.out)
        self.assertNotIn('SWITCH PASS', self.out)

    def test_counts_change(self):
        self.assertEqual(self.flow('counts_change'), 1)
        self.rolled_back('POST_START_BUSINESS_COUNTS')

    def test_db_mismatch_after_switch(self):
        self.assertEqual(self.flow('db_mismatch_new'), 1)
        self.rolled_back('NEW_WEB_WORKER_DB_MATCH')

    # ---- Q5
    def test_partial_install_removes_only_ours(self):
        self.assertEqual(self.flow('partial_install'), 1)
        self.assertIn('ROLLBACK DONE', self.out)
        self.old_still_running_untouched()
        self.assertEqual(self.trace.count('reload'), 1)

    def test_tampered_dropin_is_not_deleted_and_no_old_restart(self):
        self.assertEqual(self.flow('tamper_then_fail'), 1)
        self.assertIn('ROLLBACK_UNCONFIRMED gate=ROLLBACK_DROPIN_NOT_OURS', self.out)
        self.assertNotIn('ROLLBACK DONE', self.out)
        self.assertEqual((self.systemd / (self.s['WEB'] + '.d') / DROPIN).read_text(), '[Service]\nsomeone edited\n')
        self.assertEqual(self.trace.count('start:web,worker'), 0)  # no automatic retry/start
        self.assertEqual(json.loads(self.s['MILESTONE'].read_text())['phase'], 'rollback_unconfirmed')

    def test_signal_during_start_rolls_back(self):
        self.assertEqual(self.flow('signal_during_start'), 1)
        self.rolled_back('OPERATOR_SESSION_INTERRUPTED')

    def test_old_start_failure_reports_unconfirmed_and_does_not_retry(self):
        self.assertEqual(self.flow('start_fail'), 1)
        self.assertIn('FIXTURE_START_FAIL', self.out)
        self.assertEqual(self.trace.count('start:web,worker'), 2)  # new attempt + one rollback start only

    def test_no_database_restore_commands(self):
        self.flow('wrong_wd')
        self.assertTrue(all(c[0] in ('systemctl', 'git') for c in self.commands))

    # ---- Q6
    def test_secret_exception_during_post_check(self):
        self.assertEqual(self.flow('secret_exception'), 1)
        self.assertRegex(self.out, r'gate=UNEXPECTED_[A-Z_]+')
        self.assertIn('ROLLBACK DONE', self.out)


class EntrypointNegatives(unittest.TestCase):
    def test_launcher_gates(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t).resolve()
            s, _ = split_script('switch_cas_release.py')
            live = t / LIVE_NAME
            (live / '.venv').mkdir(parents=True)
            (live / '.venv/bin').mkdir()
            (live / '.venv/bin/python').write_bytes(b'x')
            good = Path(str(live) + '-launchers-rme')
            good.mkdir()
            (good / 'web.py').write_text('x')
            (good / 'worker.py').write_text('x')
            elsewhere = t / 'other'
            elsewhere.mkdir()
            (elsewhere / 'web.py').write_text('x')
            s.update(LIVE=live)
            py = str(live / '.venv/bin/python')
            enc = lambda toks: [x.encode() for x in toks] + [b'']
            ex = lambda p, l, extra='': '{ path=%s ; argv[]=%s -I -B %s%s ; }' % (p, p, l, extra)
            self.assertEqual(s['verify_entrypoint'](s['WEB'], ex(py, good / 'web.py'),
                                                    enc([py, '-I', '-B', str(good / 'web.py')])), good / 'web.py')
            for label, start, cmd, gate in (
                    ('launcher in foreign dir', ex(py, elsewhere / 'web.py'), enc([py, '-I', '-B', str(elsewhere / 'web.py')]), 'PRODUCTION_LAUNCHER_PATH'),
                    ('extra argv', ex(py, good / 'web.py', ' -c evil'), enc([py]), 'PRODUCTION_LAUNCHER_PYTHON_ARGS'),
                    ('foreign python', ex('/usr/bin/python3', good / 'web.py'), enc([py]), 'PRODUCTION_LAUNCHER_PYTHON_ARGS')):
                with self.subTest(label), self.assertRaises(s['GateFailure']) as cm:
                    s['verify_entrypoint'](s['WEB'], start, cmd)
                self.assertEqual(str(cm.exception), gate)
            with self.assertRaises(s['GateFailure']) as cm:  # worker running something else
                s['verify_entrypoint'](s['WORKER'], ex(py, good / 'worker.py'), enc([py, '-c', 'pass']))
            self.assertIn(str(cm.exception), ('PRODUCTION_LAUNCHER_PATH', 'PRODUCTION_LAUNCHER_CMDLINE'))


class EnvFingerprint(unittest.TestCase):
    def test_changes_are_detected_and_env_file_not_read(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            s, _ = split_script('switch_cas_release.py')
            env, frag = t / 'env', t / 'frag.service'
            env.write_text('SECRET=' + SECRET)
            frag.write_text('[Service]')
            sysd = t / 'sysd'
            d = {}
            for u in (s['WEB'], s['WORKER']):
                (sysd / (u + '.d')).mkdir(parents=True)
                (sysd / (u + '.d') / 'a.conf').write_text('a')
            s['SYSTEMD_ROOT'] = sysd
            state = {'environment': 'A=1'}

            def checked(args, **k):
                u = args[2]
                return '\n'.join([
                    'ExecStart={ path=/x ; argv[]=/x -I -B /y ; pid=%d ; }' % os.getpid(),
                    'Environment=' + state['environment'],
                    'EnvironmentFiles=%s (ignore_errors=no)' % env,
                    'FragmentPath=' + str(frag),
                    'DropInPaths=' + str(sysd / (u + '.d') / 'a.conf')])
            s['checked'] = checked
            real_read = Path.read_text
            reads = []
            with mock.patch.object(Path, 'read_text', lambda self, *a, **k: (reads.append(self), real_read(self))[1]), \
                    mock.patch.object(Path, 'read_bytes', lambda self, *a, **k: reads.append(self) or b''):
                base = s['environment_source_fingerprint']()
                self.assertEqual(s['environment_source_fingerprint'](), base)
                self.assertNotIn(env, reads)
                env.write_text('SECRET=changed-and-longer')
                self.assertNotEqual(s['environment_source_fingerprint'](), base)
                env.write_text('SECRET=' + SECRET)
                base2 = s['environment_source_fingerprint']()
                state['environment'] = 'A=2'
                self.assertNotEqual(s['environment_source_fingerprint'](), base2)
            state['environment'] = 'A=1'
            # a foreign new drop-in is detected even in planned mode; the staged one is ignored
            planned = s['environment_source_fingerprint'](planned_switch=True)
            staged = sysd / (s['WEB'] + '.d') / DROPIN
            staged.write_text('s')
            orig = checked

            def with_staged(args, **k):
                out = orig(args, **k)
                if args[2] == s['WEB']:
                    out = out.replace('a.conf', 'a.conf %s' % staged)
                return out
            s['checked'] = with_staged
            self.assertEqual(s['environment_source_fingerprint'](planned_switch=True), planned)
            foreign = sysd / (s['WEB'] + '.d') / 'b.conf'
            foreign.write_text('b')
            s['checked'] = lambda a, **k: with_staged(a, **k).replace('a.conf %s' % staged, 'a.conf %s %s' % (staged, foreign)) \
                if a[2] == s['WEB'] else with_staged(a, **k)
            self.assertNotEqual(s['environment_source_fingerprint'](planned_switch=True), planned)


if __name__ == '__main__':
    unittest.main()
