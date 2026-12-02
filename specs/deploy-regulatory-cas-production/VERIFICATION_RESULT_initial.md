# VERIFICATION_RESULT — prepare/switch production CAS-only (BASE 09610a1 → TARGET 168ae95)

Verifier độc lập, chỉ local/mock. Không SSH, không network, không đọc .env, không chạy script như công cụ thật
(AST-split → exec trong namespace riêng, mock sudo/systemctl/psql/HTTP, thư mục tạm + Git local clone từ `repo.git`).

## Chạy
- Developer tests (`ops/test_cas_release.py`): **30 tests OK**.
- Independent: `python -B -m unittest discover -s tests/independent -p test_cas_release_independent.py -q`
  → **46 tests OK** (file: `tests/independent/test_cas_release_independent.py`).
- Sanity mutation (bản sao tạm, không phải source): bỏ kiểm nội dung drop-in khi rollback và bỏ gate asset hash
  → test độc lập tương ứng FAIL (test_tampered_dropin…, test_old_asset…), nên test có khả năng phát hiện.
- Hash đối chiếu thực tế: bundle `932d29be…fce8`, prepare `683e4bd2…ca75`, switch `eb2e27dc…8b62` khớp RUNBOOK.
  `bundle list-heads` = `168ae957… refs/remotes/origin/main`. Diff BASE..TARGET: không đổi `requirements.txt`, `sql/`.
  Blob `static/regulatory_manual.js` BASE ≠ TARGET (gate asset có sức phân biệt cho release này).

## Kết quả theo claim

### Q1 — Khóa đúng release — **PASS**
- Claim: BASE/TARGET/LIVE/checkpoint/drop-in cố định, chỉ `--production`, drop-in mới đứng sau mọi drop-in cũ.
- Evidence: hằng số cả 2 script khớp hợp đồng; `()`, `--staging`, `--production --x`, `production`, `--production=1` → `PRODUCTION_ONLY`.
  `zzzzzzzzzzzzzz-cas-168ae95.conf` > rme/ui/qto (bytewise). Adversarial: drop-in lớn hơn hoặc trùng tên ở worker.d →
  `PRODUCTION_DROPIN_LAST_UNUSED`, không ghi drop-in nào (kể cả web.d).
- Classification: không fail. Quan sát **SPEC_AMBIGUOUS**: gate thứ tự drop-in chạy trong `activate_production_release`,
  tức SAU khi worker/web đã dừng (gây gián đoạn rồi rollback), `prepare` không kiểm; hợp đồng Q3 không liệt kê gate này
  trong nhóm "trước stop".

### Q2 — Prepare bất biến — **PASS**
- Evidence (Git thật + bundle thật, LIVE = clone BASE + symlink `.venv`): hash toàn bộ cây LIVE và HEAD không đổi;
  candidate detached = TARGET, sạch (`.venv` ẩn qua `info/exclude`), `.venv` trỏ shared venv, mode candidate = mode LIVE,
  launcher chỉ thay đường dẫn (mode 0640 giữ, manifest sha khớp), checkpoint có đúng 2 drop-in + `prepared.json`,
  nội dung drop-in đúng; chỉ lệnh `git` được gọi (không systemctl/psql).
- Negative PASS (đều dừng, LIVE không đổi): LIVE ở commit cha của BASE → `LIVE_BASELINE_COMMIT`; LIVE bẩn (file lạ / sửa file)
  → `LIVE_CHECKOUT_CLEAN`; checkpoint/candidate đã có → `PRODUCTION_CHECKPOINT_UNUSED`/`PREPARE_ARTIFACTS_ABSENT`; TARGET sai
  → `BUNDLE_TARGET_HEAD`; bundle bị cắt → dừng (xem O2); bundle là symlink → từ chối (O_NOFOLLOW); `sql/` đổi →
  `MIGRATIONS_UNCHANGED`; `requirements.txt` đổi → `REQUIREMENTS_UNCHANGED`; thiếu file resolver → `CANDIDATE_FILES_PRESENT`;
  launcher thiếu tham chiếu cũ / có file không-.py → dừng; sudo bị từ chối → `LIVE_COMMIT_READ`, không tạo candidate/checkpoint.
- Quan sát O2: `git bundle verify` chỉ kiểm mức header; bundle cắt cụt qua verify và chỉ dừng ở `CANDIDATE_FETCH_BUNDLE`
  (candidate rỗng còn lại, đúng thiết kế "không tự dọn", chặn chạy lại). Hash bundle vẫn là bước thủ công theo runbook như hợp đồng nêu.

### Q3 — Chuyển đồng bộ, không ghi dữ liệu — **PASS**
- Evidence: trace pass = `stop worker → stop web → reload → start web,worker` (+ kiểm WorkingDirectory sau reload);
  mọi SQL là SELECT/SHOW, session ép `default_transaction_read_only=on`; lệnh ngoài chỉ systemctl/git; drop-in cũ còn nguyên.
- Negative PASS: không root → `ROOT_REQUIRED`, 0 lệnh; DB web≠worker, DB sai tên, schema033 thiếu, login baseline 500 → dừng
  trước khi stop (trace rỗng, "production unchanged"); queue phát sinh sau stop worker → `QUEUE_EMPTY_REGULATORY_IMPORT_JOBS`
  + rollback; staged drop-in sai nội dung → rollback; launcher bị sửa sau prepare → `PRODUCTION_LAUNCHER_HASH` trước stop;
  checkpoint của release khác → `PRODUCTION_CHECKPOINT_MATCH`; effective WorkingDirectory sai → rollback;
  nguồn cấu hình đổi sau stop → `ENVIRONMENT_SOURCE_UNCHANGED`, rollback, chưa reload.
  `environment_source_fingerprint` thật (mock systemctl, file tạm): phát hiện đổi Environment, đổi size/mtime env file,
  drop-in lạ mới; bỏ qua đúng drop-in dự định; **không đọc nội dung env file**.

### Q4 — Hậu kiểm đúng code — **PASS**
- Evidence: asset so với blob `git show TARGET:static/regulatory_manual.js` (không dùng `quote_to_order.js`); 5 giây ổn định;
  counts so với mốc sau stop; schema/DB re-check sau start.
- Negative PASS: asset cũ (blob BASE thật) → `NEW_UI_ASSET_HASH`; login 500 → `NEW_LOGIN_HTTP_200`; process chết sau start →
  rollback; count đổi → `POST_START_BUSINESS_COUNTS`; DSN web mới khác → `NEW_WEB_WORKER_DB_MATCH`. Tất cả rollback về baseline.
- Giới hạn/ambiguity: "schema không đổi" được thực thi bằng sự hiện diện footprint 033 + 3 bảng nền, không phải so sánh schema
  đầy đủ; counts chỉ 5 số (hợp đồng đã nêu không phải checksum). Có thể coi là **SPEC_AMBIGUOUS** về mức "schema không đổi".

### Q5 — Quay lại code cũ — **PASS**
- Negative PASS: cài một phần (drop-in thứ 2 lỗi ghi) → chỉ gỡ drop-in của lượt chạy, reload, baseline chạy lại;
  drop-in bị sửa sau cài → không xóa, `ROLLBACK_UNCONFIRMED gate=ROLLBACK_DROPIN_NOT_OURS`, không `ROLLBACK DONE`,
  không start lại, milestone `rollback_unconfirmed`; SIGTERM trong lúc start (handler thật) → rollback;
  start baseline lỗi trong rollback → chỉ đúng 1 lần thử rollback (không retry); chỉ lệnh systemctl/git (không restore DB);
  drop-in cũ qto không bị xóa; unit không dừng được → không đổi cấu hình dưới unit đang chạy (dev test, đã chạy lại OK).

### Q6 — Secret và quyền thực thi — **PASS** (một ambiguity runbook)
- Evidence: mọi `GateFailure(...)` là literal/biểu thức cố định; exception chứa credential giả trong as_deploy (prepare),
  snapshot/HTTP (switch), launcher chứa secret trên cùng dòng với path → output không chứa secret, gate dạng `UNEXPECTED_<STEP>`;
  không đọc `.env`; runbook: "Chưa chạy", chỉ `ssh python`/`scp … python:`, không IP, có ROLLBACK_UNCONFIRMED/PO.
- **SPEC_AMBIGUOUS**: RUNBOOK nêu cần PO duyệt chuyển bản + restart + tự rollback, nhưng không định lượng thời lượng gián đoạn
  hay ngưỡng dừng số (chỉ điểm dừng theo từng bước); hợp đồng không nêu mức định lượng.
- **VERIFICATION_CONTRACT_PROBLEM**: `preflight_readonly.py` (hash `6453e901…`) không có trong clean export nên không kiểm được;
  đường dẫn trong RUNBOOK (`ops/regulatory-cas-production/…`) khác bố cục export (`ops/…`) — hash script vẫn khớp file được cấp.

## Tổng kết
Không IMPLEMENTATION_FAIL, không REGRESSION_FAIL (diff so với previous chỉ đổi hằng số, bundle ref, gate sql/, danh sách file,
`sys.exit(1)` khi prepare lỗi). Mock PASS không chứng minh cutover production.

## Giới hạn
Mock: `unit()`, `/proc`, `listening_ports`, `stray_worker_count`, cgroup, sudo/ownership thật, systemd thật, psql/PG14 thật,
tính atomic của HTTP thật, hành vi nhiều drop-in thật của systemd không được kiểm; `chown` chạy với uid hiện tại.
Mutation sanity chỉ 2 đột biến. Không xác thực được preflight script. Task status do agent chính cập nhật.
