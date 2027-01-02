# CONTEXT.md — Ngữ cảnh hiện tại của dự án (đọc file này ĐẦU TIÊN)

> **Mục đích**: một chỗ duy nhất ghi *trạng thái + kiến thức đã kiểm chứng* của dự án, để khi mở lại VS Code / mở phiên chat mới (người hoặc AI) là **nhớ lại ngay**, không phải suy đoán lại.
> **Quy tắc vàng**: mọi con số ở đây **có ngày** và **kèm lệnh tự kiểm chứng**. Số liệu hiệu suất thay đổi mỗi ngày → chạy lại lệnh ở §3 trước khi kết luận.
> **Lịch sử** (tháng 10 → tháng 12/2026: từng lớp lỗi, số đo, phiếu hội đồng) nằm nguyên văn trong `CONTEXT_ARCHIVE.md`. Không cần đọc trước; tra khi cần: `grep -n "B-044" CONTEXT_ARCHIVE.md`, hoặc `python tools/bug_catalog.py --code B-044`.

---

## 0. Khôi phục ngữ cảnh trong 60 giây (dành cho phiên AI mới)

**Quyết định của người vận hành đang có hiệu lực** (muốn đổi thì hỏi lại, đừng tự đổi):
- Lệnh nào của bot cũng phải có SL/TP trên sàn (28/12, `B-118` → `B-125`).
- Nguồn khác giao dịch trên cùng tài khoản thì để yên, trùng cặp thì bot vào cặp khác (23/12, `B-089`). Lệnh không mang mã `glow…` thì không đụng đến, kể cả khi gắn lên vị thế của bot (01/01/2027, `B-126`).
- SL 6×ATR, TP 12×ATR (chốt 24/12). SL/TP theo giá mark chỉ ở TESTNET (27/12, `B-114`).
- Không tăng `MAX_POSITIONS` của LIVE và trần tổng rủi ro 1,6% của TESTNET (`H-20261106-004`).
- Kill-switch: TESTNET tự gỡ sau 1 giờ. LIVE không tự gỡ theo giờ: chỉ người vận hành gỡ, hoặc cơ chế tự mở khi đủ 7 chốt (28/12, `B-115`, `B-116`).
- Giữ bật `AUTO_SYNC_LIVE_PARITY` và `AUTO_RESUME_ATB_LIVE` trên TESTNET (28/12). Mọi sửa tay trong `atb-live/` cần người vận hành xác nhận trong phiên chat đó.
- Copilot và Antigravity chỉ sửa code trên bản sao, trong `C:\CopilotWork` và `C:\AntigravityWork` (skill `giao-copilot`, `giao-antigravity`): không thấy `.env`, không chạy lệnh, không vào thư mục TESTNET hay LIVE. Bài phải được đọc và test xanh mới đưa vào TESTNET (02/01/2027).

**Công cụ của bot thôi xóa lệnh của nguồn khác (01/01/2027, `B-126`)**:
- Nguồn khác gắn SL/TP riêng (`q13g_`/`q13h_`, theo giá khớp) lên vị thế của bot ở TESTNET. Bộ soi 10 phút một lần tưởng là lệnh trùng nên tự xóa, họ lại đặt: 2.914 lệnh từ 26/12 đến 15:10 ngày 01/01 trên 6 cặp. Nay chỉ gom và hủy lệnh mã `glow…`; lượt soi 15:20 không xóa lệnh nào.
- Bộ soi chạy từ thư mục TESTNET cho cả hai bot nên có hiệu lực ngay, cả với LIVE. Phần trong `exchange.py` (hủy lệnh khi đóng, đọc SL/TP) cần khởi động lại bot; LIVE còn cần đồng bộ code.
- Hệ quả đã biết: lệnh của họ nay nằm lại lâu dài, có thể đóng vị thế của bot sớm (ADA vào 0,1334 có chốt lời lạ ở 0,1336). Khi chấm một lệnh TESTNET phải xem mã lệnh nào đã đóng nó.

**Lệnh của bot luôn phải có SL/TP: bảy chỗ hở đã vá (29/12/2026, `B-118` → `B-124`)**:
- Người vận hành yêu cầu ngày 28/12. Lúc rà, cả 4 vị thế của bot đủ SL/TP và đường bình thường vẫn tốt; chỗ hở nằm ở lúc có lỗi, và đã gây hại thật: LIVE 20/11 có 4 vị thế không SL trong 1 giờ 44 phút, TESTNET 29/12 09:58 bot quên 4 lệnh đang mở (SL/TP còn trên sàn) vì sàn không trả vị thế trong khoảng 3 phút, TESTNET có 20 cặp để lại phần dư không SL/TP mà không lệnh nào đóng được (19 cặp dư đúng 1 bước khối lượng).
- Mở lệnh: ghi `managed_state.json` trước khi gửi, SL/TP ngay sau khi khớp, thử 3 lượt; sàn không nhận SL thì đóng lệnh ngay và nghỉ mở lệnh mới 30 phút (`NO_SL`). Đóng lệnh: chỉ xóa sổ sách và hủy SL/TP khi sàn xác nhận đã đóng. Không đọc được vị thế, hoặc vị thế biến mất mà không có lệnh khớp nào đóng nó: giữ sổ sách, không mở lệnh mới, mỗi phút đọc lại (10 phút sau mới tin).
- SL/TP được soi mỗi 60 giây, cả lúc nghỉ giữa hai vòng, lúc kill-switch ngắt và lúc LIVE bị interlock chặn mà còn vị thế.
- Nguồn khác vào ngược chiều đúng cặp bot vừa đóng (`B-124`): trước đây bot nhận nhầm, hủy cắt lỗ rồi đóng lệnh của họ; nay so cả chiều và chỉ hủy đúng lệnh của mình.
- Bot quên lệnh đang mở thì nay có báo (`B-125`): sự cố 09:58 ở trên kéo dài gần 8 giờ vì không công cụ nào nói ra. Bộ soi 10 phút một lần giờ so lệnh mã `glow…` trên sàn với `managed_state.json`, lệch là báo Telegram. Chỉ báo, không tự nhận lại; cách trả lại sổ sách ở `OPERATIONS.md`.
- `B-123` là gốc của phần lớn "bụi": chốt 30% của 20.833 ALT là 6.249,9 nhưng sàn chỉ đóng 6.249, sổ sách trừ 6.249,9 nên SL/TP đặt thiếu 1 hợp đồng. Nay trừ đúng số sàn đã đóng.
- `main.py` chỉ còn chạy thử (`DRY_RUN=true`), vì đường cũ này mở lệnh mà không canh SL/TP. Test: `tests/test_always_protected.py` chạy code thật trên sàn giả ở mức API ccxt.

**TESTNET tự gỡ kill-switch sau 1 giờ; cơ chế tự mở LIVE không gỡ lại trong cùng ngày (28/12/2026, `B-115` + `B-116` + `B-117`)**:
- Người vận hành yêu cầu ngày 28/12, thay quyết định `KILL_AUTO_RESET_HOURS=0` ngày 23/12, **chỉ cho TESTNET**. Đặt `.env` thôi chưa đủ: `auto_reset` chỉ được gọi trong `kill.check`, mà vòng MONITOR-ONLY không gọi `check`. Nay `monitor_only_loop` tự gọi, mốc lại theo vốn thật, lưu file và báo Telegram. LIVE luôn coi là 0 giờ (`bot.py`), kể cả khi `.env` của LIVE đặt khác.
- `auto_resume_live_when_ready()`: LIVE bị ngắt trong ngày UTC nào thì sớm nhất ngày UTC sau mới được xét mở. Trước đây 30 phút sau đã gỡ và lặp lại được, nên trần lỗ 6%/ngày mất tác dụng. TESTNET vừa tự gỡ trong 24 giờ thì chốt 2 vẫn coi là chưa sạch.
- `B-117`: bot vừa bật lên mà sàn không trả số dư thì `BALANCE_USDT=1000` bị dùng làm mốc lỗ ngày và cỡ lệnh (vốn thật TESTNET khoảng 4.700, LIVE khoảng 45). Nay mọi lần đọc vốn đi qua `turbo_demo.sync_equity`; chưa biết vốn thật thì giữ mốc cũ và không mở lệnh mới. Tìm ra khi diễn tập cả chuỗi ngắt, chờ 1 giờ, tự gỡ, giao dịch lại bằng `turbo_demo.main()` với sàn giả; chưa thấy xảy ra thật.
- LIVE vẫn chưa tự vào lệnh được dù đủ 7 chốt: interlock của chính LIVE đòi PF(R) từ 1,05, đo ngày 28/12 là 0,892 trên 373 lệnh (`cd ..\atb-live; python live_guard.py`).

**Tự động hoá 3 hạng mục vận hành + hook tự kích hoạt `01/01/2027` (28/12/2026)**:
- **Đồng bộ parity & tự gỡ `MONITOR-ONLY` an toàn (`tools/auto_live_ops.py` + `state_sync.py` + `config.py`)**:
  - `AUTO_SYNC_LIVE_PARITY=true` trên TESTNET: `sync_verified_live_parity()` kiểm 3 cổng fail-closed (git tracked sạch trừ `STATE.md`, `logs/verify_receipt.json` hợp lệ, sàn LIVE phẳng `0` vị thế / `0` lệnh chờ) rồi đồng bộ code/tests/tools/golden/scorecard/security/notebooks/docs sang `atb-live/` (giữ nguyên `atb-live/tools/agent_workflow.py`, `tests/test_agent_workflow.py`, `.env*`, `logs/*`, `LESSONS.md`, `STATE.md`, và giữ dòng `tools/agent_workflow.py` trong `atb-live/OPERATIONS.md`); nếu có `.py` đổi sẽ dừng supervisor/child cũ và chạy `schtasks /Run /TN "ATB-Supervisor-Live"`.
  - `AUTO_RESUME_ATB_LIVE=true` trên TESTNET (giữ `AUTO_LIVE_ARMED=false`): `auto_resume_live_when_ready()` chỉ gỡ `atb-live/logs/risk_state.json` (backup `.bak-autoresume-<ts>`, ghi `.auto_live_resumed.json`, tự đóng `KILL-SWITCH` trong `ops_questions.json`, gửi Telegram) khi qua đủ **7 chốt fail-closed**: armed + `tripped: true` chưa resume cùng `trip_ts`, TESTNET `live_ready` + `strict_live_ready_status(min_bot_trades=20)` + `live_guard` + kill-switch sạch, 100% `.py` code parity, BTC 1h ATR% `< max_atr_pct`, LIVE phẳng trên sàn, và `real_equity_health` `>= 4/5` với `eq >= AUTO_LIVE_MIN_EQUITY`.
- **Tự quyết rà soát tuần (`tools/review_due.py` — `AUTO_REVIEW_DECIDE=true` / `--auto-decide`)**: mặc định `False` để giữ hành vi cũ; khi bật và `n >= min_n`, `tot-hon` tự chốt `confirmed`, `khong-ro` / `xau-hon` nhẹ tự hoãn `+7d`, còn `xau-hon` nặng (`avg_r <= -0.10` và `pf < 0.90` với `rollback == "ve ENTRY_SCORECARD=off"`) tự backup `.env` -> `.env.bak-autoreview-<id>`, đặt `ENTRY_SCORECARD=off`, đánh dấu `rolled-back` và báo Telegram khẩn.
- **Hook tự kích hoạt `2027-01-01 00:00 UTC` (`agents.py` dòng `> 2050`)**: `AGENT_COUNCIL_LOCAL_ENABLE_AT` khoá `local` trước mốc ngày và tự mở đúng mốc; `AGENT_ROLE_SWITCH_AT` + `AGENT_ROLE_{ROLE}_{PROVIDER,MODEL,BASE_URL}_AFTER` chuyển vai trò (vd `macro -> local/llama3.2:3b`, fail-open nếu Ollama tắt); `_provider_groups(decisions, cfg)` tách `antigravity/*` thành nhóm riêng ngay khi Copilot hết `AGENT_COUNCIL_COPILOT_UNTIL`.

**SL/TP của TESTNET chạy theo giá mark thay cho giá khớp — B-114 (27/12/2026 — đang chạy trên TESTNET từ 18:56 ngày 27/12; LIVE giữ nguyên)**:
- **Đã xảy ra**: giá khớp trên testnet thỉnh thoảng giật rất xa rồi về ngay trong một phút. Ngày 26/12 (16:51 và 17:03) hai cú giật như vậy làm SL của ADA chạy oan. Sàn từ chối lệnh đóng (bộ lọc `PERCENT_PRICE`) nên vị thế còn nguyên, nhưng không có SL trên sàn 2–3 phút, tới khi bot đặt lại.
- **Đo 22–27/12 trên 150 cặp**: 188 nến 15m có giá khớp lệch giá mark hơn 5%, không cú nào có trên sàn thật. Giá mark của testnet chỉ lệch sàn thật tối đa 0,27%.
- **Nay**: `PROTECT_TRIGGER=auto` (mặc định trong code, không cần sửa `.env`): TESTNET theo giá mark, LIVE theo giá khớp như cũ. Lệnh trên sàn và monitor của bot (SL, TP, chốt một phần, lỗ ngày của kill-switch) nhìn cùng một loại giá. Không đọc được giá mark thì monitor tạm dùng giá khớp.
- **Số liệu cũ vẫn dùng được**: cả 129 lệnh TESTNET đóng vì SL/TP trong 60 ngày tới 27/12 đều có giá sàn thật chạm tới, chưa lệnh nào bị đóng oan.
- **Khi so với mô phỏng**: mô phỏng xét SL/TP theo giá khớp của sàn thật, nên ở những râu nến ngắn kết quả TESTNET có thể khác một chút.
- Đã kiểm chứng sau restart: sàn demo nhận cả 6 lệnh SL/TP của ADA, ALT, ALGO với `workingType` = `MARK_PRICE`, giữ nguyên mức giá; dòng `TURBO DEMO start` ghi `SL/TP chay theo gia mark`. Test: `python -m unittest tests.test_protect_trigger`.

**Lệnh có lãi không còn bị ghi là thua — B-113 (25/12/2026 — TESTNET chạy từ 17:54; LIVE nạp từ lần khởi động lại đêm 25/12, kill-switch vẫn ngắt)**:
- Trước đây `won` gán theo lý do đóng nên lệnh `DUST`/`FLATTEN` có lãi bị ghi là thua (TESTNET 266/3.611 lệnh đóng; LIVE 86/827, tổng lãi 35,95 USDT). Ở ví nhỏ như LIVE (43 USDT, ngưỡng 0,086 USDT) chúng còn bị cộng vào chuỗi 5 lệnh thua; ở TESTNET thì chưa, vì ngưỡng là 0,5 USDT.
- Nay xét theo tiền sau phí. **Nhãn trong nhật ký**: có lãi là thắng. **Chuỗi thua của kill-switch** (`risk.streak_effect`): lãi từ ngưỡng `B-094` trở lên xoá chuỗi, lãi hay lỗ nhỏ hơn ngưỡng không đổi chuỗi, lỗ từ ngưỡng trở lên mới tính là thua. Lãi vài xu vì vậy KHÔNG xoá được chuỗi thua thật. Ngưỡng và số 5 lệnh giữ nguyên.
- Cặp vừa đóng có lãi không còn phải chờ 60 phút như cặp vừa thua.
- Nhật ký cũ không sửa: 266 bản ghi của TESTNET và 86 của LIVE vẫn mang `won=false`. Đọc thẳng file thì dùng `journal.close_sign`, đọc để báo cáo thì dùng `monitor_report.load_journal`. `lessons.py` chưa đổi: tỷ lệ thắng (WR) của các nhóm cũ thấp hơn thật, nhưng lessons gate xét R trung bình nên không ảnh hưởng.
- Kiểm chứng: `python -m unittest tests.test_won_by_money`.

**Vào lệnh bằng bảng điểm học từ nến thật + sửa 6 công cụ phân tích hỏng — B-099…B-105 (24/12/2026 — chạy trên TESTNET từ 17:33)**:
- **Cách vào lệnh**: điểm kỹ thuật (80%) + tin tức (20%) vẫn chọn chiều, mọi cửa cũ giữ nguyên. Qua hết các cửa đó thì 46 đại lượng (xu hướng, động lượng, vùng giá, khối lượng, mua/bán chủ động, thị trường chung, BTC, biến động) cùng chấm điểm: chỉ vào khi chiều đang xét hơn chiều ngược lại VÀ thuộc top 20%. Không đồng ý hoặc thiếu dữ liệu ⇒ `SKIP_SCORECARD`. File: `entry_model.py`, `scorecard/entry_scorecard.json`, cổng `turbo_demo.scorecard_gate`; `.env` TESTNET đặt `ENTRY_SCORECARD=enforce`, mặc định trong code là `off`.
- **Bằng chứng** (1.885.180 điểm vào lệnh, 151 cặp, nến 15m sàn THẬT 10/2022–12/2026, trừ phí + trượt giá 0,14% mỗi vòng, chấm ngoài mẫu 2024–2026, khoảng 90% lấy mẫu lại theo tuần): trong luật Supertrend + ADX ≥ 25, lệnh được đồng ý **+0,102R [+0,044; +0,164]**, hơn lệnh không được đồng ý +0,108R [+0,055; +0,161]; dương 5/6 nửa năm (nửa cuối 2025: −0,020R). Mô phỏng 4 vị thế với đủ các cửa của bot (100 lần, thời điểm quét ngẫu nhiên): **+0,019R [−0,010; +0,055] → +0,065R [+0,015; +0,115] mỗi lệnh**, PF 1,04 → 1,14, khoảng +14R → +37R mỗi năm. Sụt giảm tối đa trung bình 56R → 48R, nhưng chỉ thấp hơn ở 63% số lần.
- **Kỳ vọng thật: khoảng +0,05 đến +0,09R mỗi lệnh.** Chưa tính funding, chỉ có các cặp còn sống tới nay, đã thử nhiều biến thể trước khi chọn. Đây CHƯA phải bằng chứng để mở LIVE.
- **Độ chặt**: top 10% thay cho 20% đưa sụt giảm trung bình xuống 37R với tổng lãi mỗi năm ngang nhau, nhưng chỉ thấp hơn ở 81% số lần (mốc đặt trước khi đo là 90%) nên giữ 20%. Muốn ưu tiên ít sụt giảm thì đặt `ENTRY_SCORECARD_TOP_PCT=10`.
- **Chỉ báo nào có ích**: gộp mọi chỉ báo trên chart vẫn chỉ +0,003R [−0,026; +0,031]. Phần có ích là xu hướng 7–14 ngày của toàn thị trường, lực mua/bán chủ động 24h và BTC. Mẫu nến, quét thanh khoản, BOS, hỗ trợ/kháng cự: khoảng ±0,01R.
- **Tin tức**: nhật ký 1.028 lệnh, Fear & Greed 4 năm, giọng điệu tin GDELT 4 năm đều không giúp chọn chiều (khoảng tin cậy nào cũng chứa 0) ⇒ tin tức giữ vai trò CHẶN lệnh, không có điểm trong bảng.
- **Công cụ hỏng đã sửa**: `B-099` phân tích trên nến sàn demo (khối lượng giả) · `B-100` regime BTC và chốt biến động BTC của kill-switch không chạy từ 15–16/11 · `B-101` `score100` chấm ngược SHORT · `B-102` quét thanh khoản không bao giờ bật · `B-103` ATR coin giá rất nhỏ sai tới 13,5% · `B-104` bộ dò nến thiếu luôn báo đủ · `B-105` từ khoá vĩ mô/crypto khớp chuỗi con. Chi tiết: `python tools/bug_catalog.py --code B-099`.
- **Vận hành**: sau restart ~10–15 phút chưa mở lệnh (chờ nến của ≥ 60% số cặp, log `BANG DIEM: dang gom…`); số lệnh ít hơn trước. Chốt biến động nay chạy thật: BTC ATR 1h ≥ 2% (20/1.502 ngày) thì kill-switch trip và phải `--reset` tay.
- **Đọc số liệu**: `score100`, `volume_ratio`, `btc_regime`, `data_gaps` trước 24/12 không so được với sau; cảnh báo PSI sẽ kêu đến khi đủ mẫu mới.
- **Đã đo, giữ nguyên (24/12)**: mô phỏng 100 lần, so từng cặp, bảng điểm bật và lessons gate tắt; mốc đặt trước là chỉ đổi khi tổng lãi cao hơn ở ≥ 90% số lần. (1) Bỏ `STRATEGY_BLOCK=A,D`: +47R/năm, sụt giảm 48R, so với +49R/năm và 45R khi giữ; chỉ cao hơn ở 43% số lần. (2) `classify_strategy` so với `TREND_UP/TREND_DOWN`, hai tên `market_regime` không bao giờ trả. **Đừng sửa riêng chỗ này**: sửa xong thì 19% điểm đang được vào lệnh bị xếp thành A rồi bị chặn, mà nhóm đó tốt hơn phần còn lại (+0,133R so với +0,097R); tổng còn +44R/năm.
- **Số liệu LIVE trước tối 24/12 không so được với sau**, vì lúc đó LIVE mới nhận B-096…B-108 (vd 18/18 lệnh mở từ 17/11 ghi `btc_regime` = 0).
- Học lại bảng điểm: xem hàng "Bảng điểm vào lệnh" trong `OPERATIONS.md` §7. Kiểm chứng: `python -m unittest tests.test_entry_model tests.test_signal_source`.

**Bộ lọc tin tức đọc thiếu nguồn nên đổi hướng chặn liên tục — B-096 / B-097 / B-098 (24/12/2026 — TESTNET only, `atb-live/` 0 sửa đổi; chỉ có hiệu lực sau khi restart TESTNET)**:
- **`B-096` (`sentiment.py`)**: 15 nguồn RSS được đọc lần lượt trong một ngân sách chung 15s; news.un.org lúc nhanh lúc treo ~15s nên mỗi lần bot đọc được một tập nguồn khác nhau và điểm nhảy theo. Đêm 23–24/12 bộ lọc **đổi hướng chặn 21 lần trong 8 giờ** (LONG 362 lượt, SHORT 147 lượt). Nay đọc song song, chờ tối đa 8s (`SENTIMENT_BUDGET_SEC`); nguồn vừa lỗi dùng tạm tin cũ tối đa 6 giờ, được hỏi lại ngay vòng sau, vẫn lỗi thì nghỉ 10–60 phút; mỗi lần đọc ghi 1 dòng log `TIN TUC: diem … X/Y nguon … | hong: …`.
- **`B-097`**: từ khoá khẩn cấp khớp theo chuỗi con nên "war" khớp cả "Warsh" (chủ tịch FED), "toward", "rewards"… (29/94 tin "khẩn cấp" ngày 24/12 là gán nhầm, bị ép điểm ≤ −0,3). Nay khớp theo từ.
- **`B-098` (`learner.py`)**: cửa `ECON_EVENT_GATE` chỉ nhìn 10 tiêu đề đầu và khớp "fed" theo chuỗi con, nên hễ CoinDesk (nguồn đầu danh sách) hỏng thì thông báo hành chính "Federal Reserve Board…" bật cửa dù không có sự kiện nào (restart 24/12 09:19: 3 vòng chặn 34 lượt). Nay khớp theo từ; "Federal Reserve" không kèm Board/Bank vẫn tính như "Fed".
- **Danh sách nguồn 15 → 11**: bỏ IMF, Coinglass, Glassnode, ForexFactory (403/404/không phải RSS) và GDELT (truy vấn sai cú pháp nên chưa từng trả tin; sửa đúng cú pháp thì 429 sau 18–35s). TradingView đổi sang địa chỉ còn sống `feed/?stream=crypto`.
- **Ngưỡng ±0,08 giữ nguyên.** Điểm rất nhạy với danh sách nguồn: cùng bộ tin 24/12, 8 nguồn báo chí cho −0,10 (chặn LONG), thêm TradingView + Investing thì ~0 (không chặn). Thêm/bớt nguồn phải đo lại trước.
- **Đọc số liệu**: `news_score` / `sentiment_n` trước 24/12 không so được với sau (nay ~80–88 tin); cảnh báo PSI `news_score` sẽ còn kêu đến khi đủ mẫu mới.
- Kiểm chứng: `python -m unittest tests.test_sentiment_feeds` (26 test) · log: tìm `TIN TUC` trong `logs/turbo_err.log`.

**Cấu trúc thư mục — tránh mở TRÙNG (19/10)**: **repo root = `c:\Users\User\.vscode\Projects`** (chỉ có **MỘT** `.git` ở đây, branch `test-ai-agents`, remote `autonomous-trading-bot.git`); **code bot nằm trong `autonomous-trading-bot/`** (TESTNET chạy ở đây), **LIVE ở `atb-live/`** (bị `.gitignore`). Vì vậy **ĐỪNG** mở `autonomous-trading-bot/` như một root workspace riêng — VS Code sẽ hiện **2 lần cùng một cây** (đúng như đã gặp), index/watch trùng ⇒ search chậm + kết quả trùng, agent đọc trùng (`CONTEXT.md` vs `autonomous-trading-bot/CONTEXT.md`). Mở đúng bằng **`atb.code-workspace`** (1 root) hoặc chính thư mục `Projects`; `.vscode/settings.json` đã loại `logs/`, `backups/`, `__pycache__`, `vendor`, `models` khỏi watcher/search/Pylance. Kiểm chứng nhanh: `git -C <thư-mục> rev-parse --show-toplevel` (phải ra `...\Projects`).

Đọc theo thứ tự: **CONTEXT.md (file này) → `OPERATIONS.md` (vận hành hằng ngày: 3 lệnh, shell, restart an toàn) → `STATE.md` → AGENTS.md → README.md mục 13–15 → `REPO_IDEAS.md` (9 repo tham khảo + việc áp dụng)**. Sau đó chạy:

```bash
python live_ready.py                 # còn thiếu cổng nào để sang LIVE
python monitor_report.py --days 7    # hiệu suất thật từ journal
python status.py                     # bot có sống? ví? vị thế? learner?
python agents.py --authority         # hội đồng AI đã có quyền chặn lệnh chưa
python tools/ops_queue.py resume     # ĐANG CHỜ người vận hành trả lời gì? (mỗi instance)
python tools/bug_catalog.py --check  # lớp lỗi cũ còn test chốt không (mất test = mất chốt)
git log --oneline -10                # vừa thay đổi gì
python tools/apply_symbols.py --target both --dry-run   # xem danh sách cặp sẽ áp
```

Kiểm tra sức khoẻ vòng quét: đọc đuôi `logs/turbo_err.log` của từng bot, không được có `FETCH_TIMEOUT` hay `Connection pool is full`; `round` trong `logs/heartbeat.json` phải tăng đều (chu kỳ quét ở §2).

---

## 1. Dự án là gì (1 đoạn)

Bot giao dịch **USDT-M Futures (Binance)** tự động trên Windows: vòng lặp `turbo_demo.py` quét danh sách cặp trong `.env` → tính điểm tín hiệu (kỹ thuật + phái sinh + tin tức + learner) → đi qua các cổng an toàn **tất định** (risk, strategy block, learner score, urgent) → mở lệnh kèm SL/TP → `bot._monitor()` bảo vệ mỗi vòng. Ngoài ra có **hội đồng AI (LLM)** để *cố vấn* (chưa có quyền chặn lệnh) và **learner** học online trọng số từ kết quả thật.

## 2. Trạng thái hiện tại (29/12/2026)

Số thay đổi hằng ngày (vốn, vị thế, PF, kill-switch) không ghi ở đây: xem `STATE.md` của từng bot, hoặc `python tools/ops.py` cho cả hai. Hai bot chạy song song, dùng chung code nhưng `.env`, `logs/` và kill-switch tách riêng. Bảng dưới đọc từ hai file `.env` ngày 29/12/2026.

| Hạng mục | TESTNET (`autonomous-trading-bot/`) | LIVE (`../atb-live/`) |
|---|---|---|
| Chế độ | Demo, đang giao dịch | Tiền thật, chỉ canh vị thế, không mở lệnh: kill-switch đang ngắt (`daily loss 6.02%`), người vận hành chủ ý giữ |
| Số cặp quét | 150 | 40 |
| Vòng quét | `POLL_INTERVAL_SEC=180`, mỗi đợt `SCAN_BATCH=12` cặp | `120`, mỗi đợt 12 cặp |
| Rủi ro | 0,4%/lệnh · 4 vị thế · trần tổng 1,6% | 0,5%/lệnh · 4 vị thế · trần tổng 2,0% |
| Trần lỗ ngày · đòn bẩy | 6% · 8x | 6% · 8x |
| SL · TP · chốt một phần | 6×ATR · 12×ATR · 30% ở +1R | như TESTNET |
| SL/TP kích hoạt theo | giá mark | giá khớp |
| Bảng điểm vào lệnh | `enforce` (chặn thật) | `shadow` (chỉ ghi) |
| Lessons gate | tắt | bật |
| Chiến lược bị cấm | `A_TREND_PULLBACK`, `D_RANGE_REVERSAL` | như TESTNET |
| Hội đồng AI | `AGENTS_SHADOW=true` | `AGENTS_SHADOW=true` |

Code của LIVE tự đồng bộ từ TESTNET sau mỗi commit đã có biên nhận kiểm tra (`tools/auto_live_ops.py`, xem §0), nhưng repo riêng của LIVE không tự commit phần code đó.

---

## 3. Hiệu suất: đọc ở đâu, đọc thế nào

Lệnh đo: `python live_ready.py` · `python monitor_report.py --days 7` · `python tools/perf_report.py --instance live --bot-only --days 0`.

⚠️ **Số của TESTNET là tài khoản DEMO**, đừng kết luận "có lãi thật" từ đó (xem §5). Số cũ không so thẳng được với số mới:

| Bản ghi | Vấn đề |
|---|---|
| Trước 23/12/2026 | `pnl`/`r` gần như chưa trừ phí (`B-085`); `monitor_report.net_close` trừ phí lúc đọc |
| Lệnh TESTNET mở trước tối 24/12 | `entry` là giá kế hoạch, đẹp hơn giá khớp thật (`B-106`) |
| Trước 24/12 | `score100`, `volume_ratio`, `btc_regime`, `news_score` tính sai hoặc thiếu nguồn (`B-096` → `B-105`) |
| Trước 25/12 | `won=false` ở nhiều lệnh thật ra có lãi (`B-113`) |
| LIVE trước mốc tách 11/10 | 442/827 dòng `CLOSE` là lệnh demo chép sang (`B-087`) |

---

## 4. Cổng LIVE và quy trình sang tiền thật

**Cổng 1 — `live_guard.py`** (tự chạy trong bot, chặn cứng): đủ số lệnh `MIN_TRADES` và PF(R) từ `MIN_PF` (LIVE: 30 lệnh, 1,05; TESTNET: 50 lệnh, 1,2) · `MAX_TOTAL_RISK_PCT` ≤ 2% · `LEVERAGE` ≤ 10 · kill-switch sạch · `LIVE_CONFIRM=true`. Đo 29/12/2026: LIVE có PF(R) **0,892** trên 373 lệnh ⇒ vẫn bị chặn dù gỡ kill-switch.

**Cổng 2 — `live_ready.py`** (chặt hơn, chạy tay mỗi ngày): PF(R)≥1.2 **và** PF($)≥1.1 ở **mỗi** cửa sổ 7/14/30 ngày · n≥300 · risk/lev như trên · chiến lược có n≥10 & avgR≤−0.10 phải nằm trong `STRATEGY_BLOCK` · mỗi hướng LONG/SHORT ≥5 lệnh.

**Mở lại LIVE**: cơ chế tự động cần đủ 7 chốt (§0, mục 28/12). Gỡ tay chỉ khi người vận hành xác nhận, theo đúng thứ tự ở §6. LIVE là thư mục riêng, không đổi `.env` của TESTNET sang tiền thật.

---

## 5. Kiến thức đã kiểm chứng (không phải suy đoán) + giới hạn

1. **Hội đồng AI chưa từng chặn lệnh nào**: `BLOCKED_VETO = 0` trong toàn bộ log; quyết định ghi `[shadow]`. Cổng chặn lệnh thật đều tất định: `BLOCKED_STRAT=1651`, `BLOCKED_LEARN=782`, `BLOCKED_URGENT=16`.
2. **Đã vá lỗ hổng cấp quyền veto (08/10)**: trước đây chỉ cần **1 lệnh ALLOW** là đủ để "chứng minh VETO tệ hơn" ⇒ `[COUNCIL]` từng `granted=True` với `n_allow=1`. Nay đòi **cả hai nhóm** (`AGENT_VETO_MIN_ALLOW=10`). Sau khi sửa: `[COUNCIL] granted=False (n_veto=33/10, n_allow=1/10)` — khớp thực tế. Test chốt: `TestPhase4Authority::test_khong_cap_quyen_khi_thieu_mau_ALLOW`.
3. **`learner.py` KHÔNG phải deep learning**: logistic tuyến tính trên 20 feature, cập nhật trọng số theo thắng/thua, lưu `logs/learner.json` (docstring cũ ghi "deep-learning dạng nhẹ" — đã sửa).
4. **Sizing thật** (đo 100 lệnh gần nhất: SL trung vị **0.84%**, TP 2.11%, R:R 2.5): với risk 1% → notional ≈ **1.19× vốn/lệnh**, margin 8x ≈ **14.8% vốn/vị thế**, 4 vị thế ≈ **59% vốn làm margin** ⇒ phải chừa đệm margin.
5. **Notional tối thiểu thật của sàn** (tra ccxt, USDT-M): BTC **50$**, LINK **20$**, SOL/XRP/DOGE/ADA/AVAX **5$** ⇒ vốn nhỏ có thể không đặt được BTC.
6. **Bot tự `flatten + dung` khi monitor lỗi API** (đã xảy ra 2 lần tối 08/10) — thiết kế an toàn; trên LIVE sẽ tốn phí/slippage thật.
7. **Giới hạn phải nhớ**: số liệu là **demo** (fill lý tưởng); backtest dài hạn (sweep 01/10) chỉ **PF 1.148**, 14 ngày **0.954** ⇒ edge **chưa ổn định**; **không ai đảm bảo lợi nhuận**.
8. **Muse Code**: tài khoản hiện tại không đăng nhập được (`credential.login outcome="mint_failed"` 4/4 lần) vì chưa nạp credit ⇒ đã **tắt khỏi hội đồng**; muốn bật lại cần API key (`muse auth set` hoặc `META_API_KEY`). Chi tiết: README §10.1, §12.
9. **GitHub**: repo `git@github.com:johntuan0906-ux/autonomous-trading-bot.git`, SSH key `~/.ssh/id_ed25519` đã hoạt động; đẩy code bằng `tools\git-sync.cmd "msg"` (commit + push, chạy ngoài sandbox).
10. **Cổng learner `LEARN_MIN_EDGE=−0.30`: đo 07/12 ⇒ GIỮ nguyên ngưỡng** (không nới, không gỡ): TESTNET **1897 `BLOCKED_LEARN` / 45 `OPENED`**, LIVE **0** (bị `SKIP_MAX_POS` chặn trước). Kết luận "0% setup bị chặn" của 28/10 **đã hết đúng** — không phải vì model tốt lên mà vì SGD dựng lại trọng số **ngoài** kiểm định holdout (B-080); `status.py` mục 4 nay in `CANH BAO (B-080)` khi `‖w‖` trôi khỏi mốc `refit.w_norm`. Gate chỉ bỏ qua lệnh nên thiên về an toàn ⇒ giữ. Chi tiết + điều kiện còn treo: `OPERATIONS.md` (mục cổng learner).

---

## 6. Vận hành (lệnh hay dùng)

Bảng đầy đủ nằm ở `OPERATIONS.md`; đây là các lệnh dùng hằng ngày.

| Việc | Lệnh |
|---|---|
| Sức khoẻ 2 instance (1 lệnh) | `python tools/ops.py` |
| Khởi động lại TESTNET | `python tools/restart_bot.py --target testnet` (thêm `--reset` chỉ khi muốn gỡ kill-switch) |
| Bot có sống? | `python status.py` (xem `supervisor lock pid=…`) |
| Xem vị thế thật trên sàn | `python positions.py` |
| Đối soát journal ↔ sàn | `python reconcile.py` |
| SL/TP có trên sàn chưa | `python arm_protection.py` (`--arm` để thử đặt lại) |
| Kiểm kê SL/TP, lệnh trùng, vị thế bot đã quên | `python tools/orders_audit.py --target testnet` (hoặc `live`; chỉ đọc) |
| Chọn/nạp danh sách cặp | `python tools/pick_symbols.py --target live --top 40` → `python tools/apply_symbols.py --target live` |
| Reset kill-switch | `python risk.py --reset` |
| Chạy lại bot | `pythonw run_forever.py` (chạy từ thư mục project) |
| Test toàn bộ | `python -m unittest discover -s tests -t .` (29/12/2026: 2.269 test, 0 hỏng) |
| Đẩy code lên GitHub | `tools\git-sync.cmd "mo ta thay doi"` |

⚠️ Khi sàn đang chặn SL/TP (`-4045`): **đừng tắt bot** — tắt là mất luôn lớp monitor mềm.

⚠️ **Gotcha kill-switch (09/10)**: `python risk.py --reset` **chỉ có tác dụng khi bot đã DỪNG** — bot đang chạy sẽ **ghi lại state cũ** (tripped=true) ngay sau đó vài giây ⇒ reset trơ, bot vẫn bị chặn. Quy trình đúng:

```bash
# 1) dung bot (kill supervisor + tien trinh con)
# 2) python risk.py --reset        -> "reset: True", logs/risk_state.json bi xoa
# 3) chay lai: pythonw run_forever.py
# => start_equity moi = equity hien tai -> ngan sach lo ngay (MAX_DAILY_LOSS_PCT, dang 6%) duoc cap lai
```

---

## 7. Bản đồ file quan trọng

| File | Việc gì |
|---|---|
| `turbo_demo.py` | vòng lặp chính, mở lệnh, `agent_authority_cached`, `agent_veto` |
| `bot.py` | quản lý vị thế, `_monitor()` (SL/TP/BE/trail), re-arm SL/TP, dọn dust |
| `strategy.py` | 3 chiến lược + `gate_check` (STRATEGY_BLOCK) |
| `indicators.py` / `derivatives.py` / `sentiment.py` | tín hiệu kỹ thuật / OI-funding-liquidations / tin tức RSS |
| `learner.py` | 20 feature + trọng số học online (`logs/learner.json`) |
| `agents.py` | hội đồng LLM, `agent_authority()`, `veto_decision()`, CLI `--authority/--ab-report/--eval-dataset` |
| `risk.py` / `portfolio.py` / `live_guard.py` / `live_ready.py` | rủi ro, danh mục, cổng LIVE (cứng / chặt hơn) |
| `journal.py` + `logs/journal.jsonl` | sổ mọi lệnh OPEN/CLOSE (có `feats`, `news_score`, `strategy`) |
| `atomic.py` | **ghi file trạng thái NGUYÊN TỬ** (tmp → `fsync` → `os.replace`, retry khi Windows khóa file) — mọi file state phải đi qua đây (B-025) |
| `tools/council_daemon.py` | **hội đồng chạy nền 24/7** (task `ATB-Council` 15 phút): tự lập chương trình nghị sự từ journal/câu hỏi tồn/tái phát/cấu hình rủi ro, dedup TTL, trần chi phí, **mặc định dry-run**; chỉ đề xuất, không chạm đường tiền |
| `tools/harness_ledger.py` | **sổ thay đổi harness** (prompt/model/gate/risk/lesson) — mỗi thay đổi phải có bằng chứng + kết quả probe + quyết định adopt/reject (`--check`) |
| `monitor_report.py` | báo cáo WR/PF theo cửa sổ, đọc từ journal |
| `run_forever.py` | supervisor (tự restart, backoff, watchdog nhịp tim) |
| `tools/` | `muse.cmd`, `muse-nosandbox.cmd`, `git-sync.cmd` |
| `README.md` | tài liệu đầy đủ theo mục 1→14 (mục 14 = kiểm chứng & giới hạn) |
| `CONTEXT.md` | **file này** — trạng thái hiện tại, đọc đầu tiên |
| `STATE.md` | **tự động sinh** bởi `state_sync.py` (số liệu mỗi 30 phút; ĐỪNG sửa tay) |
| `state_sync.py` | đồng bộ `STATE.md` + push GitHub + tự động sang LIVE (§11) |
| `check_live_key.py` | kiểm tra cặp key LIVE trong `.env` (đọc số dư THẬT, chỉ đọc) — §16 |
| `loss_report.py` | phân tích lỗ theo 7 chiều + đề xuất cụ thể — §17 |
| `restart_when_flat.py` | restart bot khi đã HẾT vị thế (an toàn, fail-safe) — §19.1 |
| `market_brief.py` | bản tin: tin tức + sentiment + bối cảnh + vì sao chưa vào lệnh + bot học được gì — §19.2 |
| `position_sync.py` | nhận lại vị thế (ADOPT), phát hiện lệnh sàn đã đóng, giữ sổ sách khớp với sàn |
| `entry_model.py` + `scorecard/` | bảng điểm vào lệnh (46 đại lượng, học từ nến thật) |
| `tools/watch_regress.py` | soi hai bot 10 phút/lần (task `ATB-WatchRegress`), có vấn đề thì báo Telegram |
| `tools/auto_live_ops.py` | tự đồng bộ code sang LIVE, tự mở LIVE khi đủ 7 chốt |
| `tools/bug_catalog.py` | danh mục lớp lỗi `B-xxx` kèm test chốt; tra: `--code B-044` |
| `CONTEXT_ARCHIVE.md` | lịch sử chuyển từ file này sang, chỉ tra khi cần |

Trong bảng này, §11 là mục của file này; §16, §17, §19 là mục của `README.md`.

---

## 8. Việc đang mở / tiếp theo (29/12/2026)

- **LIVE chưa mở lại**: thiếu PF (§4). Xem lại khi số liệu đổi, không nới ngưỡng cho kịp.
- **01/01/2027**: vai Macro của hội đồng LIVE chuyển sang `llama3.2:3b` chạy trên máy (Ollama, cổng 11434), và Copilot hết hạn tạm nghỉ (`AGENT_COUNCIL_COPILOT_UNTIL`). Lúc đó xem lại `agents._provider_groups` (ghi chú ở mục `B-106 … B-112` trong `CONTEXT_ARCHIVE.md`).
- **03/01/2027**: rà lại bảng điểm vào lệnh `H-20261224-001` (`python tools/review_due.py --list`).
- **Cố ý để nguyên**: 23 dòng `OPEN` không có `CLOSE` trong nhật ký LIVE, đều từ 02/12 trở về trước, không được tính vào PF.
- Các việc mở của tháng 10: §8 cũ trong `CONTEXT_ARCHIVE.md`.

---

## 9. Thay đổi gần đây

`git log --oneline -20`. Thay đổi về prompt, model, cổng, rủi ro: `python tools/harness_ledger.py --list`.

---

## 10. Giữ file này luôn đúng (quan trọng)

- **Sửa gì đáng nhớ → cập nhật CONTEXT.md trong cùng commit đó** (nhất là §2 trạng thái, §5 bài học, §8 việc mở).
- Số liệu hiệu suất: **đừng chép số mới vào đây mỗi ngày** — chỉ cần ngày + lệnh làm mới; số cũ để nguyên làm mốc lịch sử.
- Nếu thấy điều gì **trái với file này** ⇒ tin **bằng chứng chạy được**, rồi **sửa file này**.
- **Giữ file này ngắn**: thêm mục mới vào §0 thì chuyển mục đã nguội sang cuối `CONTEXT_ARCHIVE.md` (chép nguyên văn), và nếu nó để lại một luật còn hiệu lực thì ghi luật đó vào §0 hoặc `OPERATIONS.md`.

---

## 11. (09/10) Tự động hoá: bộ nhớ dự án + tự sang LIVE

| Việc | Cơ chế |
|---|---|
| **Bộ nhớ tự cập nhật** | `run_forever.py` gọi `state_sync.py --git --auto-live` mỗi `STATE_SYNC_SEC` (mặc định 1800s = 30 phút). Mỗi lần: sinh `STATE.md` (+ `logs/state_snapshot.json`) → `git add STATE.md` → commit → push nhánh hiện tại |
| **Tự sang LIVE** | 5 chốt: `AUTO_LIVE_ARMED=true` · `live_ready` OK · `live_guard` OK · **ví THẬT ≥ `AUTO_LIVE_MIN_EQUITY`** · chưa đổi lần nào (marker `logs/.live_flipped`) |
| **Khi đổi** | `.env`: `BINANCE_TESTNET=false`, `LIVE_CONFIRM=true`, `RISK_PER_TRADE_PCT=0.5`, `MAX_POSITIONS=3` (khởi đầu an toàn) + backup `.env.bak-live` + Telegram + ghi `STATE.md` → kill tiến trình con để supervisor restart với config mới |
| **Chạy tay** | `python state_sync.py` · `python state_sync.py --git` · `python state_sync.py --git --auto-live` |
| **Tắt tự động** | `.env`: `STATE_SYNC_SEC=0` (tắt sync) · `AUTO_LIVE_ARMED=false` (tắt tự sang LIVE) |

**Bug thật đã gặp & đã sửa (09/10 00:05)**: process do supervisor spawn (pythonw) **không chạy được** `subprocess.run(["git", ...])` → `[WinError 2]` dù `shutil.which("git")` tìm thấy ⇒ nay dùng **đường dẫn tuyệt đối** (`state_sync._git_bin()`, có test).

### 11.1 Ngưỡng rủi ro theo **ví THẬT** (dải 4 mức — `risk_tier.py`)

Khi sang LIVE, `state_sync.py` **áp mức theo số dư thật** và **tự lọc cặp theo min notional thật**:

| Equity thật (USDT) | Mức | risk/lệnh | MAX_POSITIONS | Cặp (sau khi lọc) | Notional/lệnh |
|---|---|---|---|---|---|
| `< 20` | **giảm lệnh** | 1.0% | **1** | SOL/XRP + ADA/DOGE/AVAX | ~8–16$ |
| `20 .. < 62` | **cân bằng** | 0.5% | **2** | SOL/XRP + alts (**LINK từ ~50$**) | 8–25$ |
| `62 .. < 100` | **cân bằng + BTC** | 1.0% | **2** | **+ BTC** (đủ min notional 50$) | 50–80$ |
| `>= 100` | **an toàn** | 1.0% | **4** | đủ (BTC + LINK) | ≥80$ |

- **Ngưỡng BTC** (min notional 50$): cần equity ≥ **62$** ở risk 1% (mức "cân bằng + BTC"), hoặc ≥ **124$** ở risk 0.5% ⇒ đó là lý do mức 62–100 dùng risk **1%** (để BTC vào được).
- **Lọc cặp tự động**: `notional = equity × risk% / SL(1.24%)` so với min notional từng cặp (BTC 50$, LINK 20$, alt 5$) ⇒ cặp chưa đủ bị **loại khỏi danh sách** (không để sàn từ chối lệnh).
- Ngưỡng tự sang LIVE: **`AUTO_LIVE_MIN_EQUITY=10`** (từ 10$ đã vào được lệnh alt với 1 vị thế).
- Xem trước: `python risk_tier.py 15` (giảm lệnh) · `python risk_tier.py 70` (có BTC) · `python risk_tier.py 150` (an toàn).
- Số liệu gốc: `logs/money_probe.py` (min notional ccxt + SL trung vị 1.24% + `risk.position_size` thật).
