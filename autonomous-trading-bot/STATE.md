# STATE.md — trạng thái dự án (TỰ ĐỘNG SINH, ĐỪNG SỬA TAY)

> File này do `state_sync.py` sinh (định kỳ qua supervisor). Muốn đổi nội dung:
> sửa `state_sync.py` rồi chạy lại `python state_sync.py`. Ngữ cảnh dài hạn: `CONTEXT.md`.

- **Cập nhật**: 23/12/2026 02:34:58 · commit `8387d8a1`
- **Chế độ**: TESTNET (demo) · `DRY_RUN=False` · `LIVE_CONFIRM=False`
- **Bot**: pid `13704` · round `259` · nhịp tim cách đây 175.6s (watchdog 360s) → ĐANG CHẠY
- **Ví demo**: 5012.07 USDT
- **Kill-switch**: bình thường

## Hiệu suất (journal: 3142 lệnh đóng, WR 41.25%, E(R) 0.2383, PnL -921.0$)

| Cửa sổ | n | WR% | PF(R) | PF($) | E(R) | PnL$ |
|---|---|---|---|---|---|---|
| 7 ngày | 3 | 0.0 | 0.879 | 0.933 | -0.0893 | -0.56 |
| 14 ngày | 5 | 20.0 | 0.787 | 0.824 | -0.1213 | -1.91 |
| 30 ngày | 66 | 48.48 | 1.845 | 1.591 | 0.2711 | 48.39 |

## Cổng sang LIVE

- `live_ready.py`: **CHUA HOAN THANH** — PF(R) cua so 7 ngay = 0.879 < 1.2; PF($) cua so 7 ngay = 0.933 < 1.1; PF(R) cua so 14 ngay = 0.787 < 1.2; PF($) cua so 14 ngay = 0.824 < 1.1
- `live_guard.py`: OK
- Tự động sang LIVE: **TẮT (`AUTO_LIVE_ARMED=false`)** · ĐÃ ĐỔI 1 LẦN

## Cấu hình rủi ro

- risk/lệnh `0.4%` · trần tổng `1.6%` · leverage `8` · MAX_POSITIONS `4` · trần size `1000.0` USDT
- Learner: 616 lần cập nhật trọng số · Hội đồng AI: **4 model**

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
| PENGU/USDT:USDT | SHORT | 35087.0 | 0.003129 | 0.003243 | 0.002901 | False | False | 0.965 |
| Q/USDT:USDT | SHORT | 4535.0 | 0.02285 | 0.023732 | 0.021086 | False | False | 0.522 |
| RIVER/USDT:USDT | SHORT | 76.9 | 1.017 | 1.069014 | 0.912972 | False | False | 0.558 |
| SKY/USDT:USDT | SHORT | 2398.0 | 0.04318 | 0.044848 | 0.039844 | False | False | 0.947 |

---

Làm mới: `python state_sync.py` · Kiến thức dài hạn: `CONTEXT.md` · Số liệu thô: `logs/state_snapshot.json`
