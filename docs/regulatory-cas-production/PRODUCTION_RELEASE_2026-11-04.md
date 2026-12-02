# Production CAS-only — kết quả 2026-11-04

**Chuyển bản và kiểm chứng production PASS.** PO đã duyệt “Đồng ý bắt đầu”
cho upload/prepare, chuyển và restart web/worker, hậu kiểm, tự quay lại code
cũ nếu cutover lỗi. Không có quyền migration, sửa dữ liệu, dọn nhãn hay restore DB.
PO đã nghiệm thu local/staging trước đó; chưa ghi nhận PO tự nghiệm thu sau
production. Hồ sơ và adapter phase này còn local, chưa commit/push.

## Phiên bản và thực thi

- PR #41 đã merge; target `168ae957b3ad08fb18692018e7e0235a96281723`.
- Baseline `09610a19931a1b862dd4f8b7020c170efbab65f5`.
- Release mới `/opt/search-tools-pg-release-20261104T101227Z-168ae95-clean`
  (prepare lúc 17:12:27 Việt Nam).
- Cả hai unit dùng drop-in `zzzzzzzzzzzzzz-cas-168ae95.conf`; giữ release,
  launcher và drop-in cũ. Shared `.venv` được giữ nguyên.
- Checkpoint `/var/backups/search-tools-production/cas-release-168ae95/prepared.json`.
- Bốn hash trong [RUNBOOK](RUNBOOK.md) đã khớp trước chạy; bundle upload qua
  `scp` tới alias `python`, hash remote khớp. Không sửa script sau verifier.
- Prepare exit0: candidate đúng target, requirements/SQL không đổi, launcher
  chỉ đổi sáu dòng đường dẫn; không stop service tại bước prepare.
- Switch exit0: dừng worker, kiểm queue0, dừng web, đổi release, start cả hai;
  `PRODUCTION CAS SWITCH PASS`, login200, static hash khớp, counts giữ nguyên.
  Không xảy ra rollback, không thử rollback trên production.

## Hậu kiểm server

- Web active PID `1838887`, worker active PID `1838888`; cùng cwd/SHA target
  và cùng database đã xác minh trước chuyển.
- Schema footprint 030–033 đủ; ba hàng đợi queued/running đều0.
- Counts trước/sau: products `1107597`, stock `51646`, rules `5832`,
  inactive rules `9`, statuses `9`. Đây là số lượng, không phải checksum
  toàn bộ dữ liệu hoặc bằng chứng diff schema đầy đủ.
- HTTPS công khai `/login`: HTTP200, TLS verify0.
- `/static/regulatory_manual.js` SHA256:
  `e2c9ae67fff5f9cddfd81062a2b7ad1bbb2360754bacb70830a59f1685fff161`.
- Không migration, cài dependency, cleanup hay ghi dữ liệu nghiệp vụ bằng
  script triển khai. Không tạo backup DB mới. Bốn file metadata mới trong
  thư mục checkpoint không phải backup database.

## Browser production đã đăng nhập

Không bấm lưu quy tắc, đổi hãng hoặc sửa sản phẩm thật để kiểm thử.

1. Form thêm quy tắc: loại đối chiếu chỉ CAS; bảy tình trạng hợp lệ;
   `1563-66-2` và `944-22-9` không còn trong lựa chọn. Hai bản ghi nhãn vẫn
   còn trong DB, chưa xóa.
2. Menu Quản trị có trạng thái active, Quy tắc quản lý có aria-current=page,
   biểu tượng tải đúng; Escape đóng dropdown.
3. Preview CAS `６２９-１４-１` bị từ chối, hướng dẫn dùng chữ số `0-9` và dấu
   `-`, ví dụ `64-17-5`. Không lưu dữ liệu.
4. Search `629-14-1`: **13 hàng**, gồm **6 CATO**; tất cả CAS đúng, tình trạng
   và ghi chú quản lý trống. Không còn cảnh báo khớp tên Diethyl ether.
5. Đối chứng `60-29-7`: **69 hàng CAS chính xác** vẫn hiện “Hoá chất kiểm
   soát đặc biệt” và có ghi chú. Bảy kết quả CAS khác chứa cùng chuỗi
   (`18960-29-7`:1, `5460-29-7`:5, `92960-29-7`:1) không nhận cảnh báo đó.

Ảnh form/validation lưu local tại
`/private/tmp/search-tools-production-cas-validation.jpg`; không đưa ảnh
phiên quản trị/dữ liệu thật lên repository public.

Quy tắc gán riêng của hãng ưu tiên đã được kiểm chứng bằng tests độc lập
và bảy ca bảng tạm rollback trên staging. Không thay cài đặt hãng production
để lặp lại các ca đó. Không thử giao dịch ghi/xuất báo giá thật ở lượt này.

## Giới hạn và việc còn lại

- Application: 211 test + hai DOM script và review độc lập đã PASS trước
  phát hành. Adapter: 30 developer + 46 independent test, lượt review riêng
  chạy lại 76 tests và ca lỗi schema sau start; không finding chặn.
- Không đo downtime chính xác, không làm thử tải. Hậu kiểm thành công không
  thay cho xác nhận nghiệp vụ của PO trên dữ liệu đang sử dụng.
- Tự động chỉ CAS; 1256 quy tắc tên chung được giữ nguyên nhưng không còn
  tham gia đối chiếu, theo quyết định PO. Gán riêng chỉ thắng khi hãng ưu tiên.
- Cửa sổ cutover đã kết thúc thành công. Rollback/restart khác cần phê duyệt
  mới; không dùng lại script release này như lệnh triển khai lặp được.
- Cleanup hai nhãn sai là việc riêng: cần chuẩn bị backup/dry-run/kiểm
  tham chiếu/timeout và PO duyệt trước apply. Không còn blocker của bản sửa
  giao diện và CAS trong phạm vi kiểm chứng trên.
