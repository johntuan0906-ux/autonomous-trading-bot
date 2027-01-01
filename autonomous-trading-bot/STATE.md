# STATE.md — trạng thái dự án (TỰ ĐỘNG SINH, ĐỪNG SỬA TAY)

> File này do `state_sync.py` sinh (định kỳ qua supervisor). Muốn đổi nội dung:
> sửa `state_sync.py` rồi chạy lại `python state_sync.py`. Ngữ cảnh dài hạn: `CONTEXT.md`.

- **Cập nhật**: 02/01/2027 06:25:04 · commit `0ef79d69`
- **Chế độ**: TESTNET (demo) · `DRY_RUN=False` · `LIVE_CONFIRM=False`
- **Bot**: pid `20724` · round `236` · nhịp tim cách đây 19.5s (watchdog 360s) → ĐANG CHẠY
- **Ví demo**: 4949.61 USDT
- **Kill-switch**: bình thường

## Hiệu suất (journal: 3199 lệnh đóng, WR 47.33%, E(R) 0.1952, PnL -2264.48$)

| Cửa sổ | n | WR% | PF(R) | PF($) | E(R) | PnL$ |
|---|---|---|---|---|---|---|
| 7 ngày | 6 | 50.0 | 0.681 | 0.712 | -0.1631 | -3.45 |
| 14 ngày | 16 | 37.5 | 0.335 | 0.36 | -0.4333 | -25.17 |
| 30 ngày | 45 | 55.56 | 1.566 | 1.262 | 0.2103 | 16.43 |

## Cổng sang LIVE

- `live_ready.py`: **CHUA HOAN THANH** — PF(R) cua so 7 ngay = 0.681 < 1.2; PF($) cua so 7 ngay = 0.712 < 1.1; PF(R) cua so 14 ngay = 0.335 < 1.2; PF($) cua so 14 ngay = 0.360 < 1.1; PF(R) cua so 30 ngay [lenh BOT] = 1.186 < 1.2
- `live_guard.py`: OK
- Tự động sang LIVE: **TẮT (`AUTO_LIVE_ARMED=false`)** · ĐÃ ĐỔI 1 LẦN

## Cấu hình rủi ro

- risk/lệnh `0.4%` · trần tổng `1.6%` · leverage `8` · MAX_POSITIONS `4` · trần size `1000.0` USDT
- Learner: 632 lần cập nhật trọng số · Hội đồng AI: **6 model**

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
| ALT/USDT:USDT | SHORT | 22573.0 | 0.00381 | 0.003983 | 0.003463 | False | False | 0.668 |
| NIL/USDT:USDT | SHORT | 3139.4 | 0.0337 | 0.034896 | 0.031308 | False | False | 0.836 |
| PHA/USDT:USDT | SHORT | 2877.0 | 0.02828 | 0.02825172 | 0.026343 | True | True | 1.342 |

---

Làm mới: `python state_sync.py` · Kiến thức dài hạn: `CONTEXT.md` · Số liệu thô: `logs/state_snapshot.json`
