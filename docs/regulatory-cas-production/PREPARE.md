# Chuẩn bị phát hành CAS-only lên production — 2026-11-04

**Cập nhật:** PO đã duyệt bắt đầu, production `168ae95` đã triển khai và hậu
kiểm PASS. [Evidence](PRODUCTION_RELEASE_2026-11-04.md). Phần dưới lưu hồ sơ
chuẩn bị tại thời điểm trước phê duyệt; không phải trạng thái quyền hiện tại.

## Phạm vi và quyền tại lúc chuẩn bị

PO đã nghiệm thu staging, cho merge PR #41 và tiếp tục **chuẩn bị** production.
PR #41 đã MERGED lúc 09:27:11 UTC ngày 2026-11-04 (16:27:11 Việt Nam).
Target: `168ae957b3ad08fb18692018e7e0235a96281723`.
Nhánh hồ sơ: `codex/prepare-regulatory-cas-production`.

PO đã duyệt kiểm tra chỉ đọc production qua `ssh python`. Chưa được duyệt
upload/prepare release, backup, restart/chuyển bản hoặc sửa/xóa dữ liệu. Không suy diễn
quyền staging thành quyền production. Hồ sơ chuẩn bị đang local, chưa commit.

## Gate merge và phạm vi code đã đối chiếu

- PR head `1984dbf722e5a8340e1227e019e536b2c6238203`, CLEAN/MERGEABLE,
  không draft, PO đã duyệt; merge dùng `--match-head-commit` đúng SHA.
- GitHub không có required checks/workflow, branch protection API trả
  `Branch not protected`, rules nhánh main trả `[]`; không gọi đây là CI PASS.
  Không bypass gate hoặc dùng `--admin`.
- Tree merge target trùng PR head. Code ứng dụng trùng `e33b0a2` đã chạy trên
  staging: 211 test + 2 DOM script, verifier độc lập và review chéo PASS;
  technical smoke + browser đạt, PO đã nghiệm thu.
- Baseline production **đã xác nhận qua preflight chỉ đọc**: `09610a19931a1b862dd4f8b7020c170efbab65f5`.
  Hai unit cùng SHA/cwd/DB, schema đủ, queue0; xem `PREFLIGHT_RESULT.md`.
- So với baseline này, `requirements.txt` và `sql/` không đổi. Application
  thay ở `admin_regulatory.py`, `regulatory.py`, `regulatory_import_jobs.py`,
  `regulatory_manual.py`, `regulatory_status_cleanup.py`,
  `static/regulatory_manual.js`, `_user_nav.html` và bốn template regulatory.
  Có CLI cleanup mới nhưng không chạy khi import module/deploy.
- Không migration, không cài dependency, không tự chuyển dữ liệu tên thành
  CAS, không tự xóa nhãn. Cảnh báo từ mọi quy tắc tên/mã chung ngừng hiệu lực;
  gán riêng chỉ thắng khi hãng bật ưu tiên. Preview cũ cần tạo lại.

## Gói local đã tạo

Thư mục tạm: `/private/tmp/search-tools-cas-production-168ae95/`.

- `release.bundle`: SHA256
  `932d29be7f80172687b658fed7d912a9273b34fc169f58e92565736a7ed4fce8`.
  `git bundle verify` PASS, prerequisite là baseline `09610a1` đầy đủ ở trên,
  head duy nhất là target `168ae95` dưới ref **`refs/remotes/origin/main`**.
  Adapter mới trong `ops/regulatory-cas-production/` khóa đúng ref/target;
  runbook yêu cầu đối chiếu hash bundle trước khi prepare.
- `preflight_readonly.py`: sao chép nguyên bản script vận hành đã dùng,
  SHA256 `6453e9010056aa46ca52567320705d589a2a772b1e23dd90e37d208fea941430`.
  Đã đối chiếu byte/hash với nguồn và kiểm Python AST; review độc lập riêng
  được ghi trong `PREFLIGHT_REVIEW.md` trước khi xin duyệt chạy.
- Bundle/prepare/switch chưa gửi hoặc chạy trên production; preflight đã chạy chỉ đọc qua stdin. Nếu file tạm bị xóa, phải dựng
  lại từ SHA đã khóa, kiểm nội dung/hash lại trước sử dụng; không giả định
  bundle dựng lại có cùng hash bytes.

## Kiểm tra production chỉ đọc — đã duyệt và đã chạy

Theo SECURITY.md, ngay cả SSH production cần PO duyệt rõ. Đây là bước nhận
diện hiện trạng, **không phải phê duyệt phát hành**. Đã đối chiếu hash
script trên Mac và chạy đúng alias, hai service đã quy định:

```sh
ssh -o BatchMode=yes -o ConnectTimeout=10 python \
  'sudo -n python3 -u - search-tools-pg.service search-tools-import-worker.service /var/backups/search-tools-production' \
  < /private/tmp/search-tools-cas-production-168ae95/preflight_readonly.py
```

Script không đọc `.env`, không in DSN/password. Nó đọc kết nối thật từ process
trong bộ nhớ, chỉ chạy SELECT với transaction read-only/statement timeout
10 giây và subprocess có timeout. Output chỉ metadata vận hành: trạng thái,
SHA/thư mục, web/worker cùng DB, schema 030–033, số job queued/running, đĩa trống,
phiên bản công cụ và thời gian file backup. Không lấy hàng sản phẩm/giá/người dùng.
Không lưu dump, không ghi DB, không restart hoặc đổi config.

Marker “COMPLETED” chỉ nghĩa script đọc xong; agent phải đối chiếu từng gate:
hai unit active/running, SHA xác định và phù hợp, cùng release/cùng DB đúng
production, schema đủ, queue không có job đang chờ/chạy, dung lượng đủ.
Thiếu bảng/UNKNOWN/SHA khác/queue bận → dừng để đối chiếu, không sửa tự động.
Metadata backup không chứng minh backup hợp lệ hay phục hồi được.

## Chốt phương án sau khi có hiện trạng thật

1. Khóa profile release theo baseline/đường dẫn thực tế. Nếu khác hồ sơ,
   đối chiếu diff và tác động; không sửa hằng số cho qua gate.
2. Dẫn xuất quy trình prepare/switch bất biến hiện có: tạo release mới cạnh
   bản cũ; giữ shared venv, launcher, nguồn cấu hình và các drop-in cũ.
   Kiểm chứng độc lập script mới và failure/rollback bằng mock trước khi xin
   duyệt thao tác thật. Script cũ của release Kho không được chạy nguyên xi.
3. Trình PO duyệt một cửa sổ phát hành cụ thể: báo nhân viên, tạm dừng nhập/
   thay quy tắc, kiểm lại preflight sát giờ chạy, rồi dừng worker →
   web, chuyển cả hai sang target đã khóa, khởi động và hậu kiểm. Không hứa
   thời gian gián đoạn chính xác trước khi kiểm runtime; dự kiến ngắn ở bước
   chuyển dịch vụ. Chưa gửi thông báo cho nhân viên thay PO.
4. Kiểm SHA/cwd/DB/schema/queue, HTTP login/static hash và độ ổn định của hai
   unit; browser: menu/form, CAS 629-14-1, CAS đối chứng và gán riêng theo hãng.
   Không tạo/sửa sản phẩm hay quy tắc thật chỉ để thử. Lượt read-only bổ sung
   cần đo số quy tắc tên/mã hiện có và tác động; chỉ báo số tổng hợp.
5. Phê duyệt phát hành phải bao gồm phương án quay lại code cũ khi lỗi trong
   cửa sổ chuyển: chỉ gỡ đúng drop-in mới và chạy lại baseline, không restore
   DB. Bản cũ vẫn có schema 033 nên không quay về schema trước migration033.
   Nếu quay lại code không xác nhận được, dừng và báo PO, không chạy lại mù.

## Dọn nhãn dữ liệu là bước riêng

Không gộp xóa hai nhãn `1563-66-2` / `944-22-9` vào deploy. Cần dry-run trên
đích thật, kiểm FK và text reference, timeout hữu hạn, fingerprint và backup;
có kết quả cụ thể mới xin PO duyệt apply. Công cụ cleanup không được gọi tự
động trong prepare/switch. Xem `docs/regulatory-ui-data-quality/OPERATIONS.md`.

## Trạng thái

Merge hoàn tất; preflight production chỉ đọc đạt. Adapter local đã qua 30
developer test và 46 test độc lập; lượt review riêng chạy lại cả 76 test,
thêm case schema thiếu sau start, xác nhận Q1–Q6 PASS, không còn điểm chặn.
Script/hợp đồng giữ nguyên hash qua hai lượt; `attempt=0`, HUMAN_REVIEW.
Chi tiết ở `specs/deploy-regulatory-cas-production/VERIFICATION_RESULT.md` và
`CROSS_VENDOR_REVIEW.md`. Chưa upload/prepare/switch trên production.
Gói đã sẵn sàng để PO duyệt cửa sổ phát hành theo `RUNBOOK.md`.

Chốt phạm vi kỹ thuật: release này chỉ đổi code, không ghi DB/migration, nên
không tạo backup database mới trong quy trình code-only hiện hữu. Bản nháp
trước đề cập backup mới đã được làm rõ: backup/dry-run bắt buộc cho bước dọn
nhãn riêng; metadata backup cũ không được coi là proof phục hồi. Rollback
release này chỉ code, không đè dữ liệu người dùng.
