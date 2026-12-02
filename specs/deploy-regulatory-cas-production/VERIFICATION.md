# Verification v1 — prepare/switch production CAS-only

PO yêu cầu chuẩn bị triển khai sau nghiệm thu staging và merge #41. Đã duyệt
kiểm tra chỉ đọc production; chưa duyệt chạy prepare/switch, restart, hoặc
sửa dữ liệu. Phạm vi kiểm chứng này: script local/mock, không SSH.
Hợp đồng lập trước tạo adapter release.

## Q1 — Khóa đúng release

BASE=`09610a19931a1b862dd4f8b7020c170efbab65f5`,
TARGET=`168ae957b3ad08fb18692018e7e0235a96281723`, LIVE kết thúc
`20261005T101557Z-09610a1-clean`, checkpoint `cas-release-168ae95`.
Chỉ chấp nhận `--production`; web=search-tools-pg.service, worker=search-tools-import-worker.service.
Drop-in mới `zzzzzzzzzzzzzz-cas-168ae95.conf` phải đứng sau mọi drop-in cũ,
gồm `zzzzzzzzzzzzz-qto-09610a1.conf`.
Oracle: AST/profile + mock; thiếu cờ/sai profile/đã có drop-in lớn hơn phải dừng.

## Q2 — Prepare bất biến

Clone baseline sang release mới, fetch bundle ref `refs/remotes/origin/main`
đúng TARGET, checkout detached; baseline không bị đổi. Giữ shared venv,
owner/mode, copy launcher chỉ thay đường dẫn và kiểm manifest; stage đúng
hai drop-in. Không dừng dịch vụ/ghi systemd thật/DB.
Requirements và sql/ phải không đổi. Candidate phải đủ file resolver,
manual/import/admin/static/template liên quan. Oracle: local Git/bundle thật
và mock process; negative sai head, thiếu file, migrations đổi, checkpoint
đã có, baseline bẩn. Hash bundle phải đối chiếu thủ công trước prepare theo runbook;
script tự xác minh bundle/head/fetched SHA, không tuyên bố tự khóa hash bytes.

## Q3 — Chuyển đồng bộ, không ghi dữ liệu

Trước stop: đúng baseline/candidate sạch, web/worker cùng DB, schema033 đủ,
queue rỗng, login200; sau đó worker stop → web stop → hai drop-in mới →
reload → kiểm effective config → start cả hai. Giữ nguồn config, không đọc .env,
không migration/cleanup/backup/SQL ghi. Oracle: mock trace/SQL inspect.
Negative: queue phát sinh sau stop worker, DB mismatch, sai staged config,
effective WorkingDirectory sai hoặc nguồn cấu hình đổi → dừng/rollback.

## Q4 — Hậu kiểm đúng code

Login200, static/regulatory_manual.js bằng blob TARGET, hai process ổn định
5 giây và PID/cwd/version/DB đúng; schema và số lượng bảng nghiệp vụ không
đổi qua cửa sổ stop/start. Oracle: HTTP/process/DB mock; negative asset cũ,
HTTP lỗi, process chết, count đổi. Không dùng hash quote_to_order.js không đổi
để chứng minh release này. Counts không phải checksum đầy đủ dữ liệu.

## Q5 — Quay lại code cũ khi lỗi

Lỗi sau khi bắt đầu dừng service → dừng cả hai, chỉ gỡ đúng drop-in mới do
lượt chạy cài và có nội dung khớp, reload, xác nhận baseline rồi start lại.
Không xóa drop-in cũ, không restore DB. Nếu không chứng minh được quay lại,
báo ROLLBACK_UNCONFIRMED, không tự retry. Oracle: fault injection cho partial
install/start/signal; negative drop-in bị sửa phải không xóa bừa.

## Q6 — Secret và quyền thực thi

Không in secret/DSN/launcher context, không đọc .env; lỗi chỉ tên gate cố định.
Runbook phân biệt script local đã kiểm với production chưa chạy, chỉ alias
ssh python, nêu gián đoạn/ngưỡng dừng/rollback cần nằm trong phê duyệt.
Oracle: inspect + inject exception chứa credential giả; negative thiếu quyền
hay alias sai không được vượt gate. Không chạy scripts bằng quyền thật trong test.

## Ngoài phạm vi

Không SSH ở verifier; không mutation production, không migration/cleanup.
Nghiệp vụ CAS đã qua verifier riêng và staging PO nghiệm thu; không chạy lại
toàn bộ suite ứng dụng nếu adapter không đổi ứng dụng. Backup DB mới không
bắt buộc cho release chỉ-code này; phải có backup và duyệt riêng nếu dọn dữ liệu.
Mock PASS không thay hậu kiểm production sau khi PO duyệt chạy.

## Change request log

Không có.
