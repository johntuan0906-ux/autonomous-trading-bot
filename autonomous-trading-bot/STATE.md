# STATE.md — trạng thái dự án (TỰ ĐỘNG SINH, ĐỪNG SỬA TAY)

> File này do `state_sync.py` sinh (định kỳ qua supervisor). Muốn đổi nội dung:
> sửa `state_sync.py` rồi chạy lại `python state_sync.py`. Ngữ cảnh dài hạn: `CONTEXT.md`.

- **Cập nhật**: 02/01/2027 03:55:02 · commit `7d196e1e`
- **Chế độ**: TESTNET (demo) · `DRY_RUN=False` · `LIVE_CONFIRM=False`
- **Bot**: pid `20724` · round `189` · nhịp tim cách đây 19.9s (watchdog 360s) → ĐANG CHẠY
- **Ví demo**: 4931.84 USDT
- **Kill-switch**: bình thường

## Hiệu suất (journal: 3198 lệnh đóng, WR 47.31%, E(R) 0.1952, PnL -2266.02$)

| Cửa sổ | n | WR% | PF(R) | PF($) | E(R) | PnL$ |
|---|---|---|---|---|---|---|
| 7 ngày | 5 | 40.0 | 0.554 | 0.583 | -0.2737 | -5.0 |
| 14 ngày | 15 | 33.33 | 0.298 | 0.321 | -0.4882 | -26.71 |
| 30 ngày | 44 | 54.55 | 1.543 | 1.238 | 0.2062 | 14.89 |

## Cổng sang LIVE

- `live_ready.py`: **CHUA HOAN THANH** — PF(R) cua so 7 ngay = 0.554 < 1.2; PF($) cua so 7 ngay = 0.583 < 1.1; PF(R) cua so 14 ngay = 0.298 < 1.2; PF($) cua so 14 ngay = 0.321 < 1.1; PF(R) cua so 30 ngay [lenh BOT] = 1.162 < 1.2; PF($) cua so 30 ngay [lenh BOT] = 1.094 < 1.1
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
| ALT/USDT:USDT | SHORT | 22573.0 | 0.00381 | 0.003983 | 0.003463 | False | False | 0.102 |
| PHA/USDT:USDT | SHORT | 4110.0 | 0.02828 | 0.029263 | 0.026343 | False | False | 0.112 |
| TIA/USDT:USDT | LONG | 226.0 | 0.2476 | 0.24784759999999997 | 0.271916 | True | True | 1.682 |

---

Làm mới: `python state_sync.py` · Kiến thức dài hạn: `CONTEXT.md` · Số liệu thô: `logs/state_snapshot.json`
