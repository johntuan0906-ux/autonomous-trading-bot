# STATE.md — trạng thái dự án (TỰ ĐỘNG SINH, ĐỪNG SỬA TAY)

> File này do `state_sync.py` sinh (định kỳ qua supervisor). Muốn đổi nội dung:
> sửa `state_sync.py` rồi chạy lại `python state_sync.py`. Ngữ cảnh dài hạn: `CONTEXT.md`.

- **Cập nhật**: 03/01/2027 03:25:22 · commit `af2b8244`
- **Chế độ**: TESTNET (demo) · `DRY_RUN=False` · `LIVE_CONFIRM=False`
- **Bot**: pid `20724` · round `630` · nhịp tim cách đây 25.2s (watchdog 360s) → ĐANG CHẠY
- **Ví demo**: 4967.34 USDT
- **Kill-switch**: bình thường

## Hiệu suất (journal: 3203 lệnh đóng, WR 47.36%, E(R) 0.1963, PnL -2248.19$)

| Cửa sổ | n | WR% | PF(R) | PF($) | E(R) | PnL$ |
|---|---|---|---|---|---|---|
| 7 ngày | 10 | 60.0 | 1.844 | 1.827 | 0.3281 | 12.83 |
| 14 ngày | 20 | 45.0 | 0.762 | 0.793 | -0.1337 | -8.88 |
| 30 ngày | 32 | 53.12 | 1.171 | 1.229 | 0.0759 | 12.35 |

## Cổng sang LIVE

- `live_ready.py`: **CHUA HOAN THANH** — PF(R) cua so 14 ngay [lenh BOT] = 0.762 < 1.2; PF($) cua so 14 ngay [lenh BOT] = 0.793 < 1.1; PF(R) cua so 30 ngay [lenh BOT] = 1.036 < 1.2; PF($) cua so 30 ngay [lenh BOT] = 1.087 < 1.1
- `live_guard.py`: OK
- Tự động sang LIVE: **TẮT (`AUTO_LIVE_ARMED=false`)** · ĐÃ ĐỔI 1 LẦN

## Cấu hình rủi ro

- risk/lệnh `0.4%` · trần tổng `1.6%` · leverage `8` · MAX_POSITIONS `4` · trần size `1000.0` USDT
- Learner: 634 lần cập nhật trọng số · Hội đồng AI: **6 model**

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
| ACE/USDT:USDT | SHORT | 1124.0 | 0.0567 | 0.0566433 | 0.051715 | True | True | 1.122 |
| PENDLE/USDT:USDT | SHORT | 99.0 | 0.9027 | 0.939706 | 0.828988 | False | False | 0.149 |
| PYTH/USDT:USDT | SHORT | 1629.0 | 0.03696 | 0.039425 | 0.032059 | False | False | 0.677 |
| SKL/USDT:USDT | SHORT | 26923.0 | 0.002204 | 0.002201796 | 0.001996 | True | True | 1.337 |

---

Làm mới: `python state_sync.py` · Kiến thức dài hạn: `CONTEXT.md` · Số liệu thô: `logs/state_snapshot.json`
