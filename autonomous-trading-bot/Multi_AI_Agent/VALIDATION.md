# Kết quả kiểm chứng

Ngày thực hiện: 01/10/2026.

- Môi trường: Linux, Python 3.12.14.
- SDK: OpenAI 2.54.0; Pydantic 2.13.5; python-dotenv 1.2.4.
- Lab dùng chung, chạy bằng unittest: **19 tests, OK**.
- Chạy CLI `doctor`: exit code 0, không gọi mạng.
- Chạy CLI mock `handoff`: completed, 4 lượt mô phỏng.
- Chạy CLI mock `group`: completed, 8 lượt mô phỏng.
- Chạy CLI mock `parallel`: completed, 4 lượt mô phỏng.
- Đầu vào CLI sử dụng `examples/review_task.txt` và `examples/buggy_stats.py`.
- Trường hợp OpenAI thiếu key: exit code 2, thông báo cấu hình rõ ràng, không gửi request.
- Đọc cú pháp tất cả file Python và cấu hình JSON của VS Code: thành công.

Các test dùng OpenAI SDK thật để tạo request, nhưng lớp HTTP được thay bằng
`httpx.MockTransport`. Không có API key thật, không gửi request suy luận đến
OpenAI và không đo chất lượng câu trả lời AI trong quá trình kiểm chứng này.

Các kiểm thử OpenAI xác nhận payload và schema qua `MockTransport`; chúng không gửi
request đến dịch vụ bên ngoài. Chế độ mock CLI chạy không cần API key.

Chưa chạy trực tiếp trên Windows/macOS. Hướng dẫn Windows dùng đường dẫn
interpreter trong `.venv` để tránh phụ thuộc activation của shell.

Để xác nhận trên máy bạn, cài requirements và chạy:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe main.py doctor --live
```

Lệnh thứ hai cần API key/quota và có thể phát sinh phí API. Sau đó chạy một
nhiệm vụ có tiêu chí chấp nhận rõ bằng `--provider openai` để đánh giá kết quả.
