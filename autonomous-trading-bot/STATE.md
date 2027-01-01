# STATE.md — trạng thái dự án (TỰ ĐỘNG SINH, ĐỪNG SỬA TAY)

> File này do `state_sync.py` sinh (định kỳ qua supervisor). Muốn đổi nội dung:
> sửa `state_sync.py` rồi chạy lại `python state_sync.py`. Ngữ cảnh dài hạn: `CONTEXT.md`.

- **Cập nhật**: 01/01/2027 07:17:05 · commit `fdb16986`
- **Chế độ**: TESTNET (demo) · `DRY_RUN=False` · `LIVE_CONFIRM=False`
- **Bot**: pid `25168` · round `1159` · nhịp tim cách đây 23.4s (watchdog 360s) → ĐANG CHẠY
- **Ví demo**: 4933.24 USDT
- **Kill-switch**: bình thường

## Hiệu suất (journal: 3197 lệnh đóng, WR 47.33%, E(R) 0.1955, PnL -2262.11$)

| Cửa sổ | n | WR% | PF(R) | PF($) | E(R) | PnL$ |
|---|---|---|---|---|---|---|
| 7 ngày | 5 | 40.0 | 0.547 | 0.685 | -0.2817 | -3.21 |
| 14 ngày | 14 | 35.71 | 0.33 | 0.356 | -0.4501 | -22.8 |
| 30 ngày | 49 | 51.02 | 1.523 | 1.229 | 0.1825 | 14.61 |

## Cổng sang LIVE

- `live_ready.py`: **CHUA HOAN THANH** — PF(R) cua so 7 ngay = 0.547 < 1.2; PF($) cua so 7 ngay = 0.685 < 1.1; PF(R) cua so 14 ngay = 0.330 < 1.2; PF($) cua so 14 ngay = 0.356 < 1.1; PF(R) cua so 30 ngay [lenh BOT] = 1.159 < 1.2; PF($) cua so 30 ngay [lenh BOT] = 1.088 < 1.1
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
| LAB/USDT:USDT | SHORT | 3153.7 | 0.02117 | 0.022385 | 0.018769 | False | False | 0.856 |
| TIA/USDT:USDT | LONG | 322.0 | 0.2476 | 0.235292 | 0.271916 | False | False | 0.819 |

---

Làm mới: `python state_sync.py` · Kiến thức dài hạn: `CONTEXT.md` · Số liệu thô: `logs/state_snapshot.json`
