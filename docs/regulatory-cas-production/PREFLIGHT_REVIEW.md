# Review độc lập preflight chỉ đọc — 2026-11-04

Claude phiên sạch, Read-only. Chỉ đọc source `preflight_readonly.py`, không chạy script/network/SSH/credential. Artifact SHA256 `6453e9010056aa46ca52567320705d589a2a772b1e23dd90e37d208fea941430`. Không có finding chặn. Báo cáo nguyên văn:

**No blocking findings.** I only read `preflight_readonly.py`. I didn't run it or touch anything else.

**What I checked**
- **Subprocess arguments:** All argument lists are fixed and passed without a shell. They run `systemctl show`, `git rev-parse HEAD`, `psql`, and `pg_dump --version` / `pg_restore --version`. The only interpolated value is the `table` name in the job queries, and it comes from a hardcoded tuple.
- **Credentials:** The DSN is read from `/proc/<pid>/environ` and kept in memory. `.env` is never read, and the DSN is never printed. The password goes to `psql` through `PGPASSWORD` in the environment, not in argv.
- **Child environment:** `psql` gets a minimal environment (`PATH`, `PG*`) and `-X`, so `~/.psqlrc` is skipped. Only `sslmode`, `sslrootcert`, `connect_timeout` and `target_session_attrs` are accepted from the URI. Any other option aborts the run.
- **SQL:** Every statement is a fixed `SELECT`. It reads `pg_database_size`, `information_schema`, `pg_constraint`, `pg_trigger`, `to_regclass`, and `count(*)` on the job tables. `PGOPTIONS` sets `default_transaction_read_only=on` and `statement_timeout=10000`. No DDL, DML, locks or functions with side effects are used.
- **Exception redaction:** `psql` and `git` stderr go to `DEVNULL`. `run()` raises a generic message, and the outer handler prints only the step name. No traceback or DSN is shown. The one exception is the argv unpack on line 12, which sits outside the `try`. It can only show a `ValueError` about argument count, with no secret.
- **Limits:** Subprocess calls time out after 20 seconds, and SQL times out after 10 seconds. The backup walk stops descending at depth 2 and doesn't follow symlinks.

**Non-blocking issues**
1. **Misleading success marker (most important).** `READ-ONLY PREFLIGHT COMPLETED; no backup/migration/deploy executed` prints whenever the script finishes. That doesn't mean the gates are healthy.
   - Unchecked: `ActiveState` isn't required to be `active`, and only a nonzero `MainPID` is.
   - Unchecked: `commit=UNKNOWN` is tolerated, and web and worker commits aren't compared.
   - Unchecked: migration footprints can be `f`, and queued or running jobs can be nonzero.
   - Unchecked: a missing backup directory, zero backup files, a stale `latest_file_mtime`, or low free disk doesn't fail the run.
   - Unchecked: the `pg_dump` version isn't compared to the server version.

   A reader or wrapper must evaluate the printed values separately. I'd rename the marker to something like `REPORT COMPLETE (gates not evaluated)`.
2. **Read-only is a session default, not a guarantee.** `default_transaction_read_only=on` could be overridden by SQL, but the queries here are fixed. Nothing verifies that the DB role is least-privilege. A pooler such as pgbouncer may reject the `options` startup parameter, which would fail the run without any side effect.
3. **Unbounded backup file count.** The backup walk has no file-count or time cap. The 20-second timeout doesn't cover it, so a huge or slow (e.g. NFS) directory could stall it. `count(*)` on the job tables is bounded only by `statement_timeout`.
4. **Git run as root in a service-owned directory.** `-c safe.directory=<cwd>` bypasses git's ownership check. `rev-parse HEAD` is low risk, and repo-local config is not normally executed by it, but it's a mild trust assumption.
5. **Minor.** The database name and the service's `user=`, `pid=` and `cwd=` are printed. They're metadata, not secrets, but the output may still be sensitive.

**Limitations:** This is a static review. I didn't verify the `psql`, `git` or `systemd` versions, the real DSN format, or the DB role's privileges. A DSN with `host=` or other options in its query string will stop the run, which is fail-closed.


## Cách sử dụng evidence

Review tĩnh không chứng minh hiện trạng production. Agent phải đánh giá từng giá trị/gate, không dùng marker COMPLETED làm PASS. Backup walk không có deadline toàn cục: giám sát tiến trình, nếu không có tiến triển phải dừng kiểm tra chỉ đọc và điều tra, không tự triển khai. Metadata output giữ trong phạm vi được PO duyệt, không đưa secret hoặc dữ liệu nghiệp vụ vào hồ sơ public. Không sửa artifact trong lượt này; bản review và bản dự kiến chạy phải trùng hash.
