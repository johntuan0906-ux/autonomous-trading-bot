---
name: giao-copilot
description: "Giao việc viết hoặc sửa code cho Copilot trong thư mục riêng C:/CopilotWork, nơi nó chỉ thấy bản sao các file được chọn, rồi kiểm bài trước khi đưa vào TESTNET. Dùng khi người dùng nhờ giao việc cho Copilot, hoặc muốn Copilot viết hay sửa code và test. Không dùng khi chỉ cần Copilot trả lời bằng chữ: việc đó gửi qua hộp thư agent-relay."
---

# Giao việc cho Copilot

Người dùng đồng ý ngày 02/01/2027: Copilot được đọc và sửa file trong một thư mục riêng chỉ chứa bản sao, không có `.env`, không chạy lệnh, không đụng thư mục TESTNET hay LIVE. Bài đạt thì mới đưa vào TESTNET.

Gọi nguyên lệnh như dưới đây, không bọc thêm biến hay `cd`.

## 1. Viết việc ra file

Ghi vào một file `.txt` trong thư mục tạm: cần làm gì, thế nào là xong, điều gì không được đổi. Copilot không thấy cuộc trò chuyện và không chạy được test, nên nói đủ. Không ghi key, số dư, email hay tên người dùng.

## 2. Giao

```bash
"C:/Users/User/AppData/Local/Programs/Python/Python312/python.exe" -B -X utf8 "c:/Users/User/.vscode/Projects/.claude/skills/giao-copilot/scripts/giao_copilot.py" giao ten-viec --viec "<file việc>" --file exchange.py tests/test_orders_audit.py
```

- `--file` là đường dẫn tính từ `autonomous-trading-bot/`. Chỉ đưa file cần thiết, kèm file test và file mà code đó gọi tới. Copilot không có công cụ tìm kiếm, nên nêu tên hàm cần xem.
- Việc dài thì chạy nền (`--han` mặc định 900 giây). Một việc nhỏ tốn khoảng 1 lượt và 10 credit, chung hạn mức tháng với hội đồng AI.
- Script từ chối file có key, file bị gitignore, file ẩn và mọi thứ ngoài TESTNET. Bị từ chối thì bỏ file đó ra, không tìm cách lách.

## 3. Đọc bài trước khi chạy

Đọc hết `thay_doi.diff` và `tra_loi.md` trong thư mục việc. Code của Copilot là code lạ, chạy test nghĩa là chạy nó bằng quyền của máy này. Có đoạn đọc `.env`, gọi mạng, mở chương trình hay ghi ngoài thư mục tạm mà việc không yêu cầu thì dừng và báo người dùng.

Lời của Copilot chỉ là khẳng định, chưa phải chứng cứ. Nó từng kể một lỗi không có thật (02/01/2027).

## 4. Chạy test trên bản sao

```bash
"C:/Users/User/AppData/Local/Programs/Python/Python312/python.exe" -B -X utf8 "c:/Users/User/.vscode/Projects/.claude/skills/giao-copilot/scripts/giao_copilot.py" thu "<thư mục việc>" test_orders_audit
```

Bỏ tên module để chạy cả bộ. Test đỏ thì script tự chạy lại trên bản chưa áp bài, vì bản sao thiếu `.env` và journal nên vài test đỏ sẵn. Với test mới, phá thử quy tắc mà nó kiểm trên một bản sao để chắc là nó đỏ.

Chưa đạt thì giao một việc mới, kèm lỗi cụ thể. Không chạy lại Copilot trong thư mục cũ.

## 5. Đưa vào TESTNET

```bash
git -C "c:/Users/User/.vscode/Projects" apply --check -p2 --directory=autonomous-trading-bot "<thư mục việc>/thay_doi.diff"
```

Sạch thì bỏ `--check` để áp. Script báo bản thật đã đổi trong lúc Copilot làm thì ghép tay. Áp xong, làm tiếp mục 4 và 5 của skill `sua-loi` như mọi thay đổi khác. Commit và khởi động lại bot chỉ khi người dùng bảo.

## Hàng rào

- Ba lớp nằm trong hàm `rao()` và `moi_truong()` của script. Nới bất kỳ khoá nào, thêm công cụ cho Copilot hay dời `C:/CopilotWork` vào `C:/Users` đều phải hỏi người dùng trước.
- `giao_copilot.py rao` thử lại hàng rào bằng file mồi (khoảng 15 giây, 2 lượt). Lệnh `giao` tự làm việc này khi Copilot CLI đổi bản, và không giao việc nếu hàng rào không đạt.
- Không giao việc đụng tới `atb-live`. Mọi thay đổi ở LIVE vẫn theo `AGENTS.md` ở thư mục gốc.
- Phần chọn file, chặn key, so bài và chạy test nằm ở `giao_chung.py`, dùng chung với skill `giao-antigravity`. Sửa script thì chạy `python -m unittest discover -s .claude/skills/giao-copilot/scripts`, và chạy cả `giao-antigravity/scripts` nếu sửa phần chung.
