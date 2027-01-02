# STATE.md — trạng thái dự án (TỰ ĐỘNG SINH, ĐỪNG SỬA TAY)

> File này do `state_sync.py` sinh (định kỳ qua supervisor). Muốn đổi nội dung:
> sửa `state_sync.py` rồi chạy lại `python state_sync.py`. Ngữ cảnh dài hạn: `CONTEXT.md`.

- **Cập nhật**: 02/01/2027 13:25:10 · commit `d9d1d19d`
- **Chế độ**: TESTNET (demo) · `DRY_RUN=False` · `LIVE_CONFIRM=False`
- **Bot**: pid `20724` · round `368` · nhịp tim cách đây 48.1s (watchdog 360s) → ĐANG CHẠY
- **Ví demo**: 4968.87 USDT
- **Kill-switch**: bình thường

## Hiệu suất (journal: 3202 lệnh đóng, WR 47.35%, E(R) 0.1959, PnL -2254.71$)

| Cửa sổ | n | WR% | PF(R) | PF($) | E(R) | PnL$ |
|---|---|---|---|---|---|---|
| 7 ngày | 9 | 55.56 | 1.415 | 1.407 | 0.1792 | 6.32 |
| 14 ngày | 19 | 42.11 | 0.614 | 0.641 | -0.2285 | -15.39 |
| 30 ngày | 43 | 51.16 | 1.128 | 1.197 | 0.0522 | 13.06 |

## Cổng sang LIVE

- `live_ready.py`: **CHUA HOAN THANH** — PF(R) cua so 14 ngay = 0.614 < 1.2; PF($) cua so 14 ngay = 0.641 < 1.1; PF(R) cua so 30 ngay [lenh BOT] = 1.013 < 1.2; PF($) cua so 30 ngay [lenh BOT] = 1.062 < 1.1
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
| ACE/USDT:USDT | SHORT | 1605.0 | 0.0567 | 0.059192 | 0.051715 | False | False | 0.161 |
| ALT/USDT:USDT | SHORT | 15802.0 | 0.00381 | 0.00380619 | 0.003463 | True | True | 1.445 |
| PYTH/USDT:USDT | SHORT | 1629.0 | 0.03696 | 0.039425 | 0.032059 | False | False | 0.223 |
| SKL/USDT:USDT | SHORT | 38461.0 | 0.002204 | 0.002307 | 0.001996 | False | False | 0.454 |

---

Làm mới: `python state_sync.py` · Kiến thức dài hạn: `CONTEXT.md` · Số liệu thô: `logs/state_snapshot.json`
