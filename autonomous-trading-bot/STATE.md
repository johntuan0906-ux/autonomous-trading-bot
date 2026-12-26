# STATE.md — trạng thái dự án (TỰ ĐỘNG SINH, ĐỪNG SỬA TAY)

> File này do `state_sync.py` sinh (định kỳ qua supervisor). Muốn đổi nội dung:
> sửa `state_sync.py` rồi chạy lại `python state_sync.py`. Ngữ cảnh dài hạn: `CONTEXT.md`.

- **Cập nhật**: 26/12/2026 07:25:33 · commit `d681ec2a`
- **Chế độ**: TESTNET (demo) · `DRY_RUN=False` · `LIVE_CONFIRM=False`
- **Bot**: pid `22912` · round `259` · nhịp tim cách đây 158.5s (watchdog 360s) → ĐANG CHẠY
- **Ví demo**: 4988.23 USDT
- **Kill-switch**: bình thường

## Hiệu suất (journal: 3193 lệnh đóng, WR 47.32%, E(R) 0.1959, PnL -2261.02$)

| Cửa sổ | n | WR% | PF(R) | PF($) | E(R) | PnL$ |
|---|---|---|---|---|---|---|
| 7 ngày | 10 | 30.0 | 0.191 | 0.205 | -0.5954 | -21.71 |
| 14 ngày | 15 | 33.33 | 0.351 | 0.375 | -0.4442 | -24.03 |
| 30 ngày | 66 | 54.55 | 1.343 | 1.127 | 0.1238 | 11.55 |

## Cổng sang LIVE

- `live_ready.py`: **CHUA HOAN THANH** — PF(R) cua so 7 ngay = 0.191 < 1.2; PF($) cua so 7 ngay = 0.205 < 1.1; PF(R) cua so 14 ngay = 0.351 < 1.2; PF($) cua so 14 ngay = 0.375 < 1.1; PF(R) cua so 30 ngay [lenh BOT] = 1.113 < 1.2; PF($) cua so 30 ngay [lenh BOT] = 1.057 < 1.1
- `live_guard.py`: OK
- Tự động sang LIVE: **TẮT (`AUTO_LIVE_ARMED=false`)** · ĐÃ ĐỔI 1 LẦN

## Cấu hình rủi ro

- risk/lệnh `0.4%` · trần tổng `1.6%` · leverage `8` · MAX_POSITIONS `4` · trần size `1000.0` USDT
- Learner: 621 lần cập nhật trọng số · Hội đồng AI: **3 model**

## Ngưỡng rủi ro theo ví THẬT (3 mức)

| Equity thật (USDT) | Mức | risk/lệnh | MAX_POS | Cặp |
|---|---|---|---|---|
| < 20 | **giảm lệnh** | 1.0% | 1 | SOL/USDT:USDT,XRP/USDT:USDT + ADA/USDT:USDT,DOGE/USDT:USDT,AVAX/USDT:USDT |
| 20 – < 62 | **cân bằng** | 0.5% | 2 | SOL/USDT:USDT,XRP/USDT:USDT,LINK/USDT:USDT + ADA/USDT:USDT,DOGE/USDT:USDT,AVAX/USDT:USDT |
| 62 – < 100 | **cân bằng + BTC** | 1.0% | 2 | BTC/USDT:USDT,SOL/USDT:USDT,XRP/USDT:USDT + ADA/USDT:USDT,DOGE/USDT:USDT,AVAX/USDT:USDT |
| 100 trở lên | **an toàn** ⬅ **hiện tại** | 1.0% | 4 | BTC/USDT:USDT,SOL/USDT:USDT,XRP/USDT:USDT + ADA/USDT:USDT,DOGE/USDT:USDT,LINK/USDT:USDT,AVAX/USDT:USDT |

_Mức đánh dấu ở trên tính theo **ví demo** — khi sang LIVE, `state_sync.py` sẽ áp đúng mức theo **ví thật** (risk%, MAX_POSITIONS, danh sách cặp)._

## Vị thế đang quản lý (3)

| Cặp | Hướng | qty | entry | SL | TP | partial | BE | mfe_R |
|---|---|---|---|---|---|---|---|---|
| ADA/USDT:USDT | LONG | 259.0 | 0.1334 | 0.116798 | 0.163004 | False | False | 0.036 |
| ALGO/USDT:USDT | LONG | 554.1 | 0.10818 | 0.100962 | 0.122616 | False | False | 0.815 |
| ALT/USDT:USDT | LONG | 20833.0 | 0.00393 | 0.003708 | 0.004284 | False | False | 0.586 |

---

Làm mới: `python state_sync.py` · Kiến thức dài hạn: `CONTEXT.md` · Số liệu thô: `logs/state_snapshot.json`
