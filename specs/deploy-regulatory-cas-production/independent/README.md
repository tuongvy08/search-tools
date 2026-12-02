# Bản lưu test verifier

`test_cas_release_independent.py` giữ nguyên từ clean export của verifier,
46 test; không phải module chạy trực tiếp theo bố cục repository chính.
Để chạy lại, dựng thư mục tạm với bố cục:

- `ops/{prepare_cas_release.py,switch_cas_release.py,test_cas_release.py}` từ
  `ops/regulatory-cas-production/`.
- `tests/independent/test_cas_release_independent.py`: file lưu ở đây.
- `RUNBOOK.md`: từ `docs/regulatory-cas-production/RUNBOOK.md`.
- `repo.git`: local bare Git chứa BASE09610a1 và TARGET168ae95; chỉ Git objects,
  không copy working tree hoặc `.env`.
- `artifacts/search-tools-cas-09610a1-to-168ae95.bundle`: đúng hash runbook.

Tại thư mục tạm, dùng `.venv/bin/python` của project với `-B -m unittest
discover -s tests/independent -p test_cas_release_independent.py -q`.
Các hàm mutation của scripts chỉ được gọi qua AST namespace đã mock trong
test; không chạy script CLI thật, không SSH, không cài tool hệ thống.

Nguồn export dùng khi kiểm:
`/private/tmp/cas-release-verifier-168ae95/`. Chỉ report và tests/independent
do verifier tạo; source/dev tests/contract được so byte với repo sau kiểm,
không thay đổi. Case bổ sung schema mất sau start của review thứ hai chạy
tạm và đã xóa, chỉ có báo cáo; không tính vào 46 test lưu tại đây.
