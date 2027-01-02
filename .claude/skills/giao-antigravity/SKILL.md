---
name: giao-antigravity
description: "Giao việc viết hoặc sửa code cho Antigravity trong thư mục riêng C:/AntigravityWork, nơi nó chỉ thấy bản sao các file được chọn, rồi kiểm bài trước khi đưa vào TESTNET. Dùng khi người dùng nhờ giao việc cho Antigravity, hoặc muốn Antigravity viết hay sửa code và test. Không dùng khi chỉ cần Antigravity trả lời bằng chữ hay chạy lệnh kiểm chứng: việc đó gửi bằng relay_cli.py --wake."
---

# Giao việc cho Antigravity

Người dùng yêu cầu ngày 02/01/2027: làm cho Antigravity giống như đã làm cho Copilot. Antigravity được đọc và sửa file trong một thư mục riêng chỉ chứa bản sao, không có `.env`, không chạy lệnh, không đụng thư mục TESTNET hay LIVE. Bài đạt thì mới đưa vào TESTNET.

Gọi nguyên lệnh như dưới đây, không bọc thêm biến hay `cd`.

## 1. Viết việc ra file

Ghi vào một file `.txt` trong thư mục tạm: cần làm gì, thế nào là xong, điều gì không được đổi. Antigravity không thấy cuộc trò chuyện và không chạy được test, nên nói đủ. Không ghi key, số dư, email hay tên người dùng.

## 2. Giao

```bash
"C:/Users/User/AppData/Local/Programs/Python/Python312/python.exe" -B -X utf8 "c:/Users/User/.vscode/Projects/.claude/skills/giao-antigravity/scripts/giao_antigravity.py" giao ten-viec --viec "<file việc>" --file risk_tier.py tests/test_risk_tier.py
```

- `--file` là đường dẫn tính từ `autonomous-trading-bot/`. Chỉ đưa file cần thiết, kèm file test và file mà code đó gọi tới. Antigravity không có công cụ tìm kiếm, nên nêu tên hàm cần xem.
- `--model` mặc định là `gemini-4-hydrogen-high`, ngoài ra chỉ nhận `claude-sonnet-5-5-high` và `claude-opus-5-5-high`, đúng danh sách trong `AGENTS.md` ở thư mục gốc.
- Hạn mức dùng chung với lúc người dùng tự mở Antigravity, và hai nhóm Gemini, Claude tính riêng. Mỗi lần chạy, script in phần còn lại. Hết thì nó từ chối và nói giờ mở lại, không tiêu credit trả tiền. Việc nhỏ (2 file, thêm 3 test) tốn 23 nghìn token và 31 giây.
- Việc dài thì chạy nền (`--han` mặc định 900 giây).
- Script từ chối file có key, file bị gitignore, file ẩn và mọi thứ ngoài TESTNET. Bị từ chối thì bỏ file đó ra, không tìm cách lách.

## 3. Đọc bài trước khi chạy

Đọc hết `thay_doi.diff` và `tra_loi.md` trong thư mục việc. Code của AI khác là code lạ, chạy test nghĩa là chạy nó bằng quyền của máy này. Có đoạn đọc `.env`, gọi mạng, mở chương trình hay ghi ngoài thư mục tạm mà việc không yêu cầu thì dừng và báo người dùng.

Để ý các dòng `!` mà script in ra:

- "dừng giữa chừng": nó chạm hàng rào nên cả lượt bị cắt, bài có thể thiếu. Giao việc mới kèm file nó cần.
- "gọi công cụ ngoài danh sách": xem `su_kien.jsonl` trước khi dùng bài.

Lời của Antigravity chỉ là khẳng định, chưa phải chứng cứ.

## 4. Chạy test trên bản sao

```bash
"C:/Users/User/AppData/Local/Programs/Python/Python312/python.exe" -B -X utf8 "c:/Users/User/.vscode/Projects/.claude/skills/giao-antigravity/scripts/giao_antigravity.py" thu "<thư mục việc>" test_risk_tier
```

Bỏ tên module để chạy cả bộ. Test đỏ thì script tự chạy lại trên bản chưa áp bài, vì bản sao thiếu `.env` và journal nên vài test đỏ sẵn. Với test mới, phá thử quy tắc mà nó kiểm trên một bản sao để chắc là nó đỏ.

Chưa đạt thì giao một việc mới, kèm lỗi cụ thể. Không chạy lại Antigravity trong thư mục cũ.

## 5. Đưa vào TESTNET

```bash
git -C "c:/Users/User/.vscode/Projects" apply --check -p2 --directory=autonomous-trading-bot "<thư mục việc>/thay_doi.diff"
```

Sạch thì bỏ `--check` để áp. Script báo bản thật đã đổi trong lúc Antigravity làm thì ghép tay. Áp xong, làm tiếp mục 4 và 5 của skill `sua-loi` như mọi thay đổi khác. Commit và khởi động lại bot chỉ khi người dùng bảo.

## Hàng rào

- Khoá nằm ở `cai_dat()`, `canh()`, `VAI` và `KHOA_LENH` trong script, chỉ có hiệu lực cho phiên đó. Nới bất kỳ khoá nào, thêm công cụ, sửa cấu hình đã lưu trong `~/.gemini`, hay dùng `--dangerously-skip-permissions` đều phải hỏi người dùng trước.
- `giao_antigravity.py rao` thử lại hàng rào bằng file mồi (khoảng 20 giây, 10 nghìn token của model rẻ). Lệnh `giao` tự làm việc này khi Antigravity đổi bản, và không giao việc nếu hàng rào không đạt.
- Kẽ hở đã biết: Antigravity vẫn đọc được "tài nguyên" của các máy chủ MCP mà người dùng đã cài, không khoá được bằng cài đặt phiên. Hiện vô hại vì `agent-relay` không có tài nguyên nào. Cài thêm máy chủ MCP vào Antigravity thì phải xem lại chỗ này.
- Không giao việc đụng tới `atb-live`. Mọi thay đổi ở LIVE vẫn theo `AGENTS.md` ở thư mục gốc.
- Phần chọn file, chặn key, so bài và chạy test dùng chung với Copilot, nằm ở `giao-copilot/scripts/giao_chung.py`. Sửa script thì chạy `python -m unittest discover -s .claude/skills/giao-antigravity/scripts`, và chạy cả `giao-copilot/scripts` nếu sửa phần chung.
