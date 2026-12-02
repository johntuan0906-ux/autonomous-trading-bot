# STATE.md — trạng thái dự án (TỰ ĐỘNG SINH, ĐỪNG SỬA TAY)

> File này do `state_sync.py` sinh (định kỳ qua supervisor). Muốn đổi nội dung:
> sửa `state_sync.py` rồi chạy lại `python state_sync.py`. Ngữ cảnh dài hạn: `CONTEXT.md`.

- **Cập nhật**: 02/12/2026 18:58:06 · commit `8949f5c`
- **Chế độ**: TESTNET (demo) · `DRY_RUN=False` · `LIVE_CONFIRM=False`
- **Bot**: pid `9196` · round `2000` · nhịp tim cách đây 91.4s (watchdog 360s) → ĐANG CHẠY
- **Ví demo**: 3257.58 USDT
- **Kill-switch**: bình thường

## Hiệu suất (journal: 3104 lệnh đóng, WR 41.24%, E(R) 0.2358, PnL -964.33$)

| Cửa sổ | n | WR% | PF(R) | PF($) | E(R) | PnL$ |
|---|---|---|---|---|---|---|
| 7 ngày | 22 | 54.55 | 0.727 | 0.74 | -0.1327 | -10.96 |
| 14 ngày | 42 | 59.52 | 2.454 | 2.133 | 0.5106 | 65.27 |
| 30 ngày | 182 | 46.7 | 1.95 | 1.267 | 0.3347 | 85.81 |

## Cổng sang LIVE

- `live_ready.py`: **CHUA HOAN THANH** — PF(R) cua so 7 ngay [lenh BOT] = 0.669 < 1.2; PF($) cua so 7 ngay [lenh BOT] = 0.676 < 1.1
- `live_guard.py`: OK
- Tự động sang LIVE: **TẮT (`AUTO_LIVE_ARMED=false`)** · ĐÃ ĐỔI 1 LẦN

## Cấu hình rủi ro

- risk/lệnh `0.4%` · trần tổng `1.6%` · leverage `8` · MAX_POSITIONS `4` · trần size `1000.0` USDT
- Learner: 794 lần cập nhật trọng số · Hội đồng AI: **3 model**

## Ngưỡng rủi ro theo ví THẬT (3 mức)

| Equity thật (USDT) | Mức | risk/lệnh | MAX_POS | Cặp |
|---|---|---|---|---|
| < 20 | **giảm lệnh** | 1.0% | 1 | SOL/USDT:USDT,XRP/USDT:USDT + ADA/USDT:USDT,DOGE/USDT:USDT,AVAX/USDT:USDT |
| 20 – < 62 | **cân bằng** | 0.5% | 2 | SOL/USDT:USDT,XRP/USDT:USDT,LINK/USDT:USDT + ADA/USDT:USDT,DOGE/USDT:USDT,AVAX/USDT:USDT |
| 62 – < 100 | **cân bằng + BTC** | 1.0% | 2 | BTC/USDT:USDT,SOL/USDT:USDT,XRP/USDT:USDT + ADA/USDT:USDT,DOGE/USDT:USDT,AVAX/USDT:USDT |
| 100 trở lên | **an toàn** ⬅ **hiện tại** | 1.0% | 4 | BTC/USDT:USDT,SOL/USDT:USDT,XRP/USDT:USDT + ADA/USDT:USDT,DOGE/USDT:USDT,LINK/USDT:USDT,AVAX/USDT:USDT |

_Mức đánh dấu ở trên tính theo **ví demo** — khi sang LIVE, `state_sync.py` sẽ áp đúng mức theo **ví thật** (risk%, MAX_POSITIONS, danh sách cặp)._

## Vị thế đang quản lý (5)

| Cặp | Hướng | qty | entry | SL | TP | partial | BE | mfe_R |
|---|---|---|---|---|---|---|---|---|
| ACE/USDT:USDT | LONG | 1.0 | 0.0808 | 0.075394 | 0.089812 | False | False | 0.0 |
| APR/USDT:USDT | LONG | 1722.0 | 0.02969 | 0.027368 | 0.034334 | False | False | 0.689 |
| STRK/USDT:USDT | SHORT | 3944.7 | 0.0265 | 0.027514 | 0.024472 | False | False | 0.0 |
| TRB/USDT:USDT | LONG | 7.1 | 13.449 | 12.888498 | 14.570004 | False | False | 0.141 |
| VVV/USDT:USDT | SHORT | 3.78 | 24.705 | 25.761102 | 22.592796 | False | False | 0.365 |

---

Làm mới: `python state_sync.py` · Kiến thức dài hạn: `CONTEXT.md` · Số liệu thô: `logs/state_snapshot.json`
