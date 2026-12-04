# STATE.md — trạng thái dự án (TỰ ĐỘNG SINH, ĐỪNG SỬA TAY)

> File này do `state_sync.py` sinh (định kỳ qua supervisor). Muốn đổi nội dung:
> sửa `state_sync.py` rồi chạy lại `python state_sync.py`. Ngữ cảnh dài hạn: `CONTEXT.md`.

- **Cập nhật**: 04/12/2026 11:28:45 · commit `90bce33`
- **Chế độ**: TESTNET (demo) · `DRY_RUN=False` · `LIVE_CONFIRM=False`
- **Bot**: pid `9196` · round `2645` · nhịp tim cách đây 166.1s (watchdog 360s) → ĐANG CHẠY
- **Ví demo**: 3272.06 USDT
- **Kill-switch**: bình thường

## Hiệu suất (journal: 3121 lệnh đóng, WR 41.24%, E(R) 0.2384, PnL -941.33$)

| Cửa sổ | n | WR% | PF(R) | PF($) | E(R) | PnL$ |
|---|---|---|---|---|---|---|
| 7 ngày | 33 | 51.52 | 2.229 | 1.474 | 0.2942 | 14.2 |
| 14 ngày | 58 | 53.45 | 3.047 | 2.417 | 0.5704 | 87.28 |
| 30 ngày | 195 | 46.67 | 2.187 | 1.402 | 0.3803 | 118.43 |

## Cổng sang LIVE

- `live_ready.py`: **HOAN THANH**
- `live_guard.py`: OK
- Tự động sang LIVE: **TẮT (`AUTO_LIVE_ARMED=false`)** · ĐÃ ĐỔI 1 LẦN

## Cấu hình rủi ro

- risk/lệnh `0.4%` · trần tổng `1.6%` · leverage `8` · MAX_POSITIONS `4` · trần size `1000.0` USDT
- Learner: 799 lần cập nhật trọng số · Hội đồng AI: **2 model**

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
| BR/USDT:USDT | SHORT | 109.0 | 0.3145 | 0.350932 | 0.241636 | False | False | 0.609 |
| GWEI/USDT:USDT | SHORT | 8130.0 | 0.009029 | 0.009521 | 0.008045 | False | False | 0.12 |
| TRX/USDT:USDT | SHORT | 263.0 | 0.28381 | 0.298972 | 0.253486 | False | False | 0.215 |
| XMR/USDT:USDT | SHORT | 0.105 | 338.43 | 376.430994 | 262.428012 | False | False | 0.219 |

---

Làm mới: `python state_sync.py` · Kiến thức dài hạn: `CONTEXT.md` · Số liệu thô: `logs/state_snapshot.json`
