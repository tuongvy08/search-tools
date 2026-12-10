# Verification Contract — machine-api-limit-200 (v1)

Yêu cầu (PO 2026-12-10, nguyên văn: "Nâng lên 200"): nâng số sản phẩm tối đa mỗi lần tra `GET /machine/v1/products` của **thẻ nội bộ** từ 50 lên 200. Không đổi `/products/batch`, không đổi trần 10.000 của batch, không đổi thẻ khách, không đổi Nginx.

Mức HIGH (cổng trả giá qua Internet, sẽ lên production sau khi PO duyệt riêng). Gốc so sánh: `a897472` (bản đang chạy).

## Claim V1 — Thẻ nội bộ lấy được tới 200 sản phẩm

`limit` từ 51 đến 200 được trả đúng số đó; lớn hơn 200 bị kẹp về 200 (không báo lỗi, như cách kẹp hiện có); `more` đúng.

Oracle: dữ liệu có ≥ 205 sản phẩm cùng khớp: `limit=200`, `201`, `1000000` → `count` = 200, `more` = true; `limit=51` → 51. Dữ liệu có đúng 200 sản phẩm khớp → `count` = 200, `more` = false. Kết quả `limit=50` là đúng 50 phần tử đầu của `limit=200` (cùng thứ tự, cùng nội dung).

Test type: integration.

Failure case cần thử: 201 sản phẩm khớp; `limit=201`; số rất lớn; sản phẩm có tồn kho, pháp chế, giá hỏng nằm ở vị trí > 50.

## Claim V2 — Mặc định và `limit` ≤ 50 không đổi

Không gửi `limit` vẫn trả tối đa 20; mọi `limit` từ 1 đến 50 cho phản hồi y hệt bản `a897472` trên cùng dữ liệu. `limit` sai (`0`, `-1`, `abc`, `1.5`, lặp tham số) vẫn 400; `limit` rỗng vẫn như không gửi.

Oracle: so JSON của bản mới với bản `a897472` cho cùng truy vấn: giống hệt.

Test type: integration.

Failure case cần thử: từ khóa khớp theo tên, mã, CAS; chất > 50 sản phẩm.

## Claim V3 — Thẻ khách không đổi

Thẻ khách: mặc định 10, trần 10 kể cả khi gửi `limit=200`; không có khóa giá/ghi chú; chỉ thấy hãng của team.

Oracle: `limit=200` → `count` ≤ 10; phản hồi y hệt bản `a897472`; tài liệu `openapi.json` công khai y hệt bản `a897472`.

Test type: integration.

Failure case cần thử: thẻ khách gửi `limit=200`, `limit=1000`, kèm tham số lạ (`profile=internal`).

## Claim V4 — `/products/batch` không đổi

Thẻ nội bộ: `max_per_item` mặc định 20, trần 50; thẻ khách trần 10; tổng > 10.000 vẫn 400 `too_many_results`. `/stock`, `/compliance` không đổi.

Oracle: `max_per_item=200` → phản hồi ghi `max_per_item` = 50 và mỗi mục ≤ 50; phản hồi y hệt bản `a897472`.

Test type: integration.

Failure case cần thử: `max_per_item` 200 và 999.

## Claim V5 — 200 sản phẩm vẫn nằm trong giới hạn vận hành

Trên staging (dữ liệu ≈ 1,26 triệu sản phẩm, CPU dịch vụ 50%), `limit=200` cho các chất nặng `64-17-5`, `7647-01-0`, `67-56-1` trả 200 OK kèm pháp chế + tồn kho, thời gian < 3 giây, không đổi cấu hình dịch vụ/Nginx.

Oracle: mã HTTP, thời gian đo được, số sản phẩm; `journalctl` không có lỗi.

Test type: smoke trên staging.

## Ngoài phạm vi

- Thứ tự quy cách theo chữ, lọc theo hãng, trang tiếp theo.
- Phía bot n8n (đổi `limit`, câu ghi chú).
- Hành vi đã có từ trước: khi tổng số lô tồn kho cùng CAS của cả trang vượt 5.000, gợi ý `same_cas` có thể khác theo số sản phẩm trên trang (xem hợp đồng batch v2). Trang lớn hơn không làm đổi quy tắc này; production hiện có dưới 1.000 lô.
- Chậm của từ khóa rất ngắn như `N/A` (như nhau ở 50 và 200).

---

## Thay đổi hợp đồng

Không tự sửa file này sau khi implement đã bắt đầu để làm test dễ pass hơn. Cần thay đổi claim hoặc oracle: ghi lý do vào log dưới đây, xin phê duyệt, tăng version, chạy lại toàn bộ.

### Change request log

<để trống>
