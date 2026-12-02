# Preflight production chỉ đọc — 2026-11-04

PO duyệt rõ `ssh python`, chỉ đọc; sửa dữ liệu/restart phải duyệt trước.
Không upload release, backup, migration, config change hoặc service action.

## Quan sát và đánh giá

- Hai unit production active/running, cùng user/cwd/SHA baseline `09610a1`.
- Shared venv đang dùng Python 3.10.12 (đọc `-I -B --version`, không nạp app).
- Kết nối lấy trong bộ nhớ từ tiến trình thật; web/worker cùng database
  production đúng hồ sơ. PostgreSQL 14.24, database khoảng 1122 MB.
- Dấu vết schema 030–033 đều true. Ba queue regulatory/products/stock đều
  queued=0/running=0 ở hai lần đọc. Đây là snapshot, phải kiểm lại sát cutover.
- 85,2 GiB trống; pg_dump/pg_restore đều 14.24. Thư mục backup có 221 file
  metadata, timestamp mới nhất 2026-10-05; **không chứng minh archive hợp lệ
  hoặc dữ liệu phục hồi được**. Chưa tạo backup mới.
- Checkout sạch; shared `.venv` vẫn trỏ cùng runtime được giữ từ release cũ.
  Effective WorkingDirectory cả hai đúng baseline. Drop-in cuối cả hai là
  `zzzzzzzzzzzzz-qto-09610a1.conf`; drop-in CAS mới có thêm một `z`, đứng sau.
  Không in Environment/ExecStart/launcher nội dung hoặc `.env`.
- Aggregate SELECT chỉ đọc: CAS active=4567, CAS inactive=9, name active=1256,
  không có hàng code. Không lấy nội dung quy tắc/sản phẩm/giá/người dùng.
  Đây là số quy tắc, không phải số sản phẩm chịu ảnh hưởng. Theo nghiệp vụ
  đã chốt, 1256 quy tắc tên giữ nguyên nhưng ngừng dùng phân loại ở bản mới.
- Guard nhận diện launcher/cwd/runtime của adapter mới đã được thử chỉ đọc
  trên hai process đang chạy: `READONLY_ENTRYPOINT_GUARDS_PASS`. Probe dùng
  AST loại hoàn toàn khối main mutation của prepare, chỉ nạp định nghĩa và
  gọi `service_info`/đối chiếu thư mục launcher. Không tạo candidate/checkpoint,
  không đọc nội dung launcher hoặc `.env`, không gọi service action.

Preflight nguồn giữ nguyên hash
`6453e9010056aa46ca52567320705d589a2a772b1e23dd90e37d208fea941430`,
đã đối chiếu trước khi chạy. Lượt đếm quy tắc dùng cùng script và cùng kết nối
read-only, bổ sung kiểm database identity rồi đúng một SELECT GROUP BY
`match_field,is_active`; lỗi bổ sung chỉ báo gate cố định.

## Kết luận có giới hạn

Các giá trị hiện trạng đủ để khóa profile release `09610a1 → 168ae95`.
Không dùng marker COMPLETED đơn lẻ để kết luận; đã đối chiếu từng gate.
Chưa thực thi prepare/switch, chưa sửa production. Schema/counts/cấu hình
thật sau deploy phải kiểm lại; local/mock PASS không thay evidence đó.
