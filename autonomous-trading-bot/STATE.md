# STATE.md — trạng thái dự án (TỰ ĐỘNG SINH, ĐỪNG SỬA TAY)

> File này do `state_sync.py` sinh (định kỳ qua supervisor). Muốn đổi nội dung:
> sửa `state_sync.py` rồi chạy lại `python state_sync.py`. Ngữ cảnh dài hạn: `CONTEXT.md`.

- **Cập nhật**: 23/12/2026 05:05:00 · commit `466cc48e`
- **Chế độ**: TESTNET (demo) · `DRY_RUN=False` · `LIVE_CONFIRM=False`
- **Bot**: pid `13704` · round `301` · nhịp tim cách đây 125.4s (watchdog 360s) → ĐANG CHẠY
- **Ví demo**: 4995.43 USDT
- **Kill-switch**: bình thường

## Hiệu suất (journal: 3144 lệnh đóng, WR 41.22%, E(R) 0.2375, PnL -929.35$)

| Cửa sổ | n | WR% | PF(R) | PF($) | E(R) | PnL$ |
|---|---|---|---|---|---|---|
| 7 ngày | 4 | 0.0 | 0.591 | 0.615 | -0.3367 | -4.87 |
| 14 ngày | 7 | 14.29 | 0.454 | 0.467 | -0.3849 | -10.26 |
| 30 ngày | 68 | 47.06 | 1.68 | 1.444 | 0.2324 | 40.04 |

## Cổng sang LIVE

- `live_ready.py`: **CHUA HOAN THANH** — PF(R) cua so 7 ngay = 0.591 < 1.2; PF($) cua so 7 ngay = 0.615 < 1.1; PF(R) cua so 14 ngay = 0.454 < 1.2; PF($) cua so 14 ngay = 0.467 < 1.1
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
| CAKE/USDT:USDT | LONG | 61.0 | 1.4578 | 1.393264 | 1.586872 | False | False | 0.138 |
| CTSI/USDT:USDT | LONG | 5698.0 | 0.01677 | 0.016068 | 0.018174 | False | False | 0.199 |
| Q/USDT:USDT | SHORT | 4535.0 | 0.02285 | 0.023732 | 0.021086 | False | False | 0.522 |
| XLM/USDT:USDT | LONG | 555.0 | 0.11356 | 0.106354 | 0.127972 | False | False | 0.362 |

---

Làm mới: `python state_sync.py` · Kiến thức dài hạn: `CONTEXT.md` · Số liệu thô: `logs/state_snapshot.json`
