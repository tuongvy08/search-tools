# Điều tra CAS 1314-84-7 — 2026-11-06

## Kết thúc — PO đã sửa bốn dòng, hậu kiểm PASS

PO tự sửa CAS của bốn sản phẩm qua giao diện. Agent kiểm tra lại chỉ đọc
production và trực tiếp trên Search: cả bốn CAS bằng chính xác giá trị chuẩn,
không còn ký tự thừa; tình trạng đều từ quy tắc tự động, không phải gán tay.

- `13372.25-10MG`, `13372.25-100-ME`, `13372.25-K-ME` (Chiron):
  CAS `209414-08-4`, cả ba hiện **CẤM NHẬP**.
- `CPRM1850-1ml` (CATO): CAS `71-23-8`, hiện **Hoá chất điều kiện**.

Bốn ID kiểm tra: 1106267, 1106268, 1106269, 1876851. Search đã xác nhận
nhãn từng dòng; SQL xác nhận `exact_clean_cas=true` và `source=automatic`
cả bốn. Agent không sửa DB, code hoặc restart/deploy. Đóng phát hiện bốn
dòng thiếu cảnh báo; không triển khai đề xuất sửa Search. Việc kiểm này
chỉ xác nhận bốn dòng đã sửa, không phải một lượt quét lại toàn catalog.

## Lịch sử điều tra trước khi PO sửa dữ liệu

Các trạng thái “chưa sửa/còn mở” bên dưới là lịch sử tại thời điểm phát hiện;
kết quả hậu kiểm phía trên thay thế cho trạng thái hiện hành của bốn dòng.

**PO đã xác nhận kết luận:** Check license hoạt động; catalog không có sản
phẩm CAS `1314-84-7` nên Search không có sản phẩm đúng CAS là bình thường.
Đóng điều tra trường hợp này với kết luận không phải lỗi mất cảnh báo.
Không triển khai đề xuất thay đổi Search bên dưới; đó là đề xuất trước khi
PO xác nhận, chưa được chốt thành yêu cầu. Bốn dòng CAS bẩn là phát hiện
riêng còn mở, chưa sửa dữ liệu hoặc phát hành bản sửa.

Trạng thái: đã tái hiện, xác định nguyên nhân trường hợp PO báo và phát hiện
thêm bốn dòng có khoảng trống cảnh báo thực sự. **Chưa sửa code hoặc dữ liệu,
chưa restart/deploy.** Branch `codex/investigate-cas-search-1314`; mọi thay đổi
chưa commit của phase phát hành trước được giữ nguyên, không gộp vào kết luận.

## Yêu cầu và phương pháp

PO yêu cầu điều tra khẩn cấp vì danh mục quản lý có CAS nhưng Search không
hiện cảnh báo; kiểm phạm vi lặp lại và nguyên nhân. Dùng phiên website PO đã
đăng nhập và quyền kiểm tra production chỉ đọc đã cấp trong cùng chuỗi task.
Không mở rộng sang sửa dữ liệu, restart hoặc deploy.

- Browser: Product Search và Check license, không lưu hay sửa bản ghi.
- SSH alias production: kiểm web/worker cùng release `168ae95`, cùng DB.
  Hash `search.py`, `regulatory.py`, `compliance_resolver.py`, `static/script.js`
  khớp local; truy vấn bằng kết nối có `default_transaction_read_only=on`,
  `statement_timeout=10000`; không đọc `.env`, không xuất giá hoặc khách hàng.
- Chỉ trả số tổng hợp và các CAS cần chẩn đoán. Script kiểm chỉ đọc lưu local
  `/private/tmp/search-tools-incident-1314/audit.py`, `audit_followup.py`,
  `audit_final.py`; không phải công cụ sửa dữ liệu hay pipeline triển khai.
- Reviewer độc lập ngữ cảnh sạch chỉ đọc code, không SSH/DB/sửa file, xác nhận
  cách tìm chứa chuỗi, cách gán tình trạng từng sản phẩm và nhánh stock-only.
  Đây là review điều tra, không phải verifier phê duyệt một bản sửa chưa tồn tại.

## Trường hợp PO báo

- Quy tắc active chính xác `1314-84-7`: 1, nhãn “Hoá chất điều kiện”.
- Sản phẩm có CAS chính xác `1314-84-7`: **0** trên toàn catalog, không phải
  do lọc quyền của một team.
- Sản phẩm có CAS `1311314-84-7`: **1**; tìm chứa chuỗi `1314-84-7` có 1 hàng.
- Browser Search tái hiện đúng hàng CAS dài, tình trạng trống.
- Browser Check license với hai CAS: `1314-84-7` hiện “Hoá chất điều kiện”
  và ghi chú; `1311314-84-7` không có tình trạng. Không suy rằng hai CAS là
  cùng một chất, không đổi CAS của sản phẩm để làm khớp quy tắc.

**Nguyên nhân:** Search dùng `%query%` trên name/code/cas kể cả đầu vào là
CAS hoàn chỉnh (`search.py:4821`, `4879`, `4888`). Resolver xét CAS của từng
hàng, dùng bằng nhau sau `upper(btrim(...))` (`regulatory.py:286–290`).
Giao diện không phân biệt nổi bật “khớp một phần” và không đưa kết quả tra
quản lý của CAS đang nhập lên riêng ngoài bảng sản phẩm. Một danh mục quy
tắc có CAS không đồng nghĩa catalog đang có sản phẩm CAS đó.

Tìm dạng chứa và so CAS bằng nhau đều có trước release 2026-11-04; so code
baseline `09610a1` xác nhận điều này. Bản CAS-only bỏ nhánh tên/mã của
resolver, không đổi Search sang tìm chứa. Không nên sửa bằng cách gán cảnh
báo CAS truy vấn cho mọi hàng có chuỗi giống nhau, vì sẽ tái tạo gán nhầm.

## Phạm vi trên production tại lần kiểm

- 4.553 CAS phân biệt có quy tắc active; 3.199 CAS có sản phẩm khớp chính xác,
  1.354 CAS chưa có sản phẩm khớp chính xác.
- **36.411 sản phẩm** có CAS khớp quy tắc active. Gom 3.245 tổ hợp đầu vào
  resolver tương đương, chạy resolver SQL đúng bản production, so với người
  thắng độc lập tính từ priority/status_id: **0 nhãn trống, 0 winner tự động
  sai**; không có override hay broken-manual trong cohort này. `sum FILTER`
  trả NULL khi không có hàng, được diễn giải là 0, không phải query lỗi.
- 0 quy tắc CAS active mồ côi status; 0 nhãn status rỗng trong nhóm này.
- Khớp một phần CAS chuẩn dạng ASCII: 568 CAS quản lý có thể là phần đuôi
  của CAS sản phẩm khác; 1.553 cặp, 1.551 CAS sản phẩm khác, 3.828 sản phẩm.
  **62 CAS quản lý chỉ có kết quả CAS chứa một phần, không có sản phẩm đúng
  CAS**, giống dạng nhầm của trường hợp PO báo. Đây là phạm vi dễ nhầm UI,
  không phải 3.828 sản phẩm bị thiếu tình trạng của chính chúng.

## Khoảng trống cảnh báo thực sự phát hiện thêm

So khớp chẩn đoán sau bỏ ký tự whitespace tìm được 7 dòng cần xem xét:

- `209414-08-4`: 3 dòng có tab ở ngoài CAS. Quy tắc CAS chuẩn “CẤM NHẬP”;
  resolver thực tế trả nhãn trống ở **cả 3**.
- `71-23-8`: 1 dòng có khoảng trắng bên trong chuỗi. Quy tắc CAS chuẩn
  “Hoá chất điều kiện”; resolver thực tế trả nhãn trống ở **1 dòng**.
- `467-04-9`: 3 dòng có tab ngoài CAS nhưng resolver thực tế vẫn có nhãn;
  **không tính vào bốn dòng thiếu cảnh báo**. Chỉ phép chuẩn hóa giả lập
  không đủ để kết luận bỏ sót; phải kiểm kết quả resolver thật.

Nguyên nhân kỹ thuật: PostgreSQL `btrim(text)` mặc định chỉ bỏ dấu cách
thông thường ở hai đầu; không bỏ tab hay dấu cách bên trong. CAS chuẩn trong
rule vì vậy không bằng CAS bẩn của sản phẩm. Dữ liệu cũ chưa được chuẩn hóa
khi phát hành CAS-only. Chưa xác định file/lần nhập tạo ra các ký tự đó;
không suy luận ngày nhập hoặc bên chịu trách nhiệm từ kết quả hiện có.

Chẩn đoán thêm NBSP, zero-width space, BOM và sáu dấu gạch Unicode phổ biến
không tìm thêm sản phẩm lệch quy tắc ngoài nhóm whitespace trên. Đây không
phải phép quét mọi ký tự Unicode, ô nhiều CAS hay mọi lỗi dữ liệu có thể có.
Không tự biến kết quả chuẩn hóa chẩn đoán thành quyết định sửa CAS gốc.

## Nhánh hàng chỉ có trong kho

Reviewer phát hiện `_stock_only_results` (`search.py:492`) luôn trả tình
trạng rỗng, không gọi resolver; hàng này không được chọn xuất báo giá.
Audit active snapshot có 147 dòng kho có CAS thuộc quy tắc active; 0 dòng
trong đó thiếu đồng thời cả CAS và code tương ứng trên toàn catalog.
Không vì số 0 này mà tuyên bố nhánh stock-only an toàn: việc một hàng được
gắn vào catalog còn phụ thuộc từ khóa và quyền team. Chưa tái hiện một
trường hợp production stock-only có quy tắc nhưng mất cảnh báo; cần test
riêng bằng dữ liệu giả nếu sửa nhánh này.

## Hướng xử lý đề xuất và ranh giới

1. Giao diện tra CAS: hiển thị riêng tình trạng của CAS người dùng nhập,
   kể cả catalog không có hàng; phân biệt rõ hàng đúng CAS với hàng chứa
   một phần. Giữ tình trạng từng sản phẩm theo CAS của sản phẩm và ngoại lệ
   hãng đã chốt. Không gán trạng thái truy vấn cho CAS khác.
2. Chuẩn bị xử lý dữ liệu CAS bẩn: nhận diện bốn bản ghi, đối chiếu nguồn
   trước khi sửa, preview trước/sau, backup và giao dịch có guard, timeout,
   hậu kiểm. Thực thi production cần PO duyệt riêng; chưa có quyền apply.
   Đồng thời cần kiểm validation ở nhập/sửa sản phẩm để ngăn tái xuất hiện.
3. Test hồi quy độc lập: CAS đầy đủ nhưng chỉ có sản phẩm chứa một phần;
   CAS có rule nhưng không có product; tab ngoài/space trong/Unicode;
   ưu tiên hãng, quyền team, stock-only. Không tự bỏ quyết định CAS-only.

Tạm thời tra tình trạng bằng **Check license với CAS chuẩn**. Không coi ô
tình trạng trống trên Search là xác nhận được phép kinh doanh/nhập khẩu.
Chưa có bản sửa để nghiệm thu, commit, push hoặc phát hành ở phase này.
