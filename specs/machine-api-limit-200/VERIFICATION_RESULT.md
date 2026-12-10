# Verification Result — machine-api-limit-200

Verifier độc lập, 2026-12-10. Hợp đồng: [VERIFICATION](VERIFICATION.md) v1. Gốc so sánh: `a897472` (trùng `origin/main`). Bản được thử: `machine_api.py` chưa commit, sha256 `715c208e5231a1cfa18f07537e37fb817b88609074d93002bdb44e01c53fd34b`.

Test của verifier: [tests/independent/test_machine_api_limit200_independent.py](../../tests/independent/test_machine_api_limit200_independent.py) — **15/15 đạt** (database tạm; chạy bản mới và bản `a897472` trên cùng dữ liệu rồi so từng byte). So cây cú pháp hai bản `machine_api.py`: khác đúng một câu lệnh, `INTERNAL_MAX_LIMIT = 50` → `200`.

Bộ có sẵn: `tests/test_machine_api*.py` 108/108 đạt. `tests/independent/test_machine_api*.py` (chưa gồm file mới) 288/289 đạt; 1 ca không đạt do test cũ, xem "Ngoài các claim".

## Claim V1

Test thực hiện: lớp `V1_InternalUpTo200` — 260 sản phẩm khớp (theo tên, mã, CAS), thêm ba bộ đúng 200 / 201 / 205 sản phẩm; mọi `limit` từ 1 đến 200.
Kết quả: PASS
Evidence: mỗi `limit` 1..200 trả đúng số đó, `more=true`, và là đúng đoạn đầu của trang 200 (cùng thứ tự, cùng nội dung); 200 mã không trùng. Bộ 200: `count=200, more=false`; bộ 201 và 205: `count=200, more=true`. Từ vị trí 51 đến 200: có cả `OK`, `INVALID_PRICE_DATA`, `NO_PRICE_DATA`, thiếu tỷ giá (`unit_price_vnd=null`), pháp chế `RULE`; số lượng tồn và `lots_total` khớp truy vấn SQL trực tiếp ở cả 150 sản phẩm; JSON không chứa `NaN`/`Infinity`.
Negative case đã thử: `limit` = 201, 205, 260, 500, 1000000, `000201`, chuỗi 100, 4000 và 5000 chữ số → đều 200 sản phẩm, không lỗi; giá `nan`/`inf`/`1e308`, size NULL, lô hết hạn nằm sau vị trí 50.
Residual risk: chưa đo dung lượng phản hồi xấu nhất (200 sản phẩm × tối đa 200 lô mỗi sản phẩm) và chưa đo thời gian (thuộc V5). Trường hợp trên 5.000 lô cùng CAS đã được hợp đồng đưa ra ngoài phạm vi, không thử.

## Claim V2

Test thực hiện: lớp `V2_UpTo50Unchanged` — 7 từ khóa (tên, mã, mã chính xác, CAS, không có kết quả), không `limit`, `limit` rỗng, và mọi `limit` 1..50.
Kết quả: PASS
Evidence: mã HTTP và thân phản hồi giống từng byte bản `a897472`; mặc định và `limit` rỗng trả 20.
Negative case đã thử: `0`, `00`, `-1`, `abc`, `1.5`, `+5`, có khoảng trắng trước/sau, `1e2`, `²`, chữ số Ả Rập, lặp tham số → đều 400 và giống bản gốc. Đối chứng: chuỗi 5000 chữ số cho bản gốc 50, bản mới 200 (đúng là trần mới, 50 phần tử đầu trùng nhau).
Residual risk: dữ liệu tạm, không phải bản sao production.

## Claim V3

Test thực hiện: lớp `V3_CustomerUnchanged` — 4 từ khóa × (không `limit`, 10, 11, 50, 200, 1000, `200&profile=internal`).
Kết quả: PASS
Evidence: luôn 10 sản phẩm, chỉ hãng ALPHA/BETA của team, giống từng byte bản gốc; không có khóa giá/ghi chú/lô và không có chuỗi ghi chú. `openapi.json` giống từng byte.
Negative case đã thử: `limit=200`, `limit=1000`, tham số lạ `profile=internal`.
Residual risk: không có thêm ngoài hạn chế dữ liệu tạm.

## Claim V4

Test thực hiện: lớp `V4_BatchStockComplianceUnchanged` — `/products/batch` với `max_per_item` không gửi, 1, 20, 49, 50, 51, 200, 999, 10^12, 0, -1, `"200"`, 1.5, true, cho cả thẻ nội bộ và thẻ khách; `/stock`, `/compliance`.
Kết quả: PASS
Evidence: mọi phản hồi (kể cả lỗi 400) giống từng byte bản gốc; `max_per_item=200/999` ghi 50 (thẻ khách 10), mỗi mục không quá trần. 200 mục × 50 = đúng 10.000 → 200 OK; 201 mục → 400 `too_many_results`. Thêm: ca so cũ/mới `B1_OldVsNew` có sẵn, đặt mốc gốc `e1d6f9c` lúc chạy (không sửa file), 399 lượt GET, khác = 0.
Negative case đã thử: `max_per_item` 200, 999, 10^12; vượt trần tổng đúng một mục; `/stock?limit=200`.
Residual risk: không có thêm ngoài hạn chế dữ liệu tạm.

## Claim V5

Test thực hiện: không chạy (smoke staging không thuộc lượt này; verifier không được SSH).
Kết quả: NOT RUN
Evidence: không có số đo. Đã thử đo chỉ-đọc trên `products_local` nhưng schema local cũ (thiếu cột `manual_compliance_status_id`, trả 503) nên không đo được; không sửa database.
Negative case đã thử: không.
Residual risk: **toàn bộ claim chưa được chứng minh** — thời gian < 3 giây cho `64-17-5`, `7647-01-0`, `67-56-1` với `limit=200` ở CPU 50% và giới hạn 3 giây mỗi truy vấn; nhật ký không lỗi.

## V5 — smoke staging (do agent triển khai chạy, không phải verifier)

Kết quả: PASS. Mã commit `2f5fbcf` (`machine_api.py` sha256 `715c208e…`), sao lưu bản cũ `4b44868f…` ở `/root/machine-limit200/` trên staging; chỉ khởi động lại `search-tools-machine-api`. Dịch vụ `active`; qua Nginx + TLS: `/health` 200, không thẻ 401, `/login` 200; journald 5 phút không có `ERROR`/`Traceback`. So bản cũ với bản mới bằng hai gunicorn tạm (127.0.0.1:8111/8112, CPU 50%, đúng role DB của dịch vụ, thẻ ngẫu nhiên chỉ có hiệu lực với hai tiến trình đó, đã dọn): **76/76 đạt**. `limit=200`: `64-17-5` 200 sản phẩm 170 ms 216 KB (50: 131 ms 54 KB); `7647-01-0` 200, 93 ms 206 KB; `67-56-1` 196, 133 ms 204 KB; `877-24-7` 63, 75 ms; `ethanol` 200, 448 ms. Mặc định, `limit` ≤ 50, thẻ khách, batch, `/stock`, `/compliance`, `openapi.json` y hệt bản cũ; `201`/`1000000` kẹp về 200. Chưa gọi bằng thẻ qua đúng dịch vụ + Nginx đang chạy (không cấp thẻ mới), chưa chạy qua n8n.

## Ngoài các claim

1. **Test cũ không đạt (không do thay đổi này):** `test_machine_api_batch_independent.B1_OldVsNew` khẳng định `origin/main` chưa có `products/batch`, nhưng `origin/main` = `a897472` đã có (merge PR #43). Ca này dừng trước khi so sánh. File test không bị diff này sửa. Phân loại: VERIFICATION_CONTRACT_PROBLEM (mốc so sánh của test đã lỗi thời).
2. **Yêu cầu "các dòng tài liệu cho khớp" còn sót một dòng:** `docs/machine-api/INTERNAL_PRICE.md` dòng 24 vẫn ghi "Thẻ nội bộ được trả tới 50 kết quả (mặc định 20)". Đây là tài liệu kế hoạch ngày 2026-11-21, yêu cầu không nói có sửa tài liệu lịch sử hay không. Phân loại: SPEC_AMBIGUOUS.
3. `docs/machine-api/OPERATIONS.md` được thêm mục 9 trong lúc verifier đang chạy (lúc đầu hai tài liệu trỏ tới mục 9 chưa tồn tại; nay đã có). Hai sha256 ghi trong mục đó khớp file đo được; các lệnh production trong mục đó chưa được verifier chạy hay duyệt.
4. Test độc lập `test_limits_caps_and_defaults` đã được sửa theo trần mới; bộ dữ liệu của nó không quá 200 nên không còn chạm trần nội bộ. Trần 200 hiện được phủ bởi test nhà phát triển và file test mới của verifier.

## Task status

attempt: 0 repair / max_auto_repairs: 2  (lượt verifier đầu: V1–V4 PASS)
same_claim_repeat_fail: none
next_action: HUMAN_REVIEW
