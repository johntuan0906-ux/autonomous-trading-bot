---
name: sua-loi
description: "Quy trình sửa lỗi cho bot giao dịch: tìm nguyên nhân bằng chứng cứ, viết test thấy đỏ rồi mới sửa, chạy đủ kiểm tra trước khi báo xong. Dùng khi người dùng nhờ sửa lỗi, khi test đỏ, hoặc khi bot chạy khác mong đợi. Không dùng khi chỉ sửa chữ trong tài liệu."
---

<!-- Phỏng theo systematic-debugging, test-driven-development và verification-before-completion của obra/superpowers v7.1.0 (MIT, Copyright (c) 2025 Jesse Vincent), viết lại theo luật của dự án này. -->

# Sửa lỗi

## 1. Tìm nguyên nhân trước khi sửa

- Lấy chứng cứ từ log, journal, trạng thái sàn và code. Với lỗi về lệnh, `python tools/trace_trade.py --pair <CẶP>` dựng lại cả vòng đời một lệnh.
- So với một trường hợp chạy đúng và tìm điểm khác nhau.
- Viết ra một câu "lỗi xảy ra vì X, bằng chứng là Y". Chưa viết được câu đó thì chưa sửa. Mỗi lần chỉ thử một giả thuyết.
- Đo mức độ: bao nhiêu lệnh, bao nhiêu lần, mất bao nhiêu tiền. Báo con số thật, kể cả khi nó nhỏ hơn mình tưởng.
- Kiểm tra lỗi này có nằm trong bốn tình huống của skill `so-tay-bot` không.

## 2. Thấy test đỏ rồi mới sửa

- Viết test tái hiện lỗi và chạy trên code cũ. Test phải đỏ vì đúng lỗi đó, không phải vì gõ sai hay thiếu import.
- Lỡ sửa trước rồi thì chép bot ra thư mục tạm, bỏ bản sửa ở bản chép và xem test có đỏ không. Không gỡ bản sửa trong thư mục thật, vì agent khác cũng đang dùng thư mục đó.
- Test dùng thư mục tạm cho mọi thao tác ghi. Bẫy B-107 sẽ làm đỏ bộ test nếu có test ghi vào thư mục thật.

## 3. Sửa nhỏ nhất đủ hết lỗi

- Một thay đổi cho một nguyên nhân, không dọn dẹp kèm theo.
- Sửa ba lần chưa xong thì dừng, vì có thể thiết kế sai chứ không phải thiếu một bản vá. Nói lại với người dùng những gì đã thử.

## 4. Kiểm tra

Chạy module liên quan trước (vài giây). Xanh rồi thì bỏ tên module để chạy cả bộ, nên chạy nền vì mất vài phút:

```bash
"C:/Users/User/AppData/Local/Programs/Python/Python312/python.exe" -B "${CLAUDE_SKILL_DIR}/scripts/chay_test.py" test_ten_module
```

Gọi nguyên lệnh, không bọc thêm biến hay `cd`, để Claude Code kiểm được lệnh mà không phải hỏi quyền. Script chia bộ test ra chạy song song, chỉ in test hỏng và để log đầy đủ trong thư mục tạm. Nó từ chối chạy trong `atb-live`. Trên một bản sao, vài test luôn đỏ vì thiếu `.env` và journal, nên phải so với bản sao chưa sửa.

Xong phần test thì chạy chuỗi `--check` ở bảng lệnh của `OPERATIONS.md` (`bug_catalog`, `golden_set`, `drift_docs`, `security_audit`) và `python tools/harness_audit.py --both`. Luật mới ghi vào `OPERATIONS.md` kèm một test chặn, thay đổi đáng nhớ ghi vào `CONTEXT.md`.

## 5. Trước khi báo xong

- Mỗi câu "đã..." cần một lệnh chạy sau lần sửa cuối cùng làm chứng. Kết quả cũ, hay lời báo của agent khác, không tính.
- Đọc lại yêu cầu từng ý. Nêu rõ phần chưa làm, test bị bỏ qua và điều chưa kiểm được.
- Bản sửa chỉ có hiệu lực sau khi khởi động lại bot. Nói điều đó nếu bot chưa khởi động lại.

## Ranh giới

- Chỉ sửa TESTNET. Mọi thay đổi trong `atb-live` cần người dùng xác nhận trực tiếp, đúng như `AGENTS.md` ở thư mục gốc.
- Không commit, không đẩy lên GitHub, không khởi động lại bot khi chưa được yêu cầu. Bot tự commit và đẩy lên theo chu kỳ, nên không để lại gì ở trạng thái đã `git add`.
- Agent khác sửa cùng thư mục: xem `git status` và `git diff` ngay trước khi ghi vào file dùng chung, và ghép phần của mình vào chứ không ghi đè.
