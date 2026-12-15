# STATE.md — trạng thái dự án (TỰ ĐỘNG SINH, ĐỪNG SỬA TAY)

> File này do `state_sync.py` sinh (định kỳ qua supervisor). Muốn đổi nội dung:
> sửa `state_sync.py` rồi chạy lại `python state_sync.py`. Ngữ cảnh dài hạn: `CONTEXT.md`.

- **Cập nhật**: 15/12/2026 20:08:27 · commit `8df910d3`
- **Chế độ**: TESTNET (demo) · `DRY_RUN=False` · `LIVE_CONFIRM=False`
- **Bot**: pid `15324` · round `484` · nhịp tim cách đây 116.3s (watchdog 360s) → ĐANG CHẠY
- **Ví demo**: 5013.23 USDT
- **Kill-switch**: bình thường

## Hiệu suất (journal: 3139 lệnh đóng, WR 41.29%, E(R) 0.2386, PnL -920.45$)

| Cửa sổ | n | WR% | PF(R) | PF($) | E(R) | PnL$ |
|---|---|---|---|---|---|---|
| 7 ngày | 2 | 50.0 | 0.468 | 0.468 | -0.1694 | -1.36 |
| 14 ngày | 33 | 45.45 | 4.144 | 3.138 | 0.5007 | 41.38 |
| 30 ngày | 84 | 53.57 | 2.999 | 2.629 | 0.5034 | 131.75 |

## Cổng sang LIVE

- `live_ready.py`: **CHUA HOAN THANH** — PF(R) cua so 7 ngay = 0.468 < 1.2; PF($) cua so 7 ngay = 0.468 < 1.1
- `live_guard.py`: OK
- Tự động sang LIVE: **TẮT (`AUTO_LIVE_ARMED=false`)** · ĐÃ ĐỔI 1 LẦN

## Cấu hình rủi ro

- risk/lệnh `0.4%` · trần tổng `1.6%` · leverage `8` · MAX_POSITIONS `4` · trần size `1000.0` USDT
- Learner: 615 lần cập nhật trọng số · Hội đồng AI: **4 model**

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
| AKE/USDT:USDT | SHORT | 93023.0 | 0.0005099 | 0.0005093901 | 0.00045 | True | True | 1.728 |
| AVAX/USDT:USDT | SHORT | 7.0 | 5.446 | 5.956498 | 4.425004 | False | False | 0.033 |
| LTC/USDT:USDT | SHORT | 2.281 | 39.02 | 40.772924 | 35.514152 | False | False | 0.342 |
| USELESS/USDT:USDT | LONG | 699.0 | 0.0823 | 0.076582 | 0.093736 | False | False | 0.612 |

---

Làm mới: `python state_sync.py` · Kiến thức dài hạn: `CONTEXT.md` · Số liệu thô: `logs/state_snapshot.json`
