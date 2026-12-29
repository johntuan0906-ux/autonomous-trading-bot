---
name: kiem-tra-log
description: "Kiểm tra log và tình trạng bot giao dịch TESTNET/LIVE: bot còn chạy không, có lỗi không, có lệnh mới không, vì sao chưa vào lệnh, cắt lỗ còn đủ không. Dùng khi người dùng nhờ kiểm tra log, hỏi tình trạng bot, hỏi đã có lệnh chưa, và khi bắt đầu một /loop kiểm tra log."
---

# Kiểm tra log bot

Hai script dưới đây chỉ đọc. Chúng gom số liệu của cả cửa sổ thời gian nên không cần mở log gốc để đếm.

1. Chạy tóm tắt (dưới 1 giây, không gọi sàn):

   ```bash
   "C:/Users/User/AppData/Local/Programs/Python/Python312/python.exe" -B "${CLAUDE_SKILL_DIR}/scripts/tom_tat_log.py" --tu "2026-12-27 19:17"
   ```

   `--tu` là lần kiểm tra trước, lấy từ cuộc trò chuyện. Không biết thì bỏ, mặc định xem 6 giờ gần nhất. Chỉ cần một bot thì thêm `--bot testnet` hoặc `--bot live`. Gọi nguyên lệnh, không bọc thêm biến hay `cd`, để Claude Code kiểm được lệnh mà không phải hỏi quyền.

2. Chạy thêm `scripts/vi_the.py` (khoảng 6 giây, gọi sàn, chỉ đọc) khi câu hỏi có nhắc lãi lỗ, vị thế hay cắt lỗ, khi `bot giu` lớn hơn 0 mà chưa xem lần nào trong phiên, hoặc khi bước 1 báo chuyện về cắt lỗ. Thêm `--bot live` để xem LIVE.

3. Chỉ mở log gốc khi có dòng `!` cần giải thích: lọc theo giờ và từ khóa ra file trong thư mục tạm, rồi in vài dòng liên quan.

Trong /loop, mỗi vòng chỉ chạy lại script với `--tu` là giờ của vòng trước, không nạp lại skill này.

## Hiểu kết quả

- `CAN XEM` nêu điều cần giải thích, chưa chắc là sự cố. Tìm nguyên nhân trước khi gọi đó là lỗi.
- LIVE bị kill-switch ngắt là trạng thái người dùng chủ ý giữ (dặn lại gần nhất ngày 25/12/2026). Chỉ nêu lại trong một câu ngắn, trừ khi trạng thái này đổi.
- Không có lệnh mới thường là do các bộ lọc làm đúng việc. Nêu lý do chiếm nhiều lượt nhất, và chiều nào đang bị tin tức chặn. `SKIP_OPEN` chỉ là cặp đang có vị thế, không phải tín hiệu bị mất.
- `khac` trong `vi_the.py` là vị thế của nguồn khác trên cùng tài khoản. Người dùng đã dặn để yên.
- `QUEN` là vị thế còn SL/TP của bot nhưng sổ sách của bot không ghi, tức bot đã quên lệnh đó. Đây là sự cố thật (đã xảy ra ngày 29/12/2026): báo ngay cho người dùng. Cách trả lại sổ sách nằm ở dòng "Bot quên vị thế đang mở" trong `OPERATIONS.md`.
- `lenh la (q13g...)` trên vị thế của bot là lệnh dừng do nguồn khác gắn thêm, chạy theo giá khớp nên dễ dính giật giá. Báo cho người dùng, không tự huỷ.
- Vài dòng `Retrying` là mạng chập chờn, bỏ qua nếu vòng quét vẫn đều.

## Trả lời

Mở đầu bằng kết luận: bot có ổn không và có lệnh mới không. Sau đó mới tới lý do và vị thế. Không kết luận "có lãi" từ số liệu testnet. Nếu một script lỗi hoặc bị bỏ qua thì nói rõ phần nào chưa kiểm được.

## Không làm

Kiểm tra log là việc chỉ đọc. Không khởi động lại bot, không đặt hay huỷ lệnh, không gỡ kill-switch, không sửa code hay `.env`, không commit. Thấy cần thì nêu ra và hỏi.
