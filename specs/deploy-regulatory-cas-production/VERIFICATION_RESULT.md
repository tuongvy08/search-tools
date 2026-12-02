# Kết luận gate cuối: **PASS có điều kiện (chỉ trên local/mock)**

Agent chính lưu báo cáo nguyên văn của lượt review độc lập phiên sạch thứ hai.
Báo cáo đầu ở `VERIFICATION_RESULT_initial.md`: 30 developer + 46 independent
PASS; các ghi chú phân loại chưa rõ được xử lý ở lượt này, không đổi script
hoặc hợp đồng. Preflight nguyên bản được cấp bổ sung để đối chiếu hash.

Task status (agent chính): attempt=0 / max_auto_repairs=2;
same_claim_repeat_fail=none; next_action=HUMAN_REVIEW. Không có repair code,
không có SPEC_AMBIGUOUS/VERIFICATION_CONTRACT_PROBLEM còn mở sau làm rõ oracle.
Live preflight chỉ đọc được ghi riêng, không gán kết quả live cho verifier.

Tôi không tìm thấy lỗi chặn. Điều này không chứng minh cutover production. Tôi không chạy SSH, network, `.env` hay script thật, và không sửa file nào. Case tạm chạy ở thư mục tạm và đã xóa.

## Đã kiểm chứng
- Lệnh chạy lại đầy đủ: developer tests **30 OK**, independent tests **46 OK**.
- SHA256 của bundle, `prepare_cas_release.py`, `switch_cas_release.py` và `artifacts/preflight_readonly.py` khớp từng giá trị trong RUNBOOK.
- Preflight chỉ gọi `systemctl show` và `psql`. Tôi chỉ grep nó, chưa chạy.
- Case mới chạy tạm: schema 033 mất **sau start** cho `SCHEMA_033_COMPLETE` và rollback về baseline. Suite hiện có chỉ phủ schema thiếu trước stop, nên case này bổ sung phần "schema không đổi qua cửa sổ stop/start" của Q4.

## Q1–Q6

| Q | Kết quả | Negative case chính |
|---|---|---|
| Q1 | PASS | Sai hoặc thiếu cờ cho `PRODUCTION_ONLY`. Drop-in lớn hơn hoặc trùng tên cho `PRODUCTION_DROPIN_LAST_UNUSED`. |
| Q2 | PASS | Sai head, thiếu file, `sql/` hoặc requirements đổi, checkpoint đã có, baseline bẩn đều dừng. |
| Q3 | PASS | Queue phát sinh sau stop worker, DB mismatch, staged drop-in sai, WorkingDirectory sai, nguồn config đổi đều dừng hoặc rollback. |
| Q4 | PASS | Asset cũ, HTTP lỗi, process chết, count đổi đều rollback. Schema mất sau start cũng rollback (case tạm). |
| Q5 | PASS | Cài dở dang chỉ gỡ drop-in của lượt chạy. Drop-in bị sửa cho `ROLLBACK_UNCONFIRMED`, không xóa, không retry. |
| Q6 | PASS | Exception chứa credential giả không lọt ra output. Runbook ghi "Chưa chạy", chỉ dùng alias `ssh python`, và nêu gián đoạn, rollback, PO. |

Không claim nào FAIL. Không có `IMPLEMENTATION_FAIL` hay `REGRESSION_FAIL`.

## Phân loại các ghi chú của báo cáo trước

1. **Thời điểm drop-in gate: không phải lỗi, không cần đổi hợp đồng.** Oracle Q1 chỉ yêu cầu "đã có drop-in lớn hơn phải dừng", và code làm đúng: dừng, không ghi drop-in nào, rollback. Q3 không đặt gate này vào nhóm "trước stop". Tôi duyệt cách hiểu này. Hệ quả là một drop-in lớn hơn sẽ gây một lần gián đoạn trước khi rollback. Đây là residual risk, không phải vi phạm. Gate sớm hơn là cải tiến, không phải yêu cầu.
2. **Schema footprint: không phải lỗi, chỉ là giới hạn của oracle.** Q4 đòi "schema và số lượng bảng nghiệp vụ không đổi" và không đòi diff schema đầy đủ. Code kiểm footprint 033 (9 điều kiện, trigger enabled, 3 index valid), ba bảng nền, và 5 count so với mốc sau stop. Tôi duyệt cách hiểu này, vì hợp đồng và RUNBOOK đều nói count không phải checksum. Thay đổi cột hoặc dữ liệu ngoài footprint này sẽ không bị phát hiện.
3. **Thời lượng và ngưỡng dừng bằng số: chỉ là giới hạn, không phải lỗi.** Q6 chỉ đòi RUNBOOK "nêu" gián đoạn, ngưỡng dừng và rollback cần nằm trong phê duyệt. RUNBOOK đã nêu điểm dừng theo từng bước, ROLLBACK_UNCONFIRMED và việc PO duyệt. Hợp đồng không đòi con số. Số cụ thể nên do PO ghi khi duyệt.
4. **Artifact preflight chưa được cấp: đã giải quyết, không còn là vấn đề.** `artifacts/preflight_readonly.py` đã có và hash `6453e901…1430` khớp RUNBOOK. Cần xác nhận rằng đây đúng là bản được nhắc từ đầu. Tôi dựa vào lời bạn nói và không đối chiếu độc lập được.
5. **Bố cục export `ops/*.py` khác `ops/regulatory-cas-production/*.py`: đã giải quyết.** Bạn xác nhận hai bố cục tương ứng nhau và hash script khớp. Đây là khác biệt đóng gói, không đổi yêu cầu. Tôi chưa kiểm được đường dẫn thật trong repository đích.
6. **Bundle cắt cụt qua `git bundle verify` (ghi chú O2): giới hạn, không phải lỗi.** Hợp đồng Q2 nói rõ hash bundle được đối chiếu thủ công theo runbook và script không tự khóa hash bytes. Nếu bỏ qua bước hash thủ công, bundle hỏng chỉ dừng ở `CANDIDATE_FETCH_BUNDLE` và để lại candidate rỗng.

## Residual risks
- Các phần mock chưa được kiểm thật: `unit()`, `/proc`, `listening_ports`, cgroup, quyền sở hữu qua sudo, `chown` với uid thật, hành vi nhiều drop-in của systemd, psql/PG14, và tính nguyên tử của HTTP.
- Mutation sanity trước đó chỉ có 2 đột biến, nên độ nhạy của test chưa được kiểm rộng.
- Production sẽ chịu một lần gián đoạn cả hai service. Nếu rollback không chứng minh được thì kết quả là `ROLLBACK_UNCONFIRMED`, cần người xử lý.
- Hash bundle và hash script phải được kiểm thủ công ở bước 1 và 3 của runbook, vì script không tự bảo đảm.
- PASS này không thay hậu kiểm production, preflight bước 6 và UAT trên browser sau khi PO duyệt chạy.

## Không có thay đổi hợp đồng
Không có `SPEC_AMBIGUOUS` hay `VERIFICATION_CONTRACT_PROBLEM` còn mở. Tôi chỉ làm rõ cách hiểu oracle, không đổi yêu cầu hay làm yếu gate nào.
