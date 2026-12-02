"""LOCAL ONLY. Adapted regression tests for the CAS release scripts (prepare_cas_release.py, switch_cas_release.py).

AST isolation, temporary files/local Git, mocked systemd/PG/HTTP. No external command runs
except local `git` on temporary fixtures. Shapes follow production as observed 2026-10-02.
"""
import ast
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
OPS = Path(os.environ.get('CAS_RELEASE_ARTIFACTS', '/private/tmp/search-tools-cas-production-168ae95'))
REPO = Path(os.environ.get('CAS_RELEASE_REPO', str(HERE.parents[1])))
BUNDLE = OPS / 'search-tools-cas-09610a1-to-168ae95.bundle'
SECRET = 'FICTIONAL_CREDENTIAL_MUST_NOT_PRINT'
REAL_LIVE = '/opt/search-tools-pg-release-20261005T101557Z-09610a1-clean'
REAL_RME_DROPIN = 'zzzzzzzzzz-rme-2ec9b6c.conf'
REAL_UI_DROPIN = 'zzzzzzzzzzz-ui-1d47a17.conf'
REAL_QTO_DROPIN = 'zzzzzzzzzzzzz-qto-09610a1.conf'


def load(filename, args=('--production',)):
    path = HERE / filename
    tree = ast.parse(path.read_text(), filename=str(path))
    main = next(n for n in tree.body if isinstance(n, ast.Try))
    prefix = tree.body[:tree.body.index(main)]
    prefix = [n for n in prefix if not isinstance(n, ast.Expr)]  # no signal registration
    ns = {}
    with mock.patch.object(sys, 'argv', [str(path), *args]):
        exec(compile(ast.Module(body=prefix, type_ignores=[]), str(path), 'exec'), ns)
    return ns, compile(ast.Module(body=[main], type_ignores=[]), str(path), 'exec')


def execstart(python, launcher):
    return '{ path=%s ; argv[]=%s -I -B %s ; pid=123 ; status=0/0 ; }' % (python, python, launcher)


class QtoReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='qto-release-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.old = self.root / 'search-tools-pg-release-20261005T101557Z-09610a1-clean'
        self.new = self.root / 'search-tools-pg-release-20261003T010000Z-168ae95-clean'
        self.old.mkdir(); self.new.mkdir()
        self.shared = self.root / 'shared-venv'
        (self.shared / 'bin').mkdir(parents=True)
        (self.shared / 'bin/python').write_bytes(b'fixture-not-an-executable')
        (self.old / '.venv').symlink_to(self.shared, target_is_directory=True)
        # Current production launchers live next to the 09610a1 release.
        self.src = Path(str(self.old) + '-launchers-rme')
        self.src.mkdir()
        for role in ('web', 'worker'):
            (self.src / (role + '.py')).write_text("root='%s'; marker='%s'\n" % (self.old, SECRET))
            (self.src / (role + '.py')).chmod(0o640)
        self.checkpoint = self.root / 'cas-release-168ae95'
        self.systemd = self.root / 'mock-systemd'
        self.p, self.pmain = load('prepare_cas_release.py')
        self.s, self.smain = load('switch_cas_release.py')
        for ns in (self.p, self.s):
            ns.update(LIVE=self.old, OLD_LIVE=self.old, CANDIDATE=self.new,
                      CHECKPOINT_DIR=self.checkpoint, SYSTEMD_ROOT=self.systemd,
                      BACKUP_ROOT=self.root, STATE=self.checkpoint / 'prepared.json',
                      MILESTONE=self.checkpoint / 'switch-state.json')
        self.dest = Path(str(self.new) + '-launchers-rme')
        self.saved_umask = os.umask(0o022)
        self.addCleanup(os.umask, self.saved_umask)

    def capture(self, action):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            result = action()
        self.assertNotIn(SECRET, output.getvalue())
        return result, output.getvalue()

    # ---- constants -------------------------------------------------------------
    def test_production_only_and_constants(self):
        for script in ('prepare_cas_release.py', 'switch_cas_release.py'):
            for bad in ((), ('--typo',), ('--production', '--extra')):
                with self.subTest(script=script, args=bad), self.assertRaisesRegex(SystemExit, 'PRODUCTION_ONLY'):
                    load(script, bad)
            ns, _ = load(script)
            self.assertEqual(ns['WEB'], 'search-tools-pg.service')
            self.assertEqual(ns['WORKER'], 'search-tools-import-worker.service')
            self.assertEqual(ns['OWNER'], 'searchtools-pg')
            self.assertEqual(ns['DATABASE'], 'searchtools_pg_r1_rollback_20260906_153842')
            self.assertEqual(ns['BASE'], '09610a19931a1b862dd4f8b7020c170efbab65f5')
            self.assertEqual(ns['TARGET'], '168ae957b3ad08fb18692018e7e0235a96281723')
            self.assertEqual(ns['LIVE'], Path(REAL_LIVE))
            self.assertEqual(ns['CHECKPOINT_DIR'], Path('/var/backups/search-tools-production/cas-release-168ae95'))
            self.assertEqual(ns['STATE'], ns['CHECKPOINT_DIR'] / 'prepared.json')
            self.assertEqual(ns['DROPIN_NAME'], 'zzzzzzzzzzzzzz-cas-168ae95.conf')
            self.assertEqual(ns.get('PG_MAJOR', '14'), '14')
        p, _ = load('prepare_cas_release.py')
        self.assertEqual(p['BUNDLE'], Path('/tmp/search-tools-cas-09610a1-to-168ae95.bundle'))
        s, _ = load('switch_cas_release.py')
        self.assertEqual(s['MILESTONE'], s['CHECKPOINT_DIR'] / 'switch-state.json')

    def test_new_dropin_sorts_after_every_existing_production_dropin(self):
        name = self.s['DROPIN_NAME']
        for existing in (REAL_RME_DROPIN, REAL_UI_DROPIN, REAL_QTO_DROPIN, 'zzzzzzzzz-phase6d9-fixture.conf', 'override.conf'):
            self.assertGreater(name, existing)

    def test_bundle_matches_main_and_baseline(self):
        heads = subprocess.run(['git', '-C', str(REPO), 'bundle', 'list-heads', str(BUNDLE)],
                               stdout=subprocess.PIPE, check=True, text=True).stdout.strip()
        self.assertEqual(heads, self.p['TARGET'] + ' refs/remotes/origin/main')
        self.assertEqual(Path(self.p['BUNDLE']).name, BUNDLE.name)

    # ---- entrypoints (real production shapes) ----------------------------------
    def test_real_production_cmdlines_old_and_new_release(self):
        enc = lambda tokens: [t.encode() for t in tokens] + [b'']
        (self.new / '.venv').symlink_to(self.shared, target_is_directory=True)
        self.dest.mkdir()
        for role in ('web', 'worker'):
            (self.dest / (role + '.py')).write_text('fixture\n')
        for label, ns in (('prepare', self.p), ('switch', self.s)):
            for live, launchers in ((self.old, self.src), (self.new, self.dest)):
                if label == 'prepare' and live == self.new:
                    continue
                ns['LIVE'] = live
                python = live / '.venv/bin/python'
                web_real = [str(python), '-m', 'gunicorn', '--workers', '2', '--bind', '127.0.0.1:5001', 'search:app']
                worker_real = [str(python), str(live / 'scripts/import_worker.py')]
                with self.subTest(script=label, live=live.name):
                    self.assertEqual(ns['verify_entrypoint'](ns['WEB'], execstart(python, launchers / 'web.py'),
                                                             enc(web_real)), launchers / 'web.py')
                    self.assertEqual(ns['verify_entrypoint'](ns['WORKER'], execstart(python, launchers / 'worker.py'),
                                                             enc(worker_real)), launchers / 'worker.py')
                other = self.new if live == self.old else self.old
                for case, tokens in (('other release worker', [str(python), str(other / 'scripts/import_worker.py')]),
                                     ('relative worker', [str(python), 'scripts/import_worker.py']),
                                     ('python -c', [str(python), '-c', 'x']), ('empty', [])):
                    with self.subTest(script=label, live=live.name, case=case), self.assertRaises(ns['GateFailure']):
                        ns['verify_entrypoint'](ns['WORKER'], execstart(python, launchers / 'worker.py'), enc(tokens))
            ns['LIVE'] = self.old

    def test_live_status_tolerates_only_shared_venv_symlink(self):
        for label, ns in (('prepare', self.p), ('switch', self.s)):
            clean = ns['live_checkout_status_clean']
            self.assertTrue(clean(''))
            self.assertTrue(clean('?? .venv'))
            for status in ('?? .venv\n?? x.py', ' M search.py', '?? .env', '?? .venv/'):
                with self.subTest(script=label, status=status):
                    self.assertFalse(clean(status))

    # ---- prepare -----------------------------------------------------------------
    def prepare_artifacts(self):
        (self.new / '.git/info').mkdir(parents=True)
        (self.new / '.git/info/exclude').write_text('')
        self.p['as_deploy'] = lambda *args, **kw: self.p['BASE'] if 'rev-parse' in args else ''
        launchers = {self.p['WEB']: self.src / 'web.py', self.p['WORKER']: self.src / 'worker.py'}
        extra, _ = self.capture(lambda: self.p['finish_production_prepare'](launchers, self.old.stat()))
        state = dict(extra, profile='production', web=self.s['WEB'], worker=self.s['WORKER'],
                     owner=self.s['OWNER'], live=str(self.old), candidate=str(self.new),
                     baseline_commit=self.s['BASE'], target_commit=self.s['TARGET'],
                     database_name=self.s['DATABASE'])
        self.s['STATE'].write_text(json.dumps(state))
        for unit in (self.s['WEB'], self.s['WORKER']):
            directory = self.systemd / (unit + '.d')
            directory.mkdir(parents=True)
            (directory / REAL_RME_DROPIN).write_text('[Service]\n# existing rme fixture\n')
            (directory / REAL_UI_DROPIN).write_text('[Service]\n# existing ui fixture\n')
            (directory / REAL_QTO_DROPIN).write_text('[Service]\n# existing qto fixture\n')
        return state

    def test_prepare_stages_dropins_and_checkpoint_accepts_only_168ae95_release(self):
        state = self.prepare_artifacts()
        self.assertEqual(self.s['production_checkpoint'](state), self.new)
        for unit, role in ((self.s['WEB'], 'web'), (self.s['WORKER'], 'worker')):
            staged = self.checkpoint / (unit + '.d') / self.s['DROPIN_NAME']
            self.assertEqual(staged.read_bytes(), self.s['dropin_content'](self.new, self.dest / (role + '.py')))
            self.assertFalse((self.systemd / (unit + '.d') / self.s['DROPIN_NAME']).exists())
            self.assertIn(str(self.new), (self.dest / (role + '.py')).read_text())
            self.assertNotIn(str(self.old) + "'", (self.dest / (role + '.py')).read_text())
        wrong = self.root / 'search-tools-pg-release-20261003T010000Z-09610a1-clean'
        wrong.mkdir()
        for key, value in (('profile', 'staging'), ('candidate', str(self.old)), ('candidate', str(wrong)),
                           ('target_commit', self.s['BASE']), ('venv_target', '/different')):
            with self.subTest(key=key, value=value), self.assertRaises(self.s['GateFailure']):
                self.s['production_checkpoint'](dict(state, **{key: value}))
        (self.dest / 'worker.py').write_text('tamper')
        with self.assertRaisesRegex(self.s['GateFailure'], 'PRODUCTION_LAUNCHER_HASH'):
            self.s['production_checkpoint'](state)

    def test_real_git_prepare_from_09610a1_with_real_bundle(self):
        ns = self.p
        def git(*args, **kw):
            self.assertEqual(args[0], 'git')
            run = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
            if run.returncode:
                raise AssertionError('local Git fixture failed: ' + run.stderr.decode())
            return run.stdout.decode().strip()
        git('git', 'init', '--quiet', str(self.old))
        git('git', '-C', str(self.old), 'fetch', '--quiet', str(REPO), ns['BASE'])
        git('git', '-C', str(self.old), 'checkout', '--quiet', '--detach', ns['BASE'])
        # Production shape: the shared venv symlink shows as `?? .venv` in the old release.
        self.assertEqual(git('git', '-C', str(self.old), 'status', '--porcelain', '--untracked-files=all'), '?? .venv')
        self.new.rmdir()
        bundle = self.root / 'production.bundle'
        shutil.copyfile(BUNDLE, bundle)
        ns.update(BUNDLE=bundle, as_deploy=git,
                  service_info=lambda name: self.src / ('web.py' if name == ns['WEB'] else 'worker.py'))
        owner = types.SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid())
        with mock.patch('pwd.getpwnam', return_value=owner), \
             mock.patch.object(shutil, 'disk_usage', return_value=types.SimpleNamespace(free=10 * 1024**3)):
            _, output = self.capture(lambda: exec(self.pmain, ns))
        self.assertIn('PREPARE complete', output)
        self.assertEqual(git('git', '-C', str(self.old), 'rev-parse', 'HEAD'), ns['BASE'])
        self.assertEqual(git('git', '-C', str(self.new), 'rev-parse', 'HEAD'), ns['TARGET'])
        self.assertEqual(git('git', '-C', str(self.new), 'status', '--porcelain', '--untracked-files=all'), '')
        self.assertEqual((self.new / '.venv').resolve(), self.shared)
        self.assertFalse(self.systemd.exists())
        state = json.loads(ns['STATE'].read_text())
        self.s.update(as_deploy=git)
        self.assertEqual(self.s['production_checkpoint'](state), self.new)
        with mock.patch.object(subprocess, 'run', side_effect=AssertionError('no command allowed')):
            ns['as_deploy'] = lambda *a, **kw: ns['BASE'] if 'rev-parse' in a else ''
            with self.assertRaises(SystemExit):
                self.capture(lambda: exec(self.pmain, ns))

    # ---- switch flow -------------------------------------------------------------
    def flow(self, fault=None, stop_fails_in_rollback=False):
        self.prepare_artifacts()
        ns = self.s
        trace = []
        running = {ns['WEB']: True, ns['WORKER']: True}
        css = b'/* quote to order fixture */'
        (self.new / 'static').mkdir()
        (self.new / 'static/regulatory_manual.js').write_bytes(css)
        if fault in ('existing_dropin', 'not_last'):
            path = self.systemd / (ns['WORKER'] + '.d')
            path /= 'zzzzzzzzzzzzzz-later.conf' if fault == 'not_last' else ns['DROPIN_NAME']
            path.write_text('unexpected fixture')
        if fault == 'rerun':
            ns['MILESTONE'].write_text('{}')

        def installed(unit):
            path = self.systemd / (unit + '.d') / ns['DROPIN_NAME']
            return path.exists() and path.read_text().startswith('[Service]\nWorkingDirectory=')

        def checked(args, **kw):
            if args[0] != 'systemctl':
                raise AssertionError('External command not allowed')
            action = args[1]
            if action in ('start', 'stop'):
                self.assertTrue(set(args[2:]) <= set(running))
                trace.append(action + ':' + ','.join(args[2:]))
                for name in args[2:]:
                    running[name] = action == 'start'
                new = any(installed(name) for name in args[2:])
                if action == 'start' and new and fault == 'start':
                    running[ns['WORKER']] = False
                    raise ns['GateFailure']('FIXTURE_START_ERROR')
                if action == 'stop' and fault == 'stop' and [t for t in trace if t.startswith('stop:')] == ['stop:' + ns['WORKER']]:
                    raise ns['GateFailure']('FIXTURE_STOP_ERROR')
                if action == 'stop' and stop_fails_in_rollback and trace.count('stop:' + ns['WEB']) > 1:
                    running[ns['WEB']] = True  # the unit refused to stop and keeps the new code
                    raise ns['GateFailure']('FIXTURE_ROLLBACK_STOP_ERROR')
                return ''
            if action == 'daemon-reload':
                trace.append('reload')
                if fault == 'reload' and installed(ns['WEB']):
                    raise ns['GateFailure']('FIXTURE_RELOAD_ERROR')
                return ''
            self.assertEqual(action, 'show')
            unit = args[2]
            if 'ActiveState' in args:
                return 'ActiveState=%s\nMainPID=%s' % (('active', '123') if running[unit] else ('inactive', '0'))
            if 'WorkingDirectory' in args:
                trace.append('wd:' + unit)
                if fault == 'wd' and unit == ns['WORKER'] and installed(unit):
                    return str(self.old)
                return str(self.new if installed(unit) else self.old)
            if 'ExecStart' in args:
                role = 'web' if unit == ns['WEB'] else 'worker'
                return execstart(self.new / '.venv/bin/python', self.dest / (role + '.py'))
            raise AssertionError('unmocked property')

        def blob(args, **kw):
            self.assertEqual(args[:3], ['sudo', '-n', '-u'])
            self.assertIn('show', args)
            self.assertEqual(args[-1], ns['TARGET'] + ':static/regulatory_manual.js')
            return types.SimpleNamespace(returncode=0, stdout=css)

        def query(pg, sql, **kw):
            if sql == 'SELECT current_database()':
                return ns['DATABASE']
            if sql == 'SHOW server_version':
                return '14.24'
            raise AssertionError('Unexpected SQL')

        def pending(pg):
            if fault == 'queue':
                raise ns['GateFailure']('QUEUE_EMPTY_PRODUCT_IMPORT_JOBS')

        counts = {'n': 0}
        def snapshot(pg):
            counts['n'] += 1
            return '1|2|3|4|5' if not (fault == 'counts' and counts['n'] > 2) else '1|2|3|4|6'

        unit_calls = {'n': 0}
        def unit(name, active=True):
            if active and installed(name):
                unit_calls['n'] += 1
                if fault == 'slow_start' and unit_calls['n'] <= 3:
                    raise ns['GateFailure']('WEB_CWD_MATCH')  # forked child not yet chdir'd
                if fault == 'never_ready':
                    raise ns['GateFailure']('WEB_CWD_MATCH')
                if fault == 'crash_after_start' and unit_calls['n'] > 2:
                    return 999
                if fault == 'interrupt_while_settling':
                    raise ns['GateFailure']('OPERATOR_SESSION_INTERRUPTED')
            if active != running[name]:
                raise ns['GateFailure']('FIXTURE_SERVICE_STATE')
            if active:
                expected = self.new if installed(name) else self.old
                if ns['LIVE'] != expected:
                    raise ns['GateFailure']('FIXTURE_LIVE_MISMATCH')
            return 123 if name == ns['WEB'] else 124

        def git(*args, **kw):
            self.assertEqual(args[0], 'git')
            for word in ('checkout', 'fetch', 'reset', 'clean'):
                self.assertNotIn(word, args)
            if 'status' in args:
                if str(self.old) in args:
                    return '?? .venv\n?? stray.py' if fault == 'dirty_status' else '?? .venv'
                return ''
            self.assertIn('rev-parse', args)
            if fault == 'sha' and running[ns['WEB']] is False and str(self.new) in args and installed(ns['WEB']):
                return 'wrong'
            return ns['TARGET'] if str(self.new) in args else ns['BASE']

        dsn = ('postgresql://fixture:' + SECRET + '@localhost/' + ns['DATABASE']).encode()
        def process_dsn(pid):
            return b'wrong' if fault == 'dsn' and installed(ns['WEB']) else dsn

        class Response:
            def __init__(inner, url):
                new = installed(ns['WEB']) and running[ns['WEB']]
                inner.status = 500 if (fault == 'baseline_http' and not new) or (fault == 'http' and new) else 200
                inner.body = b'wrong' if fault == 'css' and new else css
                self.assertTrue(url.startswith('http://127.0.0.1:5001/'))
                trace.append('http:' + url.rsplit('/', 1)[1])
            def __enter__(inner): return inner
            def __exit__(inner, *exc): pass
            def read(inner): return inner.body
        def httpopen(url, **kw):
            if fault == 'exception_secret' and installed(ns['WEB']):
                raise ValueError(SECRET)
            return Response(url)

        bind_calls = {'n': 0}
        def listening(pid):
            if installed(ns['WEB']):
                bind_calls['n'] += 1
                if fault == 'slow_bind' and bind_calls['n'] <= 4:
                    raise ns['GateFailure']('WEB_IPV4_LISTENER_OWNERSHIP')  # not bound yet
            return {5001}

        clock = {'t': 1000.0}
        def sleep(seconds):
            clock['t'] += seconds
        self.clock = clock

        ns.update(checked=checked, query=query, assert_schema=lambda pg, migrated: self.assertTrue(migrated),
                  unit=unit, as_deploy=git, snapshot=snapshot, pending=pending,
                  assert_worker_cgroup_empty=lambda: None, stray_worker_count=lambda: 0,
                  listening_ports=listening, env_dsn=process_dsn,
                  environment_source_fingerprint=lambda planned_switch=False: ('fixture', planned_switch))
        output = io.StringIO()
        with mock.patch.object(os, 'geteuid', return_value=0), \
             mock.patch.object(subprocess, 'run', side_effect=blob), \
             mock.patch.object(ns['time'], 'sleep', sleep), \
             mock.patch.object(ns['time'], 'monotonic', lambda: clock['t']), \
             mock.patch.object(ns['signal'], 'signal', lambda *a: None), \
             mock.patch('urllib.request.build_opener', return_value=types.SimpleNamespace(open=httpopen)), \
             contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            try:
                exec(self.smain, ns)
            except SystemExit as error:
                self.assertEqual(error.code, 1)
        self.assertNotIn(SECRET, output.getvalue())
        return trace, running, output.getvalue(), installed

    def test_full_switch_pass(self):
        trace, running, output, installed = self.flow()
        web, worker = self.s['WEB'], self.s['WORKER']
        self.assertEqual([t for t in trace if not t.startswith('http:')],
                         ['stop:' + worker, 'stop:' + web, 'reload', 'wd:' + web, 'wd:' + worker,
                          'start:' + web + ',' + worker])
        self.assertEqual([t for t in trace if t.startswith('http:')], ['http:login', 'http:login', 'http:regulatory_manual.js'])
        self.assertTrue(all(running.values()))
        self.assertTrue(installed(web) and installed(worker))
        self.assertEqual(self.s['LIVE'], self.new)
        self.assertIn('PRODUCTION CAS SWITCH PASS', output)
        self.assertEqual(json.loads(self.s['MILESTONE'].read_text())['phase'], 'technical_smoke_passed_uat_pending')
        # The pre-existing rme drop-in is untouched.
        self.assertEqual((self.systemd / (web + '.d') / REAL_RME_DROPIN).read_text(), '[Service]\n# existing rme fixture\n')
        self.assertEqual((self.systemd / (web + '.d') / REAL_UI_DROPIN).read_text(), '[Service]\n# existing ui fixture\n')
        self.assertEqual((self.systemd / (web + '.d') / REAL_QTO_DROPIN).read_text(), '[Service]\n# existing qto fixture\n')

    def assert_untouched(self, fault, gate):
        trace, running, output, installed = self.flow(fault)
        self.assertEqual([t for t in trace if not t.startswith('http:')], [])
        self.assertTrue(all(running.values()))
        self.assertFalse(installed(self.s['WEB']) or installed(self.s['WORKER']))
        self.assertIn(gate, output)
        self.assertIn('production unchanged', output)
        self.assertNotIn('PASS:', output.replace('read-only gate PASS', ''))

    def test_dirty_live_stops_before_any_change(self): self.assert_untouched('dirty_status', 'LIVE_CHECKOUT_CLEAN')
    def test_pending_import_stops_before_any_change(self): self.assert_untouched('queue', 'QUEUE_EMPTY')
    def test_baseline_login_failure_stops_before_any_change(self): self.assert_untouched('baseline_http', 'BASELINE_LOGIN_HTTP_200')
    def test_rerun_refused(self): self.assert_untouched('rerun', 'SWITCH_NOT_PREVIOUSLY_STARTED')

    def assert_rolled_back(self, fault, gate):
        trace, running, output, installed = self.flow(fault)
        self.assertIn(gate, output)
        self.assertNotIn('PRODUCTION CAS SWITCH PASS', output)
        self.assertIn('ROLLBACK DONE', output)
        self.assertTrue(all(running.values()))
        self.assertFalse(installed(self.s['WEB']) or installed(self.s['WORKER']))
        self.assertEqual(self.s['LIVE'], self.old)
        self.assertEqual(trace[-1], 'start:' + self.s['WEB'] + ',' + self.s['WORKER'])
        self.assertTrue((self.systemd / (self.s['WEB'] + '.d') / REAL_RME_DROPIN).exists())
        return trace

    def test_stop_failure_restarts_old(self):
        trace = self.assert_rolled_back('stop', 'FIXTURE_STOP_ERROR')
        self.assertNotIn('reload', trace)
    def test_not_last_dropin_restarts_old(self):
        trace = self.assert_rolled_back('not_last', 'PRODUCTION_DROPIN_LAST_UNUSED')
        self.assertTrue((self.systemd / (self.s['WORKER'] + '.d') / 'zzzzzzzzzzzzzz-later.conf').exists())
    def test_reload_failure_rolls_back(self): self.assert_rolled_back('reload', 'FIXTURE_RELOAD_ERROR')
    def test_wrong_working_directory_rolls_back(self): self.assert_rolled_back('wd', 'PRODUCTION_NEW_WORKING_DIRECTORY')
    def test_start_failure_rolls_back(self): self.assert_rolled_back('start', 'FIXTURE_START_ERROR')
    def test_new_commit_mismatch_rolls_back(self): self.assert_rolled_back('sha', 'LIVE_TARGET_COMMIT')
    def test_new_dsn_mismatch_rolls_back(self): self.assert_rolled_back('dsn', 'NEW_WEB_WORKER_DB_MATCH')
    def test_new_login_failure_rolls_back(self): self.assert_rolled_back('http', 'NEW_LOGIN_HTTP_200')
    def test_new_css_mismatch_rolls_back(self): self.assert_rolled_back('css', 'NEW_UI_ASSET_HASH')
    def test_counts_change_rolls_back(self): self.assert_rolled_back('counts', 'POST_START_BUSINESS_COUNTS')
    def test_secret_exception_redacted_and_rolled_back(self):
        self.assert_rolled_back('exception_secret', 'UNEXPECTED_READ_ONLY_LOCAL_HTTP_SMOKE')

    def test_slow_start_and_slow_bind_wait_instead_of_rolling_back(self):
        for fault in ('slow_start', 'slow_bind'):
            with self.subTest(fault=fault):
                self.tearDown_flow()
                trace, running, output, installed = self.flow(fault)
                self.assertIn('PRODUCTION CAS SWITCH PASS', output)
                self.assertNotIn('ROLLBACK', output)
                self.assertTrue(all(running.values()))

    def tearDown_flow(self):
        # flow() builds fresh fixtures; reset the parts a previous subTest created.
        for path in (self.checkpoint, self.systemd, self.dest, self.new / 'static', self.new / '.venv', self.new / '.git'):
            if path.is_symlink():
                path.unlink()
            elif path.exists():
                shutil.rmtree(path)
        for ns in (self.p, self.s):
            ns.update(LIVE=self.old, CANDIDATE=self.new)

    def test_never_ready_rolls_back_after_deadline(self):
        self.assert_rolled_back('never_ready', 'WEB_CWD_MATCH')
        self.assertGreaterEqual(self.clock['t'] - 1000.0, 45)

    def test_crash_after_start_rolls_back(self): self.assert_rolled_back('crash_after_start', 'NEW_SERVICES_STABLE')

    def test_interrupt_is_not_swallowed_by_waiting(self):
        trace, running, output, installed = self.flow('interrupt_while_settling')
        self.assertIn('OPERATOR_SESSION_INTERRUPTED', output)
        self.assertLess(self.clock['t'] - 1000.0, 10)
        self.assertIn('ROLLBACK DONE', output)

    def test_rollback_never_changes_config_under_a_running_unit(self):
        trace, running, output, installed = self.flow('http', stop_fails_in_rollback=True)
        self.assertIn('ROLLBACK_UNCONFIRMED gate=ROLLBACK_SERVICES_NOT_STOPPED', output)
        self.assertTrue(installed(self.s['WEB']) and installed(self.s['WORKER']))
        self.assertEqual(trace.count('reload'), 1)
        self.assertEqual(json.loads(self.s['MILESTONE'].read_text())['phase'], 'rollback_unconfirmed')

    def test_rollback_records_its_outcome(self):
        self.flow('css')
        self.assertEqual(json.loads(self.s['MILESTONE'].read_text())['phase'], 'rolled_back_to_previous_release')

    def test_foreign_dropin_with_our_name_is_never_deleted(self):
        trace, running, output, installed = self.flow('existing_dropin')
        path = self.systemd / (self.s['WORKER'] + '.d') / self.s['DROPIN_NAME']
        self.assertEqual(path.read_text(), 'unexpected fixture')
        self.assertIn('PRODUCTION_DROPIN_LAST_UNUSED', output)
        self.assertIn('ROLLBACK_UNCONFIRMED gate=ROLLBACK_DROPIN_NOT_OURS', output)
        self.assertNotIn('ROLLBACK DONE', output)
        self.assertFalse(any(running.values()))


if __name__ == '__main__':
    unittest.main(verbosity=2)
