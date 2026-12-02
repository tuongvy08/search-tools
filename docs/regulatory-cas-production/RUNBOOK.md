# Release CAS-only — target 168ae95

**Đã chạy thành công ngày 2026-11-04 sau PO “Đồng ý bắt đầu”.**
[Kết quả production](PRODUCTION_RELEASE_2026-11-04.md). Các bước bên dưới
lưu trình tự đã dùng, không phải quyền chạy lại; baseline hiện đã thay đổi.
Đích duy nhất: `ssh python` (production). Các lệnh chạy tại repository trên Mac.
BASE `09610a19931a1b862dd4f8b7020c170efbab65f5` → TARGET
`168ae957b3ad08fb18692018e7e0235a96281723`. Không migration, dependency install,
backup/restore DB hay cleanup. Dữ liệu nghiệp vụ giữ nguyên; rollback chỉ code.

## Artifact phải khớp trước khi chạy

- Bundle `/private/tmp/search-tools-cas-production-168ae95/search-tools-cas-09610a1-to-168ae95.bundle`:
  SHA256 `932d29be7f80172687b658fed7d912a9273b34fc169f58e92565736a7ed4fce8`;
  head `168ae95... refs/remotes/origin/main` (không phải refs/heads/main).
- `ops/regulatory-cas-production/prepare_cas_release.py`:
  `683e4bd21d6c97497c3965d671766e58c406e201d2c991380f20f37bb662ca75`.
- `ops/regulatory-cas-production/switch_cas_release.py`:
  `eb2e27dc27b195688e03b577d35d35aded2b92a31bfaa7eb46c35926b4358b62`.
- Preflight `/private/tmp/search-tools-cas-production-168ae95/preflight_readonly.py`:
  `6453e9010056aa46ca52567320705d589a2a772b1e23dd90e37d208fea941430`.

## Trình tự có điểm dừng

1. PO báo nhân viên, tạm ngừng thao tác/import khi bước chuyển bắt đầu.
   Kiểm Git status và hash bốn artifact trên Mac. Sai hash thì dừng.
2. Kiểm lại chỉ đọc sát giờ phát hành:
   `ssh python 'sudo -n python3 -u - search-tools-pg.service search-tools-import-worker.service /var/backups/search-tools-production' < /private/tmp/search-tools-cas-production-168ae95/preflight_readonly.py`.
   Cả hai active, cùng baseline `09610a1` và DB production, schema030–033 đủ,
   ba queue đều0; marker COMPLETED không thay kiểm từng giá trị.
3. **Ghi file, chưa đổi service:**
   `scp /private/tmp/search-tools-cas-production-168ae95/search-tools-cas-09610a1-to-168ae95.bundle python:/tmp/`.
   Đọc `ssh python 'sha256sum /tmp/search-tools-cas-09610a1-to-168ae95.bundle'`.
   Hash phải khớp bundle bên trên trước khi chạy tiếp.
4. **Prepare, chưa restart:**
   `ssh python 'sudo -n python3 -u - --production' < ops/regulatory-cas-production/prepare_cas_release.py`.
   Mong đợi PREPARE complete; candidate bất biến mới `...-168ae95-clean`,
   checkpoint `/var/backups/search-tools-production/cas-release-168ae95/prepared.json`.
   Có lỗi/đích đã tồn tại → dừng, không chạy lại hoặc xóa tự động.
5. **Có gián đoạn, cần PO duyệt:**
   `ssh python 'sudo -n python3 -u - --production' < ops/regulatory-cas-production/switch_cas_release.py`.
   Dừng worker rồi web, cài đúng hai drop-in `zzzzzzzzzzzzzz-cas-168ae95.conf`,
   start cả hai, kiểm login/asset/schema/counts/ổn định. Mong đợi
   `PRODUCTION CAS SWITCH PASS`; không coi đó là nghiệm thu browser.
6. Chạy lại lệnh preflight bước2: cả hai phải là TARGET/cùng DB/schema/queues.
   Đăng nhập browser kiểm menu/form, CAS629-14-1, CAS đối chứng và ưu tiên hãng;
   không thay dữ liệu thật chỉ để test. Ghi evidence trước khi báo hoàn tất.

## Khi có lỗi

Switch tự dừng hai unit và gỡ **chỉ** drop-in mới đúng nội dung để chạy lại
baseline. `ROLLBACK DONE` chỉ code cũ đã chạy lại; bug CAS cũ cũng quay lại.
`ROLLBACK_UNCONFIRMED` → dừng, không retry, điều tra trước thao tác tiếp.
Không restore database. Quay lại sau khi đã báo PASS là quyết định riêng,
không tự rollback sau cửa sổ khi nhân viên đã dùng lại.

## Giới hạn

Read-only preflight và mock riêng lẻ không chứng minh cutover thành công;
lần thực thi thật và browser hậu kiểm đã được ghi trong hồ sơ release.
Số lượng hàng không phải checksum dữ liệu. Không tạo backup DB mới cho release
chỉ-code này; database không bị thao tác ghi bởi scripts. Cleanup nhãn là bước
khác cần backup/dry-run/kiểm tham chiếu/phê duyệt riêng trước apply.
