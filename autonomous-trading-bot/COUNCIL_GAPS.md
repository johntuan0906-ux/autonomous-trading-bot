# KE HOACH TU HOC CUA HOI DONG (tu sinh tu so lieu, khong phai y kien)

| # | Thieu hut | Do (hien tai -> can) | Tu lam |
|---|---|---|---|
| 1 | calibration | brier: 0.2794 -> <= 0.25 | co |

## calibration (high)
- Do: **brier = 0.2794** (can: <= 0.25)
- Can thu thap / lam:
  - [ ] >= 30 phieu co `confidence` VA co ket qua that
  - [ ] phan bo confidence theo khoang (calibration bins) de biet lech o dau
  - [ ] so mau `lessons_hint` (n) di kem moi phieu — de biet co bang chung hay khong
- Viec phai lam: giu `AGENT_CALIB_CAP=true`; do lai brier sau >= 30 phieu moi
- Tu lam duoc: CO
