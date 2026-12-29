# STATE.md — trạng thái dự án (TỰ ĐỘNG SINH, ĐỪNG SỬA TAY)

> File này do `state_sync.py` sinh (định kỳ qua supervisor). Muốn đổi nội dung:
> sửa `state_sync.py` rồi chạy lại `python state_sync.py`. Ngữ cảnh dài hạn: `CONTEXT.md`.

- **Cập nhật**: 30/12/2026 05:16:31 · commit `f15d96d6`
- **Chế độ**: TESTNET (demo) · `DRY_RUN=False` · `LIVE_CONFIRM=False`
- **Bot**: pid `25168` · round `215` · nhịp tim cách đây 26.0s (watchdog 360s) → ĐANG CHẠY
- **Ví demo**: 4988.14 USDT
- **Kill-switch**: bình thường

## Hiệu suất (journal: 3195 lệnh đóng, WR 47.32%, E(R) 0.1956, PnL -2263.68$)

| Cửa sổ | n | WR% | PF(R) | PF($) | E(R) | PnL$ |
|---|---|---|---|---|---|---|
| 7 ngày | 9 | 44.44 | 0.331 | 0.379 | -0.3855 | -11.54 |
| 14 ngày | 14 | 35.71 | 0.38 | 0.413 | -0.4256 | -20.98 |
| 30 ngày | 58 | 55.17 | 1.467 | 1.208 | 0.1554 | 15.07 |

## Cổng sang LIVE

- `live_ready.py`: **CHUA HOAN THANH** — PF(R) cua so 7 ngay = 0.331 < 1.2; PF($) cua so 7 ngay = 0.379 < 1.1; PF(R) cua so 14 ngay = 0.380 < 1.2; PF($) cua so 14 ngay = 0.413 < 1.1; PF(R) cua so 30 ngay [lenh BOT] = 1.106 < 1.2; PF($) cua so 30 ngay [lenh BOT] = 1.042 < 1.1
- `live_guard.py`: OK
- Tự động sang LIVE: **TẮT (`AUTO_LIVE_ARMED=false`)** · ĐÃ ĐỔI 1 LẦN

## Cấu hình rủi ro

- risk/lệnh `0.4%` · trần tổng `1.6%` · leverage `8` · MAX_POSITIONS `4` · trần size `1000.0` USDT
- Learner: 632 lần cập nhật trọng số · Hội đồng AI: **3 model**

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
| ADA/USDT:USDT | LONG | 259.0 | 0.1334 | 0.116798 | 0.163004 | False | False | 0.036 |
| ALGO/USDT:USDT | LONG | 387.9 | 0.10818 | 0.10828818 | 0.122616 | True | True | 1.094 |
| LAB/USDT:USDT | SHORT | 3153.7 | 0.02117 | 0.022385 | 0.018769 | False | False | 0.797 |
| VTHO/USDT:USDT | SHORT | 196489.0 | 0.000374 | 0.000394 | 0.000334 | False | False | 0.438 |

---

Làm mới: `python state_sync.py` · Kiến thức dài hạn: `CONTEXT.md` · Số liệu thô: `logs/state_snapshot.json`
