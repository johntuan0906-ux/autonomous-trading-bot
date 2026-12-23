# STATE.md — trạng thái dự án (TỰ ĐỘNG SINH, ĐỪNG SỬA TAY)

> File này do `state_sync.py` sinh (định kỳ qua supervisor). Muốn đổi nội dung:
> sửa `state_sync.py` rồi chạy lại `python state_sync.py`. Ngữ cảnh dài hạn: `CONTEXT.md`.

- **Cập nhật**: 23/12/2026 07:35:02 · commit `8ec0708e`
- **Chế độ**: TESTNET (demo) · `DRY_RUN=False` · `LIVE_CONFIRM=False`
- **Bot**: pid `22152` · round `36` · nhịp tim cách đây 120.2s (watchdog 360s) → ĐANG CHẠY
- **Ví demo**: 4990.58 USDT
- **Kill-switch**: bình thường

## Hiệu suất (journal: 3149 lệnh đóng, WR 41.16%, E(R) 0.2369, PnL -931.73$)

| Cửa sổ | n | WR% | PF(R) | PF($) | E(R) | PnL$ |
|---|---|---|---|---|---|---|
| 7 ngày | 9 | 0.0 | 0.639 | 0.653 | -0.2148 | -7.24 |
| 14 ngày | 12 | 8.33 | 0.531 | 0.54 | -0.2734 | -12.63 |
| 30 ngày | 73 | 43.84 | 1.601 | 1.383 | 0.2085 | 37.67 |

## Cổng sang LIVE

- `live_ready.py`: **CHUA HOAN THANH** — PF(R) cua so 7 ngay = 0.639 < 1.2; PF($) cua so 7 ngay = 0.653 < 1.1; PF(R) cua so 14 ngay = 0.531 < 1.2; PF($) cua so 14 ngay = 0.540 < 1.1
- `live_guard.py`: OK
- Tự động sang LIVE: **TẮT (`AUTO_LIVE_ARMED=false`)** · ĐÃ ĐỔI 1 LẦN

## Cấu hình rủi ro

- risk/lệnh `0.4%` · trần tổng `1.6%` · leverage `8` · MAX_POSITIONS `4` · trần size `1000.0` USDT
- Learner: 618 lần cập nhật trọng số · Hội đồng AI: **4 model**

## Ngưỡng rủi ro theo ví THẬT (3 mức)

| Equity thật (USDT) | Mức | risk/lệnh | MAX_POS | Cặp |
|---|---|---|---|---|
| < 20 | **giảm lệnh** | 1.0% | 1 | SOL/USDT:USDT,XRP/USDT:USDT + ADA/USDT:USDT,DOGE/USDT:USDT,AVAX/USDT:USDT |
| 20 – < 62 | **cân bằng** | 0.5% | 2 | SOL/USDT:USDT,XRP/USDT:USDT,LINK/USDT:USDT + ADA/USDT:USDT,DOGE/USDT:USDT,AVAX/USDT:USDT |
| 62 – < 100 | **cân bằng + BTC** | 1.0% | 2 | BTC/USDT:USDT,SOL/USDT:USDT,XRP/USDT:USDT + ADA/USDT:USDT,DOGE/USDT:USDT,AVAX/USDT:USDT |
| 100 trở lên | **an toàn** ⬅ **hiện tại** | 1.0% | 4 | BTC/USDT:USDT,SOL/USDT:USDT,XRP/USDT:USDT + ADA/USDT:USDT,DOGE/USDT:USDT,LINK/USDT:USDT,AVAX/USDT:USDT |

_Mức đánh dấu ở trên tính theo **ví demo** — khi sang LIVE, `state_sync.py` sẽ áp đúng mức theo **ví thật** (risk%, MAX_POSITIONS, danh sách cặp)._

## Vị thế đang quản lý (4)

| Cặp | Hướng | qty | entry | SL | TP | partial | BE | mfe_R |
|---|---|---|---|---|---|---|---|---|
| ADA/USDT:USDT | LONG | 259.0 | 0.1322 | 0.116798 | 0.163004 | False | False | 0.0 |
| AERO/USDT:USDT | LONG | 202.0 | 0.3971 | 0.377306 | 0.436688 | False | False | 0.419 |
| ALGO/USDT:USDT | LONG | 554.1 | 0.10818 | 0.100962 | 0.122616 | False | False | 0.417 |
| ALT/USDT:USDT | LONG | 20833.0 | 0.0039 | 0.003708 | 0.004284 | False | False | 0.0 |

---

Làm mới: `python state_sync.py` · Kiến thức dài hạn: `CONTEXT.md` · Số liệu thô: `logs/state_snapshot.json`
