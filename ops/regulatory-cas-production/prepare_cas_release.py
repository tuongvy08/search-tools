"""Prepare immutable CAS-only release.
Derived from the last successful code-only release scripts. No migration, DB write, cleanup or backup.
PRODUCTION MUTATION: run only after PO approval; --production is required.
"""
import json
import hashlib
from datetime import datetime, timezone
import os
import pathlib
import pwd
import re
import shlex
import shutil
import stat
import subprocess
import sys

WEB = 'search-tools-staging.service'
WORKER = 'search-tools-import-worker.service'
LIVE = pathlib.Path('/srv/search-tools')
BACKUP_ROOT = pathlib.Path('/srv/backups/search-tools')
CANDIDATE = pathlib.Path('/srv/search-tools-regulatory-2ec9b6c-candidate')
STATE = BACKUP_ROOT / 'regulatory-manual-edit-2ec9b6c-prepared.json'
BUNDLE = pathlib.Path('/tmp/search-tools-regulatory-a8b4cf4-to-2ec9b6c.bundle')
BASE = 'a8b4cf406b5275adf154791d4019427ed6318547'
TARGET = '168ae957b3ad08fb18692018e7e0235a96281723'
OWNER = 'deploy'
PRODUCTION = sys.argv[1:] == ['--production']
if sys.argv[1:] != ['--production']:
    raise SystemExit('PRODUCTION_ONLY')
DROPIN_NAME = 'zzzzzzzzzzzzzz-cas-168ae95.conf'
SYSTEMD_ROOT = pathlib.Path('/etc/systemd/system')
CHECKPOINT_DIR = None
if PRODUCTION:
    WEB = 'search-tools-pg.service'
    OWNER = 'searchtools-pg'
    LIVE = pathlib.Path('/opt/search-tools-pg-release-20261005T101557Z-09610a1-clean')
    BASE = '09610a19931a1b862dd4f8b7020c170efbab65f5'
    BUNDLE = pathlib.Path('/tmp/search-tools-cas-09610a1-to-168ae95.bundle')
    BACKUP_ROOT = pathlib.Path('/var/backups/search-tools-production')
    CHECKPOINT_DIR = BACKUP_ROOT / 'cas-release-168ae95'
    STATE = CHECKPOINT_DIR / 'prepared.json'
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    CANDIDATE = pathlib.Path('/opt/search-tools-pg-release-' + stamp + '-168ae95-clean')
DATABASE = 'searchtools_pg_r1_rollback_20260906_153842' if PRODUCTION else 'search_tools_staging'
step = 'start'


class GateFailure(RuntimeError):
    """Only fixed diagnostic gate names may be reported; never config values."""


def failure_gate(error):
    if isinstance(error, GateFailure) and re.fullmatch(r'[A-Z0-9_]+', str(error)):
        return str(error)
    return 'UNEXPECTED_' + re.sub(r'[^A-Z0-9]+', '_', step.upper())


def checked(args, timeout=60, gate='COMMAND_EXIT_ZERO'):
    try:
        result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, timeout=timeout, check=False)
    except Exception:
        raise GateFailure(gate) from None
    if result.returncode:
        raise GateFailure(gate)
    return result.stdout.strip()


def as_deploy(*args, timeout=60, gate='DEPLOY_USER_COMMAND'):
    if PRODUCTION and args and args[0] == 'git':
        args = ('git', '-c', 'safe.directory=' + str(LIVE),
                '-c', 'safe.directory=' + str(CANDIDATE), *args[1:])
    return checked(['sudo', '-n', '-u', OWNER, 'env', 'GIT_TERMINAL_PROMPT=0',
                    'GIT_PAGER=cat', *args], timeout=timeout, gate=gate)


def live_checkout_status_clean(status):
    """Observed on production 2026-10-02 (PO-approved change): the old release keeps its
    shared venv as an untracked symlink `.venv` (only status entry; `.venv/` in .gitignore
    does not match a symlink). Accept exactly that one entry, nothing else."""
    if not status:
        return True
    if not PRODUCTION or status != '?? .venv':
        return False
    venv = LIVE / '.venv'
    try:
        return venv.is_symlink() and venv.resolve(strict=True).is_dir()
    except (OSError, RuntimeError):
        return False


def worker_python_matches(executable):
    """Compare executable identity, not the versioned venv directory name."""
    try:
        if not pathlib.Path(executable).is_absolute():
            return False
        expected = (LIVE / '.venv/bin/python').resolve(strict=True)
        return expected.is_file() and pathlib.Path(executable).resolve(strict=True) == expected
    except (OSError, ValueError, RuntimeError):
        return False


def worker_entrypoint(arguments):
    """Return the script Python executes; reject -c/-m/unknown option forms."""
    index = 1
    while index < len(arguments) and arguments[index] in ('-u', '-B', '-E', '-s', '-S', '-I', '-O', '-OO'):
        index += 1
    if index < len(arguments) and arguments[index] == '--':
        index += 1
    return arguments[index] if index < len(arguments) else None


def verify_entrypoint(name, start, cmdline):
    if globals().get('PRODUCTION', False):
        return verify_production_entrypoint(name, start, cmdline)
    role = 'WEB' if name == WEB else 'WORKER'
    path = re.search(r'\bpath=([^ ;]+)', start)
    argv = re.search(r'\bargv\[\]=([^;]+)', start)
    if not path or not argv:
        raise GateFailure(role + '_EXECSTART_FORMAT')
    try:
        tokens = shlex.split(argv.group(1).strip())
    except ValueError:
        raise GateFailure(role + '_EXECSTART_ARGV_PARSE') from None
    if name == WEB:
        # Keep the existing web acceptance conditions unchanged.
        expected = 'search:app'
        if path.group(1) != str(LIVE / '.venv/bin/gunicorn'):
            raise GateFailure('WEB_EXECSTART_PATH')
        if not tokens or tokens[0] != path.group(1) or tokens.count(expected) != 1:
            raise GateFailure('WEB_EXECSTART_ARGV')
        if any(x.endswith(':app') and x != expected for x in tokens):
            raise GateFailure('WEB_ADDITIONAL_ENTRYPOINT')
        if not (cmdline.count(expected.encode()) == 1 or
                cmdline.count(b'gunicorn: master [search:app]') == 1):
            raise GateFailure('WEB_CMDLINE_ENTRYPOINT')
        return
    entries = ('scripts/import_worker.py', str(LIVE / 'scripts/import_worker.py'))
    if not worker_python_matches(path.group(1)):
        raise GateFailure('WORKER_EXECSTART_PYTHON_REALPATH')
    if not tokens or not worker_python_matches(tokens[0]):
        raise GateFailure('WORKER_EXECSTART_ARGV_PYTHON_REALPATH')
    if worker_entrypoint(tokens) not in entries or sum(token in entries for token in tokens) != 1:
        raise GateFailure('WORKER_EXECSTART_ENTRYPOINT')
    if any(token.endswith('.py') and token not in entries for token in tokens):
        raise GateFailure('WORKER_ADDITIONAL_ENTRYPOINT')
    process_args = [os.fsdecode(token) for token in cmdline if token]
    if not process_args or not worker_python_matches(process_args[0]):
        raise GateFailure('WORKER_CMDLINE_PYTHON_REALPATH')
    if worker_entrypoint(process_args) not in entries or sum(token in entries for token in process_args) != 1:
        raise GateFailure('WORKER_CMDLINE_ENTRYPOINT')
    if any(token.endswith('.py') and token not in entries for token in process_args):
        raise GateFailure('WORKER_CMDLINE_ADDITIONAL_ENTRYPOINT')


def verify_production_entrypoint(name, start, cmdline):
    role = 'web' if name == WEB else 'worker'
    path = re.search(r'\bpath=([^ ;]+)', start)
    argv = re.search(r'\bargv\[\]=([^;]+)', start)
    if not path or not argv:
        raise GateFailure('PRODUCTION_EXECSTART_FORMAT')
    try:
        tokens = shlex.split(argv.group(1).strip())
    except ValueError:
        raise GateFailure('PRODUCTION_EXECSTART_FORMAT') from None
    if (len(tokens) != 4 or tokens[1:3] != ['-I', '-B']
            or not worker_python_matches(path.group(1)) or not worker_python_matches(tokens[0])):
        raise GateFailure('PRODUCTION_LAUNCHER_PYTHON_ARGS')
    launcher = pathlib.Path(tokens[3])
    if (not launcher.is_absolute() or launcher.name != role + '.py'
            or launcher.parent.parent != LIVE.parent
            or not launcher.parent.name.startswith(LIVE.name + '-launchers-')
            or launcher.resolve(strict=True) != launcher or not launcher.is_file()):
        raise GateFailure('PRODUCTION_LAUNCHER_PATH')
    actual = [os.fsdecode(token) for token in cmdline if token]
    matches_launcher = (len(actual) == 4 and actual[1:3] == ['-I','-B']
                        and worker_python_matches(actual[0]) and actual[3] == str(launcher))
    # Keep the existing web recognition fallback/S1 risk explicitly accepted by PO.
    web_fallback = name == WEB and (cmdline.count(b'search:app') == 1 or
                                  cmdline.count(b'gunicorn: master [search:app]') == 1)
    # Observed on production 2026-10-02 (PO-approved change): the worker launcher execs into
    # the real program, so the running worker is exactly [live venv python, LIVE/scripts/import_worker.py].
    worker_exec = (name == WORKER and len(actual) == 2 and worker_python_matches(actual[0])
                   and actual[1] == str(LIVE / 'scripts/import_worker.py'))
    if not matches_launcher and not web_fallback and not worker_exec:
        raise GateFailure('PRODUCTION_LAUNCHER_CMDLINE')
    return launcher


def dropin_content(release, launcher):
    return ('[Service]\nWorkingDirectory=' + str(release) + '\nExecStart=\nExecStart="' +
            str(release / '.venv/bin/python') + '" "-I" "-B" "' + str(launcher) + '"\n').encode()


def copy_production_launchers(source, destination, old_release, new_release):
    if (source.is_symlink() or source.resolve(strict=True) != source or not source.is_dir()
            or destination.exists() or destination.is_symlink()):
        raise GateFailure('LAUNCHER_COPY_PATH')
    items = sorted(source.rglob('*'))
    files = []
    for item in items:
        if item.is_symlink() or (not item.is_dir() and (not item.is_file() or item.suffix != '.py')):
            raise GateFailure('LAUNCHER_COPY_NON_PYTHON_OR_SYMLINK')
        if item.is_file():
            files.append(item)
    if not all((source / name) in files for name in ('web.py','worker.py')):
        raise GateFailure('LAUNCHER_PAIR_PRESENT')
    old = str(old_release).encode()
    new = str(new_release).encode()
    contents = {}
    for item in files:
        data = item.read_bytes()
        if item.name in ('web.py','worker.py') and old not in data:
            raise GateFailure('LAUNCHER_OLD_RELEASE_REFERENCE')
        contents[item] = (data, data.replace(old, new))
    shutil.copytree(source, destination, copy_function=shutil.copy2)
    manifest = {}
    for item, (before, after) in contents.items():
        relative = item.relative_to(source)
        copied = destination / relative
        copied.write_bytes(after)
        shutil.copystat(item, copied)
        info = item.stat()
        os.chown(copied, info.st_uid, info.st_gid)
        manifest[str(relative)] = hashlib.sha256(after).hexdigest()
        # Only paths are displayed: unmodified context may contain credentials.
        for line_no, (left, right) in enumerate(zip(before.decode('utf-8').splitlines(),
                                                   after.decode('utf-8').splitlines()), 1):
            if left != right:
                safe_left = str(old_release).join('<unchanged>' if p else '' for p in left.split(str(old_release)))
                safe_right = str(new_release).join('<unchanged>' if p else '' for p in right.split(str(new_release)))
                print('@@ ' + str(relative) + ':' + str(line_no) + ' (context redacted) @@', flush=True)
                print('- ' + safe_left, flush=True)
                print('+ ' + safe_right, flush=True)
    for item in [source] + [p for p in items if p.is_dir()]:
        target = destination / item.relative_to(source)
        info = item.stat()
        shutil.copystat(item, target)
        os.chown(target, info.st_uid, info.st_gid)
    return manifest


def finish_production_prepare(launchers, release_info):
    if launchers[WEB].parent != launchers[WORKER].parent:
        raise GateFailure('PRODUCTION_LAUNCHER_PAIR')
    old_venv = LIVE / '.venv'
    if not old_venv.is_symlink() or not old_venv.resolve(strict=True).is_dir():
        raise GateFailure('SHARED_VENV_SOURCE')
    target = old_venv.resolve(strict=True)
    (CANDIDATE / '.venv').symlink_to(target, target_is_directory=True)
    # Local Git metadata only: a directory-only .gitignore pattern may not ignore a symlink.
    exclude = CANDIDATE / '.git/info/exclude'
    with exclude.open('a') as stream:
        stream.write('\n/.venv\n')
    for directory, dirs, files in os.walk(CANDIDATE, followlinks=False):
        for item in [pathlib.Path(directory)] + [pathlib.Path(directory)/name for name in dirs+files]:
            os.lchown(item, release_info.st_uid, release_info.st_gid)
    os.chmod(CANDIDATE, stat.S_IMODE(release_info.st_mode))
    new_launchers = pathlib.Path(str(CANDIDATE) + '-launchers-rme')
    manifest = copy_production_launchers(launchers[WEB].parent, new_launchers, LIVE, CANDIDATE)
    CHECKPOINT_DIR.mkdir(mode=0o700)
    for name, role in ((WEB,'web'),(WORKER,'worker')):
        staged_dir = CHECKPOINT_DIR / (name + '.d')
        staged_dir.mkdir(mode=0o700)
        fd = os.open(staged_dir / DROPIN_NAME, os.O_WRONLY|os.O_CREAT|os.O_EXCL, 0o600)
        with os.fdopen(fd,'wb') as stream:
            stream.write(dropin_content(CANDIDATE, new_launchers / (role + '.py')))
    if as_deploy('git','-C',str(CANDIDATE),'status','--porcelain','--untracked-files=all'):
        raise GateFailure('PRODUCTION_RELEASE_CLEAN')
    if (as_deploy('git','-C',str(LIVE),'rev-parse','HEAD') != BASE or not live_checkout_status_clean(
            as_deploy('git','-C',str(LIVE),'status','--porcelain','--untracked-files=all'))):
        raise GateFailure('PRODUCTION_OLD_RELEASE_UNCHANGED')
    return {'launchers_old':str(launchers[WEB].parent), 'launchers_new':str(new_launchers),
            'launcher_hashes':manifest, 'venv_target':str(target),
            'release_uid':release_info.st_uid, 'release_gid':release_info.st_gid,
            'release_mode':stat.S_IMODE(release_info.st_mode), 'dropin_name':DROPIN_NAME}


def service_info(name):
    role = 'WEB' if name == WEB else 'WORKER'
    lines = checked(['systemctl', 'show', name, '--no-pager', '-p', 'ActiveState',
                     '-p', 'MainPID', '-p', 'User'], gate=role + '_SERVICE_PROPERTIES').splitlines()
    info = dict(line.split('=', 1) for line in lines if '=' in line)
    pid = info.get('MainPID', '')
    if info.get('ActiveState') != 'active' or not pid.isdigit() or int(pid) <= 0:
        raise GateFailure(role + '_ACTIVE_PID')
    if info.get('User') != OWNER:
        raise GateFailure(role + '_SERVICE_USER')
    try:
        cwd = pathlib.Path('/proc', pid, 'cwd').resolve(strict=True)
    except OSError:
        raise GateFailure(role + '_CWD_READ') from None
    if cwd != LIVE:
        raise GateFailure(role + '_CWD_MATCH')
    # Effective unit is read in memory only: never print ExecStart/environment.
    start = checked(['systemctl', 'show', name, '--no-pager', '-p', 'ExecStart'],
                    gate=role + '_EXECSTART_READ')
    try:
        cmdline = pathlib.Path('/proc', pid, 'cmdline').read_bytes().split(b'\0')
    except OSError:
        raise GateFailure(role + '_CMDLINE_READ') from None
    return verify_entrypoint(name, start, cmdline)


try:
    step = 'read-only gates'
    launchers = {}
    for name in (WEB, WORKER):
        launchers[name] = service_info(name)
    if not LIVE.is_dir() or LIVE.is_symlink():
        raise GateFailure('LIVE_CHECKOUT_PATH')
    if as_deploy('git', '-C', str(LIVE), 'rev-parse', 'HEAD', gate='LIVE_COMMIT_READ') != BASE:
        raise GateFailure('LIVE_BASELINE_COMMIT')
    if not live_checkout_status_clean(as_deploy('git', '-C', str(LIVE), 'status', '--porcelain',
                                                '--untracked-files=all', gate='LIVE_STATUS_READ')):
        raise GateFailure('LIVE_CHECKOUT_CLEAN')
    if not BACKUP_ROOT.is_dir() or BACKUP_ROOT.is_symlink():
        raise GateFailure('BACKUP_DIRECTORY')
    if CANDIDATE.exists() or CANDIDATE.is_symlink() or STATE.exists() or STATE.is_symlink():
        raise GateFailure('PREPARE_ARTIFACTS_ABSENT')
    if PRODUCTION:
        if CHECKPOINT_DIR.exists() or CHECKPOINT_DIR.is_symlink():
            raise GateFailure('PRODUCTION_CHECKPOINT_UNUSED')
        if pathlib.Path(str(CANDIDATE)+'-launchers-rme').exists():
            raise GateFailure('PRODUCTION_LAUNCHER_DEST_UNUSED')
        release_info = LIVE.stat()
    # Explicitly transferred by scp from Mac; never fetch a private HTTPS remote.
    # Prepare may be invoked by root while the scp login is root or deploy.
    # Set permissions on this exact task artifact only, via a non-symlink FD.
    step = 'verify transferred bundle'
    identity = pwd.getpwnam(OWNER)
    fd = os.open(BUNDLE, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size <= 0
                or info.st_uid not in (0, identity.pw_uid)):
            raise GateFailure('BUNDLE_FILE_IDENTITY')
        os.fchown(fd, identity.pw_uid, identity.pw_gid)
        os.fchmod(fd, 0o600)
    finally:
        os.close(fd)
    as_deploy('git', '-C', str(LIVE), 'bundle', 'verify', str(BUNDLE), gate='BUNDLE_VERIFY')
    if as_deploy('git', '-C', str(LIVE), 'bundle', 'list-heads', str(BUNDLE), gate='BUNDLE_HEADS_READ') != TARGET + ' refs/remotes/origin/main':
        raise GateFailure('BUNDLE_TARGET_HEAD')
    if shutil.disk_usage(LIVE.parent).free < 5 * 1024**3:
        raise GateFailure('CODE_DISK_FREE_SPACE')
    print('PREPARE gates PASS:', 'production' if PRODUCTION else 'staging',
          'two services, clean reviewed baseline, backup path, free space', flush=True)

    step = 'private candidate directory'
    identity = pwd.getpwnam(OWNER)
    CANDIDATE.mkdir(mode=0o700)
    os.chown(CANDIDATE, identity.pw_uid, identity.pw_gid)
    print('PREPARE: private candidate directory allocated', flush=True)

    step = 'clone baseline and fetch verified bundle'
    as_deploy('git', 'clone', '--quiet', '--no-checkout', '--no-hardlinks',
              str(LIVE), str(CANDIDATE), timeout=180, gate='CANDIDATE_CLONE_BASELINE')
    if as_deploy('git', '-C', str(CANDIDATE), 'rev-parse', 'HEAD') != BASE:
        raise GateFailure('CANDIDATE_BASELINE_COMMIT')
    as_deploy('git', '-C', str(CANDIDATE), 'fetch', '--quiet', '--no-tags',
              str(BUNDLE), 'refs/remotes/origin/main', timeout=180, gate='CANDIDATE_FETCH_BUNDLE')
    if as_deploy('git', '-C', str(CANDIDATE), 'rev-parse', 'FETCH_HEAD') != TARGET:
        raise GateFailure('BUNDLE_FETCH_TARGET')
    as_deploy('git', '-C', str(CANDIDATE), 'checkout', '--quiet', '--detach', TARGET, gate='CANDIDATE_CHECKOUT_TARGET')
    if as_deploy('git', '-C', str(CANDIDATE), 'rev-parse', 'HEAD') != TARGET:
        raise GateFailure('CANDIDATE_TARGET_COMMIT')
    if as_deploy('git', '-C', str(CANDIDATE), 'status', '--porcelain', '--untracked-files=all'):
        raise GateFailure('CANDIDATE_CLEAN')
    if as_deploy('git', '-C', str(CANDIDATE), 'diff', '--name-only', BASE,
                 TARGET, '--', 'requirements.txt'):
        raise GateFailure('REQUIREMENTS_UNCHANGED')
    if as_deploy('git', '-C', str(CANDIDATE), 'diff', '--name-only', BASE, TARGET, '--', 'sql/'):
        raise GateFailure('MIGRATIONS_UNCHANGED')
    for needed in ('static/ui_system.css', 'templates/login.html', 'sql/migration_033_regulatory_manual_edit.sql',
                   'quote_to_order.py', 'assets/quote_to_order/bang-hang-hoa_template.xlsx',
                   'templates/quote_to_order.html', 'static/regulatory_manual.js', 'static/quote_to_order.css',
                   'regulatory.py', 'regulatory_manual.py', 'regulatory_import_jobs.py', 'admin_regulatory.py',
                   'templates/_user_nav.html', 'templates/admin_regulatory.html',
                   'templates/admin_regulatory_rule.html', 'templates/admin_regulatory_rules.html',
                   'templates/admin_regulatory_protection.html'):
        if not (CANDIDATE / needed).is_file():
            raise GateFailure('CANDIDATE_FILES_PRESENT')
    print('PREPARE candidate PASS:', TARGET, 'requirements unchanged', flush=True)

    step = 'write non-secret checkpoint'
    os.umask(0o077)
    production_state = finish_production_prepare(launchers, release_info) if PRODUCTION else {}
    state = {'web': WEB, 'worker': WORKER, 'owner': OWNER,
             'live': str(LIVE), 'candidate': str(CANDIDATE),
             'baseline_commit': BASE, 'target_commit': TARGET,
             'database_name': DATABASE}
    if PRODUCTION:
        state.update(production_state, profile='production')
    fd = os.open(STATE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as target:
        json.dump(state, target, sort_keys=True)
        target.flush()
        os.fsync(target.fileno())
    print('PREPARE complete; checkpoint file (no secrets):', STATE, flush=True)
    print('NO service stop, backup, migration or live checkout update occurred.', flush=True)
except Exception as error:
    print('PREPARE STOP at', step, 'gate=' + failure_gate(error),
          '; no configuration values printed; no automatic cleanup/retry or cutover.', flush=True)
    sys.exit(1)
