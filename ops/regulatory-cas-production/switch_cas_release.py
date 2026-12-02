"""Switch to CAS-only release, both services; automatically restore prior code on failure.
Derived from the last successful code-only release scripts. No migration, DB write, cleanup or backup.
PRODUCTION MUTATION: run only after PO approval; --production is required.
"""
import hashlib
import json
import os
import pathlib
import pwd
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import time
import urllib.request
from urllib.parse import parse_qs, unquote, urlsplit

WEB = 'search-tools-staging.service'
WORKER = 'search-tools-import-worker.service'
LIVE = pathlib.Path('/srv/search-tools')
BACKUP_ROOT = pathlib.Path('/srv/backups/search-tools')
CANDIDATE = pathlib.Path('/srv/search-tools-regulatory-2ec9b6c-candidate')
STATE = BACKUP_ROOT / 'regulatory-manual-edit-2ec9b6c-prepared.json'
DUMP = BACKUP_ROOT / 'regulatory-manual-edit-2ec9b6c-prechange.dump'
BASE = 'a8b4cf406b5275adf154791d4019427ed6318547'
TARGET = '168ae957b3ad08fb18692018e7e0235a96281723'
OWNER = 'deploy'
DATABASE = 'search_tools_staging'
step = 'read-only preflight'
services_stopped = False
migration_committed = False
MILESTONE = BACKUP_ROOT / 'regulatory-manual-edit-2ec9b6c-cutover-state.json'
PRODUCTION = sys.argv[1:] == ['--production']
if sys.argv[1:] != ['--production']:
    raise SystemExit('PRODUCTION_ONLY')
PG_MAJOR = '14' if PRODUCTION else '16'
DROPIN_NAME = 'zzzzzzzzzzzzzz-cas-168ae95.conf'
SYSTEMD_ROOT = pathlib.Path('/etc/systemd/system')
CHECKPOINT_DIR = None
migration_attempted = False
PG_MIGRATION_APP = 'rme-033-production-migration' if PRODUCTION else 'rme-033-staging-migration'
if PRODUCTION:
    WEB = 'search-tools-pg.service'
    OWNER = 'searchtools-pg'
    LIVE = pathlib.Path('/opt/search-tools-pg-release-20261005T101557Z-09610a1-clean')
    BASE = '09610a19931a1b862dd4f8b7020c170efbab65f5'
    DATABASE = 'searchtools_pg_r1_rollback_20260906_153842'
    BACKUP_ROOT = pathlib.Path('/var/backups/search-tools-production')
    CHECKPOINT_DIR = BACKUP_ROOT / 'cas-release-168ae95'
    STATE = CHECKPOINT_DIR / 'prepared.json'
    DUMP = CHECKPOINT_DIR / 'prechange.dump'
    MILESTONE = CHECKPOINT_DIR / 'switch-state.json'
    CANDIDATE = None  # populated only from validated production checkpoint
OLD_LIVE = LIVE


handling_failure = False


def interrupted(_signum, _frame):
    if handling_failure:
        return  # once failure handling began, a second signal must not skip the rollback
    raise GateFailure('OPERATOR_SESSION_INTERRUPTED')


signal.signal(signal.SIGHUP, interrupted)
signal.signal(signal.SIGTERM, interrupted)


def milestone(phase):
    """Persist non-secret progress before crossing each irreversible gate."""
    if MILESTONE.is_symlink():
        raise GateFailure('MILESTONE_NOT_SYMLINK')
    data = {'phase': phase, 'live': str(LIVE), 'database': DATABASE,
            'baseline': BASE, 'target': TARGET, 'migration_committed': migration_committed}
    temp = pathlib.Path(str(MILESTONE) + '.new')
    if temp.exists() or temp.is_symlink():
        raise GateFailure('MILESTONE_WRITE_NOT_PENDING')
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as stream:
        json.dump(data, stream, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, MILESTONE)


def report(*values):
    try:
        print(*values, flush=True)
    except OSError:
        pass  # a closed SSH session must not stop the automatic rollback


class GateFailure(RuntimeError):
    """Only fixed diagnostic gate names may be reported; never config values."""


def failure_gate(error):
    if isinstance(error, GateFailure) and re.fullmatch(r'[A-Z0-9_]+', str(error)):
        return str(error)
    return 'UNEXPECTED_' + re.sub(r'[^A-Z0-9]+', '_', step.upper())


def checked(args, env=None, timeout=60, gate='COMMAND_EXIT_ZERO'):
    try:
        result = subprocess.run(args, env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True,
                                timeout=timeout, check=False)
    except GateFailure as error:
        if str(error) == 'OPERATOR_SESSION_INTERRUPTED':
            raise  # keep the operator interrupt recognisable (never retried by settle)
        raise GateFailure(gate) from None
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
    # S1 web fallback remains a known risk explicitly accepted by PO; not a new S1 fix.
    web_fallback = name == WEB and (cmdline.count(b'search:app') == 1 or
                                  cmdline.count(b'gunicorn: master [search:app]') == 1)
    # Observed on production 2026-10-02 (PO-approved change): the worker launcher execs into
    # the real program, so the running worker is exactly [live venv python, LIVE/scripts/import_worker.py].
    worker_exec = (name == WORKER and len(actual) == 2 and worker_python_matches(actual[0])
                   and actual[1] == str(LIVE / 'scripts/import_worker.py'))
    if not matches_launcher and not web_fallback and not worker_exec:
        raise GateFailure('PRODUCTION_LAUNCHER_CMDLINE')
    return launcher


def unit(name, active=True):
    role = 'WEB' if name == WEB else 'WORKER'
    lines = checked(['systemctl', 'show', name, '--no-pager', '-p', 'ActiveState',
                     '-p', 'SubState', '-p', 'MainPID', '-p', 'User'],
                    gate=role + '_SERVICE_PROPERTIES').splitlines()
    info = dict(line.split('=', 1) for line in lines if '=' in line)
    pid = info.get('MainPID', '')
    if active:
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
        # Read effective ExecStart only into memory, never print its arguments.
        start = checked(['systemctl', 'show', name, '--no-pager', '-p', 'ExecStart'],
                        gate=role + '_EXECSTART_READ')
        try:
            cmdline = pathlib.Path('/proc', pid, 'cmdline').read_bytes().split(b'\0')
        except OSError:
            raise GateFailure(role + '_CMDLINE_READ') from None
        verify_entrypoint(name, start, cmdline)
        return int(pid)
    if info.get('ActiveState') != 'inactive' or pid not in ('0', ''):
        raise GateFailure(role + '_STOPPED')
    return 0


def assert_worker_cgroup_empty():
    group = checked(['systemctl', 'show', WORKER, '--no-pager', '-p', 'ControlGroup', '--value'])
    if not group:
        return  # systemd removed the entire cgroup after unit stopped
    if not group.startswith('/system.slice/') or not group.endswith('.service'):
        raise GateFailure('WORKER_CGROUP_PATH')
    directory = pathlib.Path('/sys/fs/cgroup') / group.lstrip('/')
    if directory.exists():
        for current, _dirs, _files in os.walk(directory):
            procs = pathlib.Path(current) / 'cgroup.procs'
            if procs.exists() and procs.read_text().strip():
                raise GateFailure('WORKER_CGROUP_EMPTY')


def env_dsn(pid):
    records = pathlib.Path('/proc', str(pid), 'environ').read_bytes().split(b'\0')
    match = [r.split(b'=', 1)[1] for r in records if r.startswith(b'DATABASE_URL=')]
    if len(match) != 1 or not match[0]:
        raise GateFailure('LIVE_PROCESS_CONNECTION_PRESENT')
    return match[0]


def pg_environment(dsn):
    url = urlsplit(dsn.decode('utf-8'))
    if url.scheme not in ('postgres', 'postgresql') or not url.hostname or not url.username:
        raise GateFailure('PG_CONNECTION_FORMAT')
    if unquote(url.path.lstrip('/')) != DATABASE:
        raise GateFailure('PG_STAGING_DATABASE_NAME')
    options = parse_qs(url.query, strict_parsing=True) if url.query else {}
    allowed = {'sslmode':'PGSSLMODE', 'sslrootcert':'PGSSLROOTCERT',
               'connect_timeout':'PGCONNECT_TIMEOUT',
               'target_session_attrs':'PGTARGETSESSIONATTRS'}
    if set(options) - set(allowed) or any(len(x) != 1 for x in options.values()):
        raise GateFailure('PG_CONNECTION_OPTIONS')
    pg = {'PATH':'/usr/local/bin:/usr/bin:/bin', 'PGHOST':url.hostname,
          'PGDATABASE':DATABASE, 'PGUSER':unquote(url.username)}
    if url.port:
        pg['PGPORT'] = str(url.port)
    if url.password is not None:
        pg['PGPASSWORD'] = unquote(url.password)
    for name, variable in allowed.items():
        if name in options:
            pg[variable] = options[name][0]
    return pg


def query(pg, sql, timeout=180):
    env = dict(pg, PGOPTIONS='-c default_transaction_read_only=on -c statement_timeout=120000')
    return checked(['psql', '-X', '-v', 'ON_ERROR_STOP=1', '-Atq',
                    '-c', sql], env=env, timeout=timeout, gate='PG_READ_ONLY_QUERY')


def pending(pg):
    for name in ('regulatory_import_jobs', 'product_import_jobs', 'stock_import_jobs'):
        counts = query(pg, "SELECT count(*) FILTER (WHERE status='queued'), "
                       "count(*) FILTER (WHERE status='running') FROM " + name)
        if counts != '0|0':
            raise GateFailure('QUEUE_EMPTY_' + name.upper())


def snapshot(pg):
    return query(pg, "SELECT "
                 "(SELECT count(*) FROM products),"
                 "(SELECT count(*) FROM stock_items),"
                 "(SELECT count(*) FROM regulatory_rules),"
                 "(SELECT count(*) FROM regulatory_rules WHERE NOT is_active),"
                 "(SELECT count(*) FROM regulatory_statuses)")


def assert_schema(pg, migrated):
    # Distinguish ABSENT from PARTIAL. A single missing trigger is not proof
    # that a prior attempt never created tables/columns or an invalid index.
    footprint = query(pg, "SELECT "
        "to_regclass('regulatory_rule_manual_keys') IS NOT NULL,"
        "to_regclass('regulatory_rule_manual_events') IS NOT NULL,"
        "EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema=current_schema() "
        "AND table_name='regulatory_rules' AND column_name='revision'),"
        "EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema=current_schema() "
        "AND table_name='regulatory_rules' AND column_name='manual_protected'),"
        "EXISTS(SELECT 1 FROM pg_trigger WHERE tgrelid=to_regclass('regulatory_rules') "
        "AND tgname='zz_regulatory_rule_revision'),"
        "to_regprocedure('update_regulatory_rule_revision()') IS NOT NULL,"
        "to_regclass('regulatory_manual_key_identity') IS NOT NULL,"
        "to_regclass('regulatory_manual_key_owner') IS NOT NULL,"
        "to_regclass('regulatory_manual_event_history') IS NOT NULL").split('|')
    if footprint != (['t'] * 9 if migrated else ['f'] * 9):
        raise GateFailure('SCHEMA_033_COMPLETE' if migrated else 'SCHEMA_033_ALL_ABSENT')
    if migrated:
        if query(pg, "SELECT count(*) FROM pg_trigger WHERE tgrelid=to_regclass('regulatory_rules') "
                 "AND tgname='zz_regulatory_rule_revision' AND tgenabled<>'D'") != '1':
            raise GateFailure('SCHEMA_033_TRIGGER_ENABLED')
        indexes = query(pg, "SELECT count(*) FROM pg_index WHERE "
            "indexrelid IN (to_regclass('regulatory_manual_key_identity'),"
            "to_regclass('regulatory_manual_key_owner'),"
            "to_regclass('regulatory_manual_event_history')) "
            "AND indisvalid AND indisready")
        if indexes != '3':
            raise GateFailure('SCHEMA_033_INDEXES_VALID_READY')
    for name in ('admin_menu_grants', 'stock_manual_requests', 'regulatory_import_jobs'):
        if query(pg, "SELECT to_regclass('" + name + "') IS NOT NULL") != 't':
            raise GateFailure('BASELINE_SCHEMA_' + name.upper())


def stray_worker_count():
    count = 0
    for proc in pathlib.Path('/proc').iterdir():
        if not proc.name.isdigit():
            continue
        try:
            if pathlib.Path(proc, 'cwd').resolve() != LIVE:
                continue
            cmd = pathlib.Path(proc, 'cmdline').read_bytes().replace(b'\0', b' ')
            if b'import_worker.py' in cmd or (PRODUCTION and b'/worker.py' in cmd):
                count += 1
        except FileNotFoundError:
            continue
        except (OSError, PermissionError):
            raise GateFailure('WORKER_PROCESSES_INSPECTABLE') from None
    return count


def listening_ports(pid):
    inodes = set()
    for fd in pathlib.Path('/proc', str(pid), 'fd').iterdir():
        try:
            link = os.readlink(fd)
            if link.startswith('socket:['):
                inodes.add(link[8:-1])
        except OSError:
            continue
    # IPv4 loopback request can only reach sockets bound on 127.0.0.1 or
    # 0.0.0.0. Disallow a competing eligible listener on that same port.
    eligible = []
    for line in pathlib.Path('/proc/net/tcp').read_text().splitlines()[1:]:
        fields = line.split()
        if len(fields) <= 9 or fields[3] != '0A':
            continue
        address, port = fields[1].split(':')
        if address in ('0100007F', '00000000'):
            eligible.append((int(port, 16), fields[9]))
    mine = {port for port, inode in eligible if inode in inodes}
    if len(mine) != 1 or any(port in mine and inode not in inodes for port, inode in eligible):
        raise GateFailure('WEB_IPV4_LISTENER_OWNERSHIP')
    return mine


def execstart_config_identity(value):
    """Extract only configured path/argv from every systemctl ExecStart record.

    Fields such as pid, start_time, stop_time, code and status are runtime
    observations. They must not enter a configuration fingerprint.
    Unsupported/malformed records fail closed without echoing their values.
    """
    # Do not treat semicolons/braces inside quoted or escaped arguments as
    # separators between systemd's structured fields.
    field = r'''(?:[^;'"\\]|\\.|"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')*'''
    pattern = re.compile(r'\{\s*path=(' + field + r')\s*;\s*argv\[\]=(' + field + r')\s*;[^{}]*\}', re.S)
    identities = []
    position = 0
    for record in pattern.finditer(value):
        if value[position:record.start()].strip():
            raise GateFailure('EXECSTART_CONFIG_FORMAT')
        try:
            paths = shlex.split(record.group(1).strip())
            argv = tuple(shlex.split(record.group(2).strip()))
        except ValueError:
            raise GateFailure('EXECSTART_CONFIG_ARGV_PARSE') from None
        if len(paths) != 1 or not argv:
            raise GateFailure('EXECSTART_CONFIG_PATH_ARGV')
        identities.append((paths[0], argv))
        position = record.end()
    if not identities or value[position:].strip():
        raise GateFailure('EXECSTART_CONFIG_FORMAT')
    return tuple(identities)


def environment_source_fingerprint(planned_switch=False):
    """Compare stable service config plus file metadata; never read .env contents."""
    fingerprints = []
    properties = ('ExecStart', 'Environment', 'EnvironmentFiles', 'FragmentPath', 'DropInPaths')
    for name in (WEB, WORKER):
        settings = checked(['systemctl', 'show', name, '--no-pager',
                            '-p', 'ExecStart', '-p', 'Environment',
                            '-p', 'EnvironmentFiles', '-p', 'FragmentPath',
                            '-p', 'DropInPaths'], gate='ENVIRONMENT_SOURCE_CONFIG_READ')
        data = dict(line.split('=', 1) for line in settings.splitlines() if '=' in line)
        if not all(key in data for key in properties):
            raise GateFailure('ENVIRONMENT_SOURCE_PROPERTIES_COMPLETE')
        stable = {key:data[key] for key in properties if key != 'ExecStart'}
        stable['ExecStart'] = execstart_config_identity(data['ExecStart'])
        dropins = data['DropInPaths'].split()
        if planned_switch:
            # ExecStart/WorkingDirectory are verified against exact staged content
            # after reload. Compare all OLD config sources and Environment unchanged.
            staged_path = str(SYSTEMD_ROOT / (name + '.d') / DROPIN_NAME)
            dropins = [path for path in dropins if path != staged_path]
            stable['ExecStart'] = 'PLANNED_RELEASE_SWITCH'
            stable['DropInPaths'] = ' '.join(dropins)
        # Keep an opaque digest, not the raw Environment values, in the snapshot.
        config_digest = hashlib.sha256(json.dumps(stable, sort_keys=True,
            ensure_ascii=True, separators=(',', ':')).encode('utf-8')).hexdigest()
        envfiles = re.findall(r'(/\S+)\s+\(ignore_errors=', data.get('EnvironmentFiles', ''))
        if not envfiles:
            raise GateFailure('ENVIRONMENT_SOURCE_FILES_PRESENT')
        unitfiles = [data.get('FragmentPath', '')] + dropins
        metadata = []
        for filename in envfiles + unitfiles:
            file = pathlib.Path(filename)
            if not file.is_file() or file.is_symlink():
                raise GateFailure('ENVIRONMENT_SOURCE_FILE_METADATA')
            stat = file.stat()  # stat metadata only; do not read environment file
            metadata.append((filename, stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns))
        fingerprints.append((name, config_digest, tuple(metadata)))
    return fingerprints


def production_checkpoint(state):
    required = {'profile':'production', 'web':WEB, 'worker':WORKER, 'owner':OWNER,
                'live':str(OLD_LIVE), 'baseline_commit':BASE, 'target_commit':TARGET,
                'database_name':DATABASE, 'dropin_name':DROPIN_NAME}
    if any(state.get(key) != value for key,value in required.items()):
        raise GateFailure('PRODUCTION_CHECKPOINT_MATCH')
    release = pathlib.Path(state['candidate'])
    if (release.parent != OLD_LIVE.parent or release == OLD_LIVE
            or not re.fullmatch(r'search-tools-pg-release-\d{8}T\d{6}Z-168ae95-clean', release.name)
            or release.resolve(strict=True) != release or not release.is_dir()):
        raise GateFailure('PRODUCTION_RELEASE_PATH')
    if state.get('launchers_new') != str(release)+'-launchers-rme':
        raise GateFailure('PRODUCTION_NEW_LAUNCHERS')
    root_info = release.stat()
    old_info = OLD_LIVE.stat()
    if (root_info.st_uid,root_info.st_gid,stat.S_IMODE(root_info.st_mode)) != (
            old_info.st_uid,old_info.st_gid,stat.S_IMODE(old_info.st_mode)):
        raise GateFailure('PRODUCTION_RELEASE_PERMISSIONS')
    if (not (release/'.venv').is_symlink()
            or (release/'.venv').resolve(strict=True) != (OLD_LIVE/'.venv').resolve(strict=True)
            or state.get('venv_target') != str((OLD_LIVE/'.venv').resolve(strict=True))):
        raise GateFailure('PRODUCTION_SHARED_VENV')
    launchers = pathlib.Path(state['launchers_new'])
    hashes = state.get('launcher_hashes',{})
    if not {'web.py','worker.py'} <= set(hashes):
        raise GateFailure('PRODUCTION_LAUNCHER_MANIFEST')
    for relative,digest in hashes.items():
        path = launchers / relative
        if (pathlib.Path(relative).is_absolute() or '..' in pathlib.Path(relative).parts
                or path.resolve(strict=True) != path or not path.is_file()
                or hashlib.sha256(path.read_bytes()).hexdigest() != digest):
            raise GateFailure('PRODUCTION_LAUNCHER_HASH')
    return release


def dropin_content(release, launcher):
    return ('[Service]\nWorkingDirectory=' + str(release) + '\nExecStart=\nExecStart="' +
            str(release / '.venv/bin/python') + '" "-I" "-B" "' + str(launcher) + '"\n').encode()


def activate_production_release(state):
    launchers = pathlib.Path(state['launchers_new'])
    copies = []
    for name,role in ((WEB,'web'),(WORKER,'worker')):
        directory = SYSTEMD_ROOT / (name + '.d')
        destination = directory / DROPIN_NAME
        staged = CHECKPOINT_DIR / (name + '.d') / DROPIN_NAME
        expected = dropin_content(CANDIDATE, launchers / (role+'.py'))
        if (directory.resolve(strict=True) != directory or not directory.is_dir()
                or destination.exists() or destination.is_symlink()
                or any(p.name >= DROPIN_NAME for p in directory.glob('*.conf'))):
            raise GateFailure('PRODUCTION_DROPIN_LAST_UNUSED')
        if staged.is_symlink() or not staged.is_file() or staged.read_bytes() != expected:
            raise GateFailure('PRODUCTION_STAGED_DROPIN_CONTENT')
        copies.append((destination, expected))
    for destination,content in copies:
        fd = os.open(destination, os.O_WRONLY|os.O_CREAT|os.O_EXCL, 0o644)
        with os.fdopen(fd, 'wb') as target:
            os.fchmod(target.fileno(), 0o644)
            target.write(content)
            target.flush()
            os.fsync(target.fileno())
    checked(['systemctl','daemon-reload'], gate='PRODUCTION_DAEMON_RELOAD')
    for name,role in ((WEB,'web'),(WORKER,'worker')):
        wd = checked(['systemctl','show',name,'-p','WorkingDirectory','--value'], gate='PRODUCTION_WORKING_DIRECTORY_READ')
        if wd != str(CANDIDATE):
            raise GateFailure('PRODUCTION_NEW_WORKING_DIRECTORY')
        output = checked(['systemctl','show',name,'-p','ExecStart','--value'], gate='PRODUCTION_EXECSTART_READ')
        python = str(CANDIDATE/'.venv/bin/python')
        expected = ((python, (python,'-I','-B',str(launchers/(role+'.py')))),)
        if execstart_config_identity(output) != expected:
            raise GateFailure('PRODUCTION_NEW_EXECSTART')


def settle(check, seconds=45):
    """Right after `systemctl start` the processes may not have chdir'd/exec'd/bound yet:
    retry a gate until it passes or the deadline expires (then the last gate is reported)."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            return check()
        except GateFailure as error:
            if str(error) == 'OPERATOR_SESSION_INTERRUPTED' or time.monotonic() > deadline:
                raise
        time.sleep(1)


def assert_services_down():
    """Config may only be changed under units that are really stopped."""
    for name in (WEB, WORKER):
        lines = checked(['systemctl', 'show', name, '--no-pager', '-p', 'ActiveState', '-p', 'MainPID'],
                        gate='ROLLBACK_SERVICE_PROPERTIES').splitlines()
        info = dict(line.split('=', 1) for line in lines if '=' in line)
        if info.get('ActiveState') not in ('inactive', 'failed') or info.get('MainPID') not in ('0', ''):
            raise GateFailure('ROLLBACK_SERVICES_NOT_STOPPED')


def rollback_to_previous_release(activated):
    """No data was written, so returning to the previous release is always safe.
    Remove only the drop-ins this run installed, reload, start the old release."""
    global LIVE
    for number in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
        signal.signal(number, signal.SIG_IGN)  # finish restoring even if the session drops
    try:
        for name in (WORKER, WEB):
            try:
                checked(['systemctl', 'stop', name], timeout=60)
            except Exception:
                pass
        if activated:
            settle(assert_services_down, seconds=90)  # a slow stop may still be finishing
            launchers = pathlib.Path(state['launchers_new'])
            for name, role in ((WEB, 'web'), (WORKER, 'worker')):
                path = SYSTEMD_ROOT / (name + '.d') / DROPIN_NAME
                expected = dropin_content(CANDIDATE, launchers / (role + '.py'))
                if path.is_symlink() or (path.exists() and path.read_bytes() != expected):
                    raise GateFailure('ROLLBACK_DROPIN_NOT_OURS')
                if path.exists():
                    path.unlink()
            checked(['systemctl', 'daemon-reload'], gate='ROLLBACK_DAEMON_RELOAD')
            for name in (WEB, WORKER):
                wd = checked(['systemctl', 'show', name, '-p', 'WorkingDirectory', '--value'])
                if wd != str(OLD_LIVE):
                    raise GateFailure('ROLLBACK_WORKING_DIRECTORY')
        LIVE = OLD_LIVE
        checked(['systemctl', 'start', WEB, WORKER], timeout=120, gate='ROLLBACK_START')
        settle(lambda: (unit(WEB), unit(WORKER)))
        try:
            milestone('rolled_back_to_previous_release')
        except BaseException:
            pass
        report('ROLLBACK DONE: previous release', BASE, 'is running again; no data was changed.')
    except BaseException as error:
        try:
            milestone('rollback_unconfirmed')
        except BaseException:
            pass
        report('ROLLBACK_UNCONFIRMED gate=' + failure_gate(error) +
               '; operator must inspect services. No data was changed by this script.')


activated = False
try:
    if os.geteuid() != 0:
        raise GateFailure('ROOT_REQUIRED')
    state = json.loads(STATE.read_text())
    CANDIDATE = production_checkpoint(state)
    if MILESTONE.exists() or MILESTONE.is_symlink():
        raise GateFailure('SWITCH_NOT_PREVIOUSLY_STARTED')
    if as_deploy('git', '-C', str(CANDIDATE), 'rev-parse', 'HEAD') != TARGET:
        raise GateFailure('CANDIDATE_TARGET_COMMIT')
    if as_deploy('git', '-C', str(CANDIDATE), 'status', '--porcelain', '--untracked-files=all'):
        raise GateFailure('CANDIDATE_CLEAN')
    asset = 'static/regulatory_manual.js'
    item = CANDIDATE / asset
    if not item.is_file() or item.is_symlink() or item.resolve() != item:
        raise GateFailure('CANDIDATE_FILE_PATH')
    source = subprocess.run(['sudo', '-n', '-u', OWNER, 'git', '-c', 'safe.directory=' + str(CANDIDATE),
                             '-C', str(CANDIDATE), 'show', TARGET + ':' + asset], stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=30)
    approved_css_hash = hashlib.sha256(source.stdout).hexdigest()
    if source.returncode or not source.stdout or approved_css_hash != hashlib.sha256(item.read_bytes()).hexdigest():
        raise GateFailure('CANDIDATE_GIT_BLOB_HASH')
    if as_deploy('git', '-C', str(LIVE), 'rev-parse', 'HEAD') != BASE:
        raise GateFailure('LIVE_BASELINE_COMMIT')
    if not live_checkout_status_clean(as_deploy('git', '-C', str(LIVE), 'status', '--porcelain',
                                                '--untracked-files=all')):
        raise GateFailure('LIVE_CHECKOUT_CLEAN')
    web_pid, worker_pid = unit(WEB), unit(WORKER)
    environment_before = environment_source_fingerprint()
    environment_fixed = environment_source_fingerprint(planned_switch=True)
    dsn = env_dsn(web_pid)
    if env_dsn(worker_pid) != dsn:
        raise GateFailure('LIVE_WEB_WORKER_DB_MATCH')
    pg = pg_environment(dsn)
    if query(pg, 'SELECT current_database()') != DATABASE:
        raise GateFailure('CONNECTED_DB_IDENTITY')
    if not query(pg, 'SHOW server_version').startswith(PG_MAJOR + '.'):
        raise GateFailure('POSTGRES_MAJOR')
    assert_schema(pg, True)
    pending(pg)
    before = snapshot(pg)
    ports = listening_ports(web_pid)
    if len(ports) != 1:
        raise GateFailure('WEB_SINGLE_LISTENER')
    port = next(iter(ports))
    http = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with http.open('http://127.0.0.1:%d/login' % port, timeout=12) as response:
        if response.status != 200:
            raise GateFailure('BASELINE_LOGIN_HTTP_200')
    report('CAS SWITCH read-only gate PASS; live', BASE, 'DB', DATABASE,
           'counts(products|stock|rules|inactive|statuses)=', before, 'loopback HTTP port verified=', port)
    os.umask(0o077)
    milestone('read_only_gate_passed')

    step = 'stop worker'
    milestone('stopping_worker')
    services_stopped = True  # stop may partially succeed before a timeout/error
    checked(['systemctl', 'stop', WORKER], gate='WORKER_STOP_COMMAND')
    unit(WORKER, active=False)
    assert_worker_cgroup_empty()
    if stray_worker_count():
        raise GateFailure('NO_STRAY_WORKER_PROCESS')
    pending(pg)
    report('[GHI] worker stopped; import queues zero')

    step = 'stop web'
    checked(['systemctl', 'stop', WEB], gate='WEB_STOP_COMMAND')
    unit(WEB, active=False)
    pending(pg)  # nothing may have been queued between the worker and web stops
    before = snapshot(pg)  # nobody can write now: the reference for "no data changed"
    report('[GHI] web stopped')

    step = 'switch reviewed release'
    if environment_source_fingerprint() != environment_before:
        raise GateFailure('ENVIRONMENT_SOURCE_UNCHANGED')
    activated = True  # from here a partial install is possible; rollback checks ownership
    activate_production_release(state)
    LIVE = CANDIDATE
    if as_deploy('git', '-C', str(LIVE), 'rev-parse', 'HEAD') != TARGET:
        raise GateFailure('LIVE_TARGET_COMMIT')
    milestone('code_switched')
    report('[GHI] release switched to', TARGET)

    step = 'start web and worker together'
    if environment_source_fingerprint(planned_switch=True) != environment_fixed:
        raise GateFailure('ENVIRONMENT_SOURCE_UNCHANGED')
    checked(['systemctl', 'start', WEB, WORKER], timeout=120, gate='START_BOTH_SERVICES')
    web_pid, worker_pid = settle(lambda: (unit(WEB), unit(WORKER)))
    if snapshot(pg) != before:
        raise GateFailure('POST_START_BUSINESS_COUNTS')
    if env_dsn(web_pid) != dsn or env_dsn(worker_pid) != dsn:
        raise GateFailure('NEW_WEB_WORKER_DB_MATCH')
    assert_schema(pg, True)
    report('[GHI] web + worker active on the same DB')

    step = 'read-only local HTTP smoke'
    def same_listener():  # listening_ports raises until the new web has bound its socket
        if listening_ports(web_pid) != {port}:
            raise GateFailure('NEW_WEB_LISTENER_MATCH')
    settle(same_listener)
    base_url = 'http://127.0.0.1:%d' % port
    with http.open(base_url + '/login', timeout=20) as response:
        if response.status != 200:
            raise GateFailure('NEW_LOGIN_HTTP_200')
    with http.open(base_url + '/static/' + asset.split('/', 1)[1], timeout=20) as response:
        if response.status != 200 or hashlib.sha256(response.read()).hexdigest() != approved_css_hash:
            raise GateFailure('NEW_UI_ASSET_HASH')
    time.sleep(5)  # a process that crashes right after start must not pass
    if (unit(WEB), unit(WORKER)) != (web_pid, worker_pid):
        raise GateFailure('NEW_SERVICES_STABLE')
    milestone('technical_smoke_passed_uat_pending')
    report('PRODUCTION CAS SWITCH PASS:', TARGET, 'login=200, asset hash match, business counts preserved; PO check still required')
except BaseException as error:
    handling_failure = True
    for number in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
        signal.signal(number, signal.SIG_IGN)  # a second signal must not skip the rollback
    report('CAS SWITCH STOP at:', step, 'gate=' + failure_gate(error),
           '(no configuration values, DSN or password printed). No data was changed.')
    if services_stopped:
        rollback_to_previous_release(activated)
    else:
        report('Services were not stopped; production unchanged.')
    sys.exit(1)
