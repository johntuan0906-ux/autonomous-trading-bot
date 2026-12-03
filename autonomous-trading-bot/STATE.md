# STATE.md — trạng thái dự án (TỰ ĐỘNG SINH, ĐỪNG SỬA TAY)

> File này do `state_sync.py` sinh (định kỳ qua supervisor). Muốn đổi nội dung:
> sửa `state_sync.py` rồi chạy lại `python state_sync.py`. Ngữ cảnh dài hạn: `CONTEXT.md`.

- **Cập nhật**: 03/12/2026 16:58:24 · commit `5acfd16`
- **Chế độ**: TESTNET (demo) · `DRY_RUN=False` · `LIVE_CONFIRM=False`
- **Bot**: pid `9196` · round `2351` · nhịp tim cách đây 22.2s (watchdog 360s) → ĐANG CHẠY
- **Ví demo**: 3285.14 USDT
- **Kill-switch**: bình thường

## Hiệu suất (journal: 3114 lệnh đóng, WR 41.23%, E(R) 0.239, PnL -941.42$)

| Cửa sổ | n | WR% | PF(R) | PF($) | E(R) | PnL$ |
|---|---|---|---|---|---|---|
| 7 ngày | 28 | 53.57 | 2.396 | 1.563 | 0.3816 | 16.96 |
| 14 ngày | 52 | 55.77 | 3.261 | 2.531 | 0.6468 | 88.17 |
| 30 ngày | 190 | 46.32 | 2.145 | 1.324 | 0.381 | 100.14 |

## Cổng sang LIVE

- `live_ready.py`: **HOAN THANH**
- `live_guard.py`: OK
- Tự động sang LIVE: **TẮT (`AUTO_LIVE_ARMED=false`)** · ĐÃ ĐỔI 1 LẦN

## Cấu hình rủi ro

- risk/lệnh `0.4%` · trần tổng `1.6%` · leverage `8` · MAX_POSITIONS `4` · trần size `1000.0` USDT
- Learner: 797 lần cập nhật trọng số · Hội đồng AI: **2 model**

## Ngưỡng rủi ro theo ví THẬT (3 mức)

| Equity thật (USDT) | Mức | risk/lệnh | MAX_POS | Cặp |
|---|---|---|---|---|
| < 20 | **giảm lệnh** | 1.0% | 1 | SOL/USDT:USDT,XRP/USDT:USDT + ADA/USDT:USDT,DOGE/USDT:USDT,AVAX/USDT:USDT |
| 20 – < 62 | **cân bằng** | 0.5% | 2 | SOL/USDT:USDT,XRP/USDT:USDT,LINK/USDT:USDT + ADA/USDT:USDT,DOGE/USDT:USDT,AVAX/USDT:USDT |
| 62 – < 100 | **cân bằng + BTC** | 1.0% | 2 | BTC/USDT:USDT,SOL/USDT:USDT,XRP/USDT:USDT + ADA/USDT:USDT,DOGE/USDT:USDT,AVAX/USDT:USDT |
| 100 trở lên | **an toàn** ⬅ **hiện tại** | 1.0% | 4 | BTC/USDT:USDT,SOL/USDT:USDT,XRP/USDT:USDT + ADA/USDT:USDT,DOGE/USDT:USDT,LINK/USDT:USDT,AVAX/USDT:USDT |

_Mức đánh dấu ở trên tính theo **ví demo** — khi sang LIVE, `state_sync.py` sẽ áp đúng mức theo **ví thật** (risk%, MAX_POSITIONS, danh sách cặp)._

## Vị thế đang quản lý (6)

| Cặp | Hướng | qty | entry | SL | TP | partial | BE | mfe_R |
|---|---|---|---|---|---|---|---|---|
| APR/USDT:USDT | LONG | 1722.0 | 0.02969 | 0.027368 | 0.034334 | False | False | 0.909 |
| DOT/USDT:USDT | SHORT | 0.1 | 0.6595 | 0.6588404999999999 | 0.614584 | True | True | 1.741 |
| LDO/USDT:USDT | SHORT | 359.0 | 0.2246 | 0.235724 | 0.202352 | False | False | 0.728 |
| MAGIC/USDT:USDT | SHORT | 1010.1 | 0.064 | 0.06796 | 0.05608 | False | False | 0.202 |
| MUBARAK/USDT:USDT | SHORT | 2732.0 | 0.02203 | 0.023494 | 0.019102 | False | False | 0.116 |
| S/USDT:USDT | SHORT | 1.0 | 0.0277 | 0.02736 | 0.02178 | False | False | 0.0 |

---

Làm mới: `python state_sync.py` · Kiến thức dài hạn: `CONTEXT.md` · Số liệu thô: `logs/state_snapshot.json`
