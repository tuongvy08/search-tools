#!/usr/bin/env bash
# Thử nhanh cổng API máy trên STAGING bằng một lệnh (không cần biết kỹ thuật):
#   bash scripts/machine_api_smoke.sh                      # dùng thẻ thử trong tmp/staging-machine-api.token
#   bash scripts/machine_api_smoke.sh duong/dan/the.token  # dùng file thẻ khác
# Script mở "đường hầm" SSH an toàn tới staging (alias `staging`), gọi API vài lần, in kết quả dễ đọc rồi đóng đường hầm.
set -u
TOKEN_FILE="${1:-$(dirname "$0")/../tmp/staging-machine-api.token}"
[ -r "$TOKEN_FILE" ] || { echo "Không đọc được file thẻ: $TOKEN_FILE"; exit 1; }
TOKEN="$(tr -d '[:space:]' < "$TOKEN_FILE")"
PORT=18100
BASE="http://127.0.0.1:$PORT/machine/v1"
ssh -o BatchMode=yes -o ExitOnForwardFailure=yes -f -N -L "$PORT:127.0.0.1:8100" staging || { echo "Không mở được đường hầm SSH tới staging."; exit 1; }
trap 'pkill -f "ssh .*-L $PORT:127.0.0.1:8100" 2>/dev/null' EXIT
sleep 1
PASS=0; FAIL=0
ok()   { echo "  ĐẠT: $1"; PASS=$((PASS+1)); }
bad()  { echo "  LỖI: $1"; FAIL=$((FAIL+1)); }
get()  { curl -s -m 20 -H "Authorization: Bearer $TOKEN" "$BASE/$1"; }
code() { curl -s -m 20 -o /dev/null -w '%{http_code}' "${@:2}" "$BASE/$1"; }

echo "1) Dịch vụ có sống không?"
[ "$(code health)" = "200" ] && ok "cổng trả lời bình thường" || bad "cổng không trả lời"

echo "2) Không có thẻ thì phải bị từ chối"
[ "$(code 'products?q=ethanol')" = "401" ] && ok "không thẻ => bị chặn (401)" || bad "không thẻ mà vẫn vào được!"

echo "3) Tìm sản phẩm 'ethanol' (có thẻ)"
R="$(get 'products?q=ethanol&limit=3')"
echo "$R" | python3 -c '
import sys,json
d=json.load(sys.stdin); print("   tìm thấy", d["count"], "kết quả (còn nữa:", d["more"], ")")
for r in d["results"]:
    print("   -", r.get("name","")[:50], "| mã", r.get("code"), "| hãng", r.get("brand"), "| pháp chế:", r["compliance"]["state"], "| tồn kho:", r["stock"]["status"])' 2>/dev/null && ok "tìm kiếm chạy được" || bad "tìm kiếm lỗi"

echo "4) Có chữ 'price' / 'giá' nào lọt ra không? (phải KHÔNG)"
echo "$R" | grep -Eqi '"(price|unit_price|ship|note|stock_price|stock_note|product_id)"[[:space:]]*:' && bad "LỘ GIÁ/GHI CHÚ NỘI BỘ!" || ok "không có giá, không có ghi chú nội bộ"

echo "5) Tình trạng pháp chế của CAS 467-04-9 (hệ thống có quy tắc CẤM NHẬP)"
get 'compliance?cas=467-04-9' | python3 -c '
import sys,json
c=json.load(sys.stdin)["compliance"]; print("   trạng thái:", c["state"], "| nhãn:", c.get("label"), "| ghi chú:", (c.get("regulatory_note") or "")[:60])
sys.exit(0 if c["state"]=="RULE" and c.get("blocked") else 1)' && ok "đúng: CẤM NHẬP" || bad "kết quả pháp chế không như kỳ vọng"

echo "6) CAS không có quy tắc (64-17-5) — không được nói là 'được phép nhập'"
get 'compliance?cas=64-17-5' | python3 -c '
import sys,json
c=json.load(sys.stdin)["compliance"]; print("   trạng thái:", c["state"]); print("   lời nhắn:", c.get("message"))
sys.exit(0 if c["state"]=="NO_RULE" else 1)' && ok "đúng: báo 'chưa có quy tắc', nhắc xác nhận pháp chế" || bad "không như kỳ vọng"

echo "7) Tồn kho theo mã C1305444-10mg (khách chỉ thấy Còn/Hết, không có số lượng)"
S="$(get 'stock?code=C1305444-10mg')"; echo "$S" | python3 -c '
import sys,json
d=json.load(sys.stdin); print("   trạng thái:", d["status"], "| có số lượng không:", "quantity" in d)
sys.exit(0 if d["status"]=="IN_STOCK" and "quantity" not in d else 1)' && ok "còn hàng, không lộ số lượng" || bad "tồn kho không như kỳ vọng"

echo "8) Thử ghi dữ liệu bằng POST (phải bị từ chối)"
[ "$(code 'products' -X POST -H "Authorization: Bearer $TOKEN" -d '{}')" = "405" ] && ok "không cho ghi (405)" || bad "POST không bị chặn!"

echo; echo "KẾT QUẢ: $PASS đạt, $FAIL lỗi"
[ "$FAIL" = "0" ] && echo "=> API hoạt động đúng." || echo "=> Có lỗi, cần xem lại."
exit "$FAIL"
