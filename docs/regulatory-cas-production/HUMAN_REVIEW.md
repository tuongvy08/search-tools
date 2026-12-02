# Đề nghị phê duyệt phát hành CAS-only — 2026-11-04

PR #41 đã merge, staging đã được PO nghiệm thu. Target `168ae95`, baseline
production trước chuyển `09610a1`. PO đã duyệt “Đồng ý bắt đầu”; upload,
prepare, switch/restart và hậu kiểm đã PASS. Không sửa DB. Xem
[kết quả production](PRODUCTION_RELEASE_2026-11-04.md).

## Phạm vi đề nghị

Cho gửi gói đã khóa hash lên production, tạo release mới cạnh bản cũ, chuyển
web và worker cùng bản, restart và hậu kiểm. Có gián đoạn trong lúc chuyển;
PO thông báo nhân viên tạm ngừng sử dụng trước khi bắt đầu. Cho tự quay lại
code baseline nếu bước chuyển lỗi; không tự thử đi thử lại nếu quay lại không
xác nhận được. Không migration, dependency install, sửa quy tắc/sản phẩm,
xóa nhãn hay restore database. Không cam kết thời lượng tối đa chưa đo thật.

## Claim → test → kết quả → kiểm chứng độc lập → giới hạn

1. **Đúng bản đã nghiệm thu:** khóa BASE/TARGET/profile/hash; test cờ sai và
   drop-in trùng/lớn hơn PASS, verifier Q1 PASS. Nếu cấu hình bị người khác
   đổi sau lần đọc thì guard dừng; một số guard có thể dừng sau khi service
   đã tắt, dẫn tới gián đoạn rồi rollback.
2. **Chuẩn bị không đổi bản đang chạy:** Git/bundle thật trong fixture;
   sai head, thiếu file, baseline bẩn, requirements/schema SQL đổi đều bị
   chặn. Verifier Q2 PASS. Filesystem/quyền thật chỉ được xác nhận khi prepare;
   phải đối chiếu hash bundle thủ công đúng runbook, không bỏ qua.
3. **Web/worker chuyển cùng bản, dữ liệu giữ nguyên:** mock trace thứ tự,
   queue mới phát sinh, DB mismatch, cấu hình đổi; Q3 PASS. Preflight thật
   active/cùng DB/schema đủ/queue0; vẫn phải kiểm lại ngay trước chuyển.
4. **Hậu kiểm phân biệt bản cũ/mới:** hash static regulatory_manual.js,
   login/status, schema footprint/counts/PID; Q4 PASS, asset cũ/HTTP lỗi/
   process chết/schema thiếu/count đổi đều chặn hoặc rollback. Đây không
   phải diff schema hoặc checksum dữ liệu đầy đủ; cần browser sau deploy.
5. **Có đường quay lại code:** fault injection partial install, tín hiệu,
   start lỗi, drop-in bị sửa; Q5 PASS. Chỉ gỡ file do lượt này tạo và đúng
   nội dung, giữ drop-in cũ. ROLLBACK_UNCONFIRMED cần điều tra, không tự retry;
   quay lại code cũng làm hành vi phân loại cũ quay lại.
6. **Không lộ secret, không vượt quyền:** exception/launcher với secret giả,
   thiếu quyền, runbook alias/hashes; Q6 PASS. Không đọc `.env`, không in DSN.
   Dữ liệu thật không được đưa vào test hoặc file báo cáo public.

Tổng: 30 developer + 46 independent test PASS; một lượt review riêng đã chạy
lại cả 76 và bổ sung case schema mất sau start. Không sửa application code,
không sửa adapter sau verifier; không có finding chặn, attempt=0.

## Ảnh hưởng nghiệp vụ và dữ liệu

Production có 4567 CAS active và 1256 name active. Bản mới ngừng dùng cả
1256 quy tắc tên chung theo quyết định CAS-only đã chốt; giữ chúng để xem
lịch sử. Gán riêng vẫn thắng khi hãng ưu tiên. Thiếu cảnh báo CAS không có
nghĩa hàng được phép nhập khẩu. Preview cũ phải tạo lại.

Hai nhãn CAS sai chưa bị xóa. Dọn là bước riêng cần backup/dry-run/tham chiếu
và phê duyệt. Release chỉ-code không tạo backup DB mới hay ghi database;
metadata backup cũ không được coi là bằng chứng phục hồi được.

## Điểm dừng hiện tại

Cửa sổ phát hành đã kết thúc thành công; chưa ghi nhận PO tự nghiệm thu
sau production. Script và hash trong `RUNBOOK.md`; hồ sơ/script mới đang
local, chưa commit/push. Không mở rộng sang dọn nhãn hoặc chỉnh dữ liệu.
