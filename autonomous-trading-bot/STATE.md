# STATE.md — trạng thái dự án (TỰ ĐỘNG SINH, ĐỪNG SỬA TAY)

> File này do `state_sync.py` sinh (định kỳ qua supervisor). Muốn đổi nội dung:
> sửa `state_sync.py` rồi chạy lại `python state_sync.py`. Ngữ cảnh dài hạn: `CONTEXT.md`.

- **Cập nhật**: 15/12/2026 13:08:24 · commit `81ee4b64`
- **Chế độ**: TESTNET (demo) · `DRY_RUN=False` · `LIVE_CONFIRM=False`
- **Bot**: pid `15324` · round `367` · nhịp tim cách đây 163.9s (watchdog 360s) → ĐANG CHẠY
- **Ví demo**: 5017.26 USDT
- **Kill-switch**: bình thường

## Hiệu suất (journal: 3138 lệnh đóng, WR 41.27%, E(R) 0.2386, PnL -921.64$)

| Cửa sổ | n | WR% | PF(R) | PF($) | E(R) | PnL$ |
|---|---|---|---|---|---|---|
| 7 ngày | 1 | 0.0 | 0.0 | 0.0 | -0.6365 | -2.55 |
| 14 ngày | 34 | 47.06 | 4.173 | 3.169 | 0.4904 | 41.98 |
| 30 ngày | 87 | 50.57 | 2.656 | 2.494 | 0.4525 | 126.68 |

## Cổng sang LIVE

- `live_ready.py`: **CHUA HOAN THANH** — PF(R) cua so 7 ngay = 0.000 < 1.2; PF($) cua so 7 ngay = 0.000 < 1.1
- `live_guard.py`: OK
- Tự động sang LIVE: **TẮT (`AUTO_LIVE_ARMED=false`)** · ĐÃ ĐỔI 1 LẦN

## Cấu hình rủi ro

- risk/lệnh `0.4%` · trần tổng `1.6%` · leverage `8` · MAX_POSITIONS `4` · trần size `1000.0` USDT
- Learner: 614 lần cập nhật trọng số · Hội đồng AI: **4 model**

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
| AERO/USDT:USDT | SHORT | 244.58 | 0.3255 | 0.32517450000000003 | 0.302604 | True | True | 1.039 |
| AKE/USDT:USDT | SHORT | 93023.0 | 0.0005099 | 0.0005093901 | 0.00045 | True | True | 1.671 |
| LTC/USDT:USDT | SHORT | 2.281 | 39.02 | 40.772924 | 35.514152 | False | False | 0.011 |
| MANTA/USDT:USDT | SHORT | 2607.01 | 0.0289 | 0.0288711 | 0.026752 | True | True | 1.769 |
| NIL/USDT:USDT | SHORT | 2276.4 | 0.0353 | 0.035264699999999996 | 0.03284 | True | True | 1.545 |

---

Làm mới: `python state_sync.py` · Kiến thức dài hạn: `CONTEXT.md` · Số liệu thô: `logs/state_snapshot.json`
