---
name: so-tay-bot
description: "Bốn bản hướng dẫn cho tình huống đã lặp lại nhiều lần ở bot giao dịch. Dùng khi: sàn từ chối đóng một vị thế quá nhỏ (dưới 5 USDT); hội đồng AI im lặng, toàn phiếu trắng hoặc NO_OPINION; vừa sửa code hay sắp commit và cần biết tài liệu còn khớp code không; sắp kết luận về lãi lỗ hoặc kill-switch của LIVE."
---

# Sổ tay bot

Bản gốc nằm trong `autonomous-trading-bot/skills/`, nơi Claude Code không tự nạp. Đọc đúng file khớp với tình huống rồi làm theo:

| Tình huống | File cần đọc |
|---|---|
| Không đóng được vị thế dưới 5 USDT (mã lỗi `-2022`, `-4164`, `-4120`, `-2021`) | `${CLAUDE_SKILL_DIR}/../../../autonomous-trading-bot/skills/close-dust/SKILL.md` |
| Hội đồng AI im lặng, `abstain`, `NO_OPINION`, số phiếu tụt | `${CLAUDE_SKILL_DIR}/../../../autonomous-trading-bot/skills/council-silent/SKILL.md` |
| Vừa sửa số liệu, tên tool hay mã lỗi; sắp commit | `${CLAUDE_SKILL_DIR}/../../../autonomous-trading-bot/skills/drift-report/SKILL.md` |
| Sắp kết luận về lãi lỗ, chiến lược tốt hay xấu, hoặc kill-switch của LIVE | `${CLAUDE_SKILL_DIR}/../../../autonomous-trading-bot/skills/reconcile-first/SKILL.md` |

Chạy các lệnh trong đó từ thư mục `autonomous-trading-bot`, bằng Python 3.12 ghi trong `AGENTS.md` ở thư mục gốc.

Các bước chỉ đọc hoặc chạy thử thì cứ làm. Bước nào ghi hay đặt lệnh (`--apply`, `--reset`, sửa `.env`, nâng hoặc đóng vị thế) thì hỏi người dùng trước, dù bản hướng dẫn ghi là "chạy". Với LIVE thì luôn cần xác nhận trực tiếp.
