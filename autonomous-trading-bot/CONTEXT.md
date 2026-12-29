# CONTEXT.md — Ngữ cảnh hiện tại của dự án (đọc file này ĐẦU TIÊN)

> **Mục đích**: một chỗ duy nhất ghi *trạng thái + kiến thức đã kiểm chứng* của dự án, để khi mở lại VS Code / mở phiên chat mới (người hoặc AI) là **nhớ lại ngay**, không phải suy đoán lại.
> **Quy tắc vàng**: mọi con số ở đây **có ngày** và **kèm lệnh tự kiểm chứng**. Số liệu hiệu suất thay đổi mỗi ngày → chạy lại lệnh ở §3 trước khi kết luận.

---

## 0. Khôi phục ngữ cảnh trong 60 giây (dành cho phiên AI mới)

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

**Nạp lại Colab bundle (`17` entries), vá vệ sinh dữ liệu & đồng bộ replay `partial_pct=0.3` (`27/12/2026` — tools/tests/notebook/docs, `atb-live/` 0 sửa đổi)**:
- **4 lỗ hổng đã vá**:
  1. **Vệ sinh journal trong `tools/learner_refit.py:pair_trades_rich`**: bổ sung `respect_split=True` (bỏ dòng `OPEN`/`CLOSE` có `0 < ts < .split_ts` — vá `B-087`), `skip_adopted=True`, `deduct_legacy_fee=True` (trừ `0.001 * entry * qty` và scale `r` cho close cũ thiếu `fee` — `B-085`), và bỏ `void: true`. Kết quả sạch: **TESTNET `790`** (`excluded=303`, `void_skipped=19`, `pre_split_skipped=0`, `adopted_skipped=30`, `fee_adjusted=786`) · **LIVE `179`** (`excluded=39`, `void_skipped=38`, `pre_split_skipped=857`, `adopted_skipped=122`, `fee_adjusted=178`).
  2. **`tools/scorecard_train.py:bot_symbols()`**: bọc `from config import Settings` và fallback về 24 cặp USDT-M mặc định khi chạy độc lập trên Colab.
  3. **Bundle & replay fidelity (`tools/colab_quant_pack.py`)**: thêm `journal.py`, `monitor_report.py`, `tools/scorecard_train.py` vào `BUNDLE_MODULES` (tổng **`17` entries**: `13` module gồm `trade_mgmt.py` `B-113` + `scorecard/entry_scorecard.json` + `2` file trades + `manifest.json`; `sha16=1080c82a08c4c9a0`, `code_sha256=0c3848013e23318e`, `logs/colab_bundle.zip == notebooks/colab_bundle.zip`); thêm `compute_bundle_code_sha256`, `check_bundle_freshness` và cờ `--strict-fresh` cho `--check` (`bundle_fresh=True`, `notebook_bundle_fresh=True`); replay `_simulate_trade_outcome` / `simulate_testnet_live_ready` / `run_testnet_replay` dùng `partial_pct=0.3` (theo `scorecard/entry_scorecard.json`) và `min_tp_pct=0.004`.
  4. **Notebook (`notebooks/colab_gpu_quant_sweep.ipynb`)**: cập nhật Section 2 `sys.modules.pop` (`journal`, `monitor_report`, `scorecard_train`), thêm **Section 8** (OOS audit bảng điểm 46 feature & hàm `retrain_scorecard_on_colab` khoá sau `RUN_FULL_SCORECARD_RETRAIN = False`), nhúng lại bundle.
- **Kết quả replay cập nhật (`180d × 24` cặp `15m`, `partial_pct=0.3`, `min_tp_pct=0.004`, `logs/colab_testnet_replay.json`, `--import-result` `ok=True`, `12` cấu hình)**:
  - `6x12` nhích lên (`avg_pf_pnl=1.244`, cao nhất `1.382` ở `top=15% adx>=25` với `n=218`, `PF(R)=1.391`, `expR=+0.1729`, `Net=+$781.93`, `DD=4.51%`, `BE_bps=39.280`); `2/134` ngày đạt (`1.49%`, `first_pass_day=145`) ở 4 cấu hình (`top=20% adx>=20`: `n=258`, `11.02/7d`, `WR=55.04%`, `PF(R)=1.237`, `PF($)=1.232`, `expR=+0.1105`, `DD=4.99%`, `BE_bps=25.967`).
  - `14x69`: `avg_pf_pnl=1.827` (cao nhất `2.141` ở `top=10% adx>=25` với `n=54`, `WR=70.37%`, `PF(R)=2.132`, `expR=+0.3017`, `DD=1.69%`, `BE_bps=149.248`, `0/134` pass). Nút thắt chính ở cả `12` cấu hình vẫn là `n7<20 = 96.27%–100.0%`.
- **Learner grid trên dữ liệu sạch (`--run-learner-grid --target both`)**:
  - **TESTNET**: `n=790 (632/158)`, `passed_gate=True`, `neutral=False`, `min_edge=-0.3`, `cal=False`, `best=(l2=2.0, hl=0.0, rw=True)`, `logloss=0.6938/0.7701`.
  - **LIVE**: `n=179 (143/36)`, `passed_gate=True`, `neutral=False`, `min_edge=-0.3`, `cal=False`, `best=(l2=2.0, hl=3.0, rw=False)`, `logloss=0.6808/0.6824`.

**Colab Full-Stack TESTNET Replay (`data.binance.vision`, 180d × 24 cặp `15m`) & tách bạch Colab vs local 24/7 (`24/12/2026` khuya — docs/tools only, `atb-live/` 0 sửa đổi)**:
- **Sửa HTTP 451 trên Colab US (`tools/colab_quant_pack.py`, `notebooks/colab_gpu_quant_sweep.ipynb`)**: thêm `fetch_vision_klines_8col` / `fetch_vision_universe` tải trực tiếp ZIP kline 8 cột đã đóng từ `data.binance.vision` (0 API key, 0 HTTP 451, cache nguyên tử `.npz` trong `logs/colab_kline_cache/`); `fetch_public_klines` tự fallback sang Vision (`allow_vision_fallback=True`) khi gặp `403/418/451` hoặc lỗi mạng (vẫn tôn trọng `api_ban.json`, `B-044`). Bundle `export_bundle` (`13` file, `0` secret) đã đóng gói thêm `entry_model.py` và `scorecard/entry_scorecard.json`.
- **Replay nhân quả toàn ngăn xếp (`--run-testnet-replay`, `simulate_testnet_live_ready`)**: mô phỏng khép kín bảng điểm + panel thị trường nhân quả (`m24/m168/m336 >= 60%`) + `max_positions=4` + `0.4%` risk + `14 bps` phí/trượt giá 2 chiều (`B-085`) + kiểm tra cửa sổ trượt `7/14/30` ngày của `live_ready.py`; notebook Section 2 & 6 đã chuyển hẳn sang `data.binance.vision`.
  - **Kết quả `180d × 24 cặp` (`15m`, `17,228` nến/cặp, `2026-07-13..2026-12-23`, `12` cấu hình, `134` ngày đánh giá)**: đứng đầu `live_ready_pass_rate` là `6x12 top=20% adx>=20` (`n=258`, `11.02/7d`, `WR=55.04%`, `PF(R)=1.209`, `PF($)=1.205`, `expR=+0.0973`, `DD=4.99%`, `BE_bps=23.538`, `2/134` ngày đạt = `1.49%`, `first_pass_day=145`); PF cao nhất ở `6x12` là `top=15% adx>=25` (`n=218`, `PF(R)=1.347`, `PF($)=1.340`, `expR=+0.1538`, `BE_bps=35.514`, `0%` đạt).
  - **So sánh `6x12` vs `14x69` (`ablation_6_12_vs_14_69`)**: `14x69` thắng đậm chất lượng từng lệnh (`avg_pf_pnl=1.866` vs `1.214`, tốt nhất `2.176` ở `top=10% adx>=25`, `avg_exp_r=+0.2575`, `DD=1.22–2.42%`, `BE_bps=86.7–153.4`) và siết `top_pct` (`20%→10%`) tăng đơn điệu `PF($)` của `14x69`; nhưng `14x69` chỉ có `n=54..69` (`2.31–2.95/7d`, `0%` pass rate) trong khi `6x12` đạt `2/134` ngày pass ở 4 cấu hình (`8.80–11.32/7d`).
  - **Nút thắt & giới hạn**: cả `12` cấu hình đều nghẽn ở `n7_lt_20_rate=96.27%–100.0%` (`max_positions=4` trên 24 cặp), kèm biến động PF ngắn hạn (`pf7_fail=29.1%–53.0%`, `pf14_fail=29.9%–51.5%`) và `n < 300`; replay chốt `50%` tại `+1R` (metadata bảng điểm là `0.3`), `~148/163.82` ngày trùng cửa sổ huấn luyện bảng điểm (`2022-10-08..2026-12-08`), còn thiên lệch sống sót 24 cặp và `65–74%` lệnh SHORT. Bot đặt lệnh thật (`turbo_demo.py`) **vẫn chạy local 24/7** qua Task Scheduler (`ATB-Supervisor-Testnet`), không đưa lên Colab (HTTP 451, rủi ro ngắt phiên/split-brain, quy tắc thời gian thực `live_ready.py`, không ghi journal giả).

**Hội đồng 3-model Gemini 4, cấu hình hoá cổng vào lệnh & Walk-Forward Sweep mẫu lớn (24/12/2026 tối — TESTNET, chuẩn bị đồng bộ `atb-live/`)**:
- **Hội đồng đa model TESTNET (`AGENTS_COUNCIL_MULTI_MODEL=true`)**: `AGENT_COUNCIL_ANTIGRAVITY=gemini-4-hydrogen-low,gemini-4-carbon-low,gemini-helium-low`, `AGENT_ANTIGRAVITY_TIMEOUT_SEC=60`, `AGENT_COUNCIL_COPILOT_UNTIL=2027-01-01` (backup `.env.bak-multicouncil-20261224`). `tools/provider_probe.py --antigravity` đạt `3/3 OK` (`25.0s`); smoke test cô lập `multi_model_council` cho `3/3` phiếu (`0A / 3V -> VETO`, `delta=0` byte vào `logs/journal.jsonl`).
- **Cấu hình hoá cổng & sửa rò rỉ journal test**: thêm `MIN_SCORE_100` (mặc định `60.0` trong `config.py`) và `LEARN_MIN_EDGE` (ưu tiên `os.environ["LEARN_MIN_EDGE"]` > `learner.refit_min_edge` khi `edge_calibrated=True` > mặc định `-0.30`); giữ nguyên `ENTRY_SCORECARD=enforce` trên TESTNET (LIVE: `shadow` từ tối 24/12). Vá `tests/test_prompt_eval_pinning.py` và `tests/test_agents.py` dùng `journal` tạm — chạy test không còn ghi `stub-rules` vào `logs/journal.jsonl` (`0` byte tăng thêm).
- **Walk-Forward Sweep mẫu lớn & hiệu chuẩn nhân quả `LEARN_MIN_EDGE` (`tools/colab_quant_pack.py`, `tools/learner_refit.py`)**: bổ sung cờ `--modes`/`--variants`/`--alphas`/`--scores`/`--workers`, cổng `window_consistency >= 3/4` cửa sổ dương trong `passes_live_ready_gate`, `calibrate_min_edge_causal` (`75%` sub-train / `25%` val, giữ nguyên `20%` holdout, fallback `-0.30` / `edge_calibrated=False` khi không đạt `n_blocked_test >= 10`, `blocked_avg_r < 0`, `allowed_avg_r > 0`, `allowed_avg_r > blocked_avg_r`), và `allow_nan=False` cho toàn bộ JSON xuất.
  - **Sweep A (`1h · 365 ngày · 16 cặp`, `54` cấu hình)**: `12/12` top OOS qua cổng; đứng đầu `baseline sc>=65.0 V4_hien_tai_14_69` (`n=41`, `WR=82.93%`, `PF(R)=6.122`, `PF($)=6.077`, `expR=+0.7832`, `DD=0.51%`, `BE_bps=517.39`, `wc=4/4`), `st_adx sc>=65.0 V4` (`n=34`, `WR=79.41%`, `PF(R)=4.247`, `expR=+0.629`, `BE_bps=416.66`, `wc=4/4`), `sc>=60.0` `baseline` (`n=74..75`, `PF(R)=3.495..3.516`, `wc=3/4`) & `st_adx` (`n=70`, `PF(R)=2.20`, `wc=3/4`). *Giới hạn*: backtest chỉ dùng OHLCV (chưa có tin tức/funding/OI lịch sử, còn thiên lệch sống sót, `n=34..41` ở `sc>=65`) nên chưa phải bằng chứng độc lập mở LIVE.
  - **Sweep B (`15m · 120 ngày · 12 cặp`, `54` cấu hình)**: chỉ `3/12` top OOS qua cổng (`baseline sc>=65.0 V6_hep_4_8` `n=84..85`, `PF(R)=1.217..1.283`, `BE_bps=17.82..21.26`, `wc=3/4` — cửa sổ 4 vẫn âm `pf=0.737`); `st_adx` (`PF(R)=0.944..0.976`, `wc=2/4`) và `V4` (`PF(R)=0.706..0.756`, `wc=1/4`) đều trượt ⇒ khung `15m` chưa đạt chuẩn LIVE.
  - **Hiệu chuẩn `calibrate_min_edge_causal`**: cả `testnet` (`n=777`: `465/156/156`, `logloss=0.7032/0.8389`) và `live` (`n=458`: `274/92/92`, `logloss=0.6713/0.6825`) đều fallback sạch về `-0.30` (`edge_calibrated=False`, `no separating cutoff found on validation slice`).

**Lệnh có lãi không còn bị ghi là thua — B-113 (25/12/2026 — TESTNET chạy từ 17:54; LIVE nạp từ lần khởi động lại đêm 25/12, kill-switch vẫn ngắt)**:
- Trước đây `won` gán theo lý do đóng nên lệnh `DUST`/`FLATTEN` có lãi bị ghi là thua (TESTNET 266/3.611 lệnh đóng; LIVE 86/827, tổng lãi 35,95 USDT). Ở ví nhỏ như LIVE (43 USDT, ngưỡng 0,086 USDT) chúng còn bị cộng vào chuỗi 5 lệnh thua; ở TESTNET thì chưa, vì ngưỡng là 0,5 USDT.
- Nay xét theo tiền sau phí. **Nhãn trong nhật ký**: có lãi là thắng. **Chuỗi thua của kill-switch** (`risk.streak_effect`): lãi từ ngưỡng `B-094` trở lên xoá chuỗi, lãi hay lỗ nhỏ hơn ngưỡng không đổi chuỗi, lỗ từ ngưỡng trở lên mới tính là thua. Lãi vài xu vì vậy KHÔNG xoá được chuỗi thua thật. Ngưỡng và số 5 lệnh giữ nguyên.
- Cặp vừa đóng có lãi không còn phải chờ 60 phút như cặp vừa thua.
- Nhật ký cũ không sửa: 266 bản ghi của TESTNET và 86 của LIVE vẫn mang `won=false`. Đọc thẳng file thì dùng `journal.close_sign`, đọc để báo cáo thì dùng `monitor_report.load_journal`. `lessons.py` chưa đổi: tỷ lệ thắng (WR) của các nhóm cũ thấp hơn thật, nhưng lessons gate xét R trung bình nên không ảnh hưởng.
- Kiểm chứng: `python -m unittest tests.test_won_by_money`.

**Tắt lessons gate, nhật ký ghi giá khớp thật, bộ test thôi ghi vào thư mục thật, dọn hàng đợi câu hỏi, cứu hội đồng nền, sửa bộ đo lệch — B-106 … B-112 (24/12/2026 tối — TESTNET)**:
- **Lessons gate TẮT trên TESTNET** (`LESSONS_ENFORCE=false`, người vận hành duyệt 24/12): nó chặn theo nhiễu. Mô phỏng 100 lần với bảng điểm bật: có gate +36,6R/năm, sụt giảm 51,9R; bỏ gate +47,9R/năm, sụt giảm 43,6R. Lệnh bị gate chặn trung bình +0,113R, lệnh được cho qua +0,094R. LIVE vẫn bật.
- **`B-106`**: sàn demo không trả giá khớp khi vừa đặt lệnh nên `OPEN` ghi giá kế hoạch. 21 lệnh gần nhất khớp xấu hơn nhật ký 0,483% (0,092R); 14 lệnh đã đóng: nhật ký −20,78 USDT, sàn −24,36 USDT chưa trừ phí. Nay `position_sync.entry_fill` hỏi lại đúng lệnh đó; không đọc được thì giữ giá kế hoạch và ghi `WARNING GIA KHOP`.
- **Cỡ lệnh**: 4 × 0,4% vừa đúng trần 1,6% nên giá khớp lệch vài phần nghìn là lệnh thứ tư bị chặn. `portfolio.fit_to_cap` thu nhỏ lệnh mới TỐI ĐA 10% cho vừa trần, thiếu hơn thì vẫn chặn. Trần 1,6% giữ nguyên, tổng rủi ro không vượt trần.
- **Đọc số liệu**: `entry`, `r`, `pnl` của lệnh mở trước lần restart này đẹp hơn thật. Muốn so thì lấy khớp lệnh trên sàn.
- **Rà soát bảng điểm**: mục `H-20261224-001` trong sổ harness. `ATB-ReviewDue` gửi số đo qua Telegram từ 28/12, sau đó mỗi tuần, và chỉ hỏi người vận hành khi đủ 100 lệnh TESTNET (muốn chắc cần khoảng 1.000 lệnh, tức gần 2 năm với nhịp hiện nay). Chỉ tính lệnh MỞ sau khi đổi (`B-110`), nên ADA, ALGO, ALT mở từ 23/12 không được tính.
- **`B-107`**: 8 file test ghi thẳng vào `logs/` thật ⇒ cứ chạy bộ test là Telegram gửi lại cảnh báo cũ và nhật ký có phiếu hội đồng giả. Nay test dùng thư mục tạm; `tests/test_zz_khong_ghi_that.py` báo lỗi nếu test nào còn ghi vào đây.
- **`B-108`**: hàng đợi câu hỏi LIVE có 167 mục, 132 mục là cùng một cảnh báo nhịp tim. Nay cảnh báo chỉ khác con số được gộp làm một, cảnh báo đã hết tự đóng (vết nằm trong `logs/ops_queue.json`), câu người gõ tay giữ nguyên. Chạy từ `tools/watch_regress.py` của TESTNET cho cả hai bên.
- **`B-109`**: hội đồng AI **chạy nền** của TESTNET có 0 phiếu mỗi ngày từ 08/12 mà không ai được báo: `logs/council_config.json` chỉ kê model Copilot đang hết quota tháng, bộ canh chỉ xem nhịp tim. Nay daemon bỏ model của provider bị chặn và lấy model Gemini trong `.env` thay vào; 3 lần hỏi liên tiếp không đủ phiếu là có cảnh báo. **LIVE chưa sửa**: mỗi lần hỏi chỉ có 1 phiếu (`local/llama3.2:3b`), dưới mức tối thiểu 2, vì `gpt-6.1-terra` đi qua Copilot; đổi provider cho LIVE là việc của người vận hành.
- **`B-111`**: vòng thật đầu tiên sau `B-109` (24/12 20:29) vẫn thiếu phiếu: 1/2 và 0/2. Daemon chỉ hỏi 2 model (`max_models`) mà cần đủ 2 phiếu nên một model lỗi là hỏng cả vòng, và outbox không ghi vì sao model im lặng. Nay `max_models` = 3 trong `logs/council_config.json` của TESTNET, lý do từng model nằm ở `abstain_why` trong `logs/council_outbox.json`. Nguyên nhân nhiều khả năng là tài khoản Antigravity hết hạn mức: 20:32 cả 3 model bị từ chối (`AI credits balance is too low`, 429), 20:39 có 1 model trả lời, 21:03 hỏi thử một câu qua đúng đường của daemon thì đủ 3/3 phiếu sau 9,5 giây. Thiếu phiếu thì đọc `abstain_why` trước rồi hãy nghi mã.
- **`B-112`**: `tools/drift_probe.py` hỏi nhầm người vận hành. Nó tính cả vị thế nhận lại (`adopted`) và bản ghi đã hủy (`void`): câu #40 của LIVE báo tỷ lệ TP/SL lệch 25% trong khi hai lệnh bot tự mở đúng 2,00. Nó còn tính PSI trên vài chục mẫu: hai mẫu cùng phân phối cỡ 46/11 vẫn báo động 100% số lần. Nay bỏ hai loại bản ghi đó, và chỉ tính PSI khi mỗi bên có từ 100 lệnh. Với cửa sổ 24 giờ hiện nay, phần PSI gần như luôn ghi `chua du mau`: muốn đo thật thì chạy tay với `--hours` dài hơn.
- **Biết trước, cố ý chưa đổi**: `agents._provider_groups` gom Antigravity vào nhóm `copilot`. Sửa chỗ đó khi TESTNET chỉ có một provider sống thì một lần Gemini lỗi ngắn sẽ khoá Gemini 30 phút và hội đồng quay sang gọi Copilot đang hết quota. Xem lại khi Copilot mở lại (01/01/2027).
- **Agent kiểm chứng `kiem-chung`** (Claude Code, `.claude/agents/kiem-chung.md` ở gốc workspace): nhận một bản bàn giao hay danh sách khẳng định, trả về từng ý đúng, sai hay chưa kiểm chứng được, kèm lệnh và kết quả thật. Chỉ đọc: `.claude/hooks/kiem_chung_guard.py` chặn mọi lệnh ngoài danh sách. Không chạy test, không xem được `atb-live/`.
- **LIVE**: từ 19:05 24/12 chạy cùng code với TESTNET (người vận hành xác nhận). Kill-switch vẫn NGẮT (`daily loss 6.02% >= 6.0%`) nên chưa mở lệnh nào. Bảng điểm ở chế độ chỉ ghi (`ENTRY_SCORECARD=shadow`: bản ghi `OPEN` có trường `scorecard`, không chặn); `SUPERTREND_GATE`, `TREND_QUALITY_GATE`, `ADX_MIN=25` đã bật; lessons gate còn bật.
- **Khi người vận hành mở lại LIVE sẽ khác trước**: chốt biến động BTC chạy thật (`B-100`, BTC ATR 1h ≥ 2% là kill-switch ngắt), bộ lọc tin và `score100` tính đúng (`B-096`…`B-105`), lệnh mới có thể được thu nhỏ tối đa 10% cho vừa trần 2,0% (`B-106`). `risk.py`, `MAX_POSITIONS=4` và 0,5%/lệnh không đổi. Code LIVE trước lần đồng bộ này: `atb-live/backups/truoc-dong-bo-20261224/`.
- **Nguồn tin**: UN News (404) → BBC World; Investing.com (hỏng 3/4 lần) → Guardian Business. Điểm tin cùng lúc gần như không đổi (−0,084 → −0,082).
- **Hội đồng AI**: `python agents.py --council-multi-test BTC/USDT:USDT LONG` ngày 24/12 18:17 cho 3/3 phiếu Gemini trong 10 giây. Từ lúc chuyển sang Antigravity (09:06) chỉ là chưa có lệnh nào để hỏi. Chạy lại cả đường `turbo_demo.agent_vote_setup` trên bản sao lúc 19:38: 3/3 phiếu vào nhật ký sau 10 giây. Từ 20:29 thiếu phiếu, xem `B-111`. Dòng `council-models` của `harness_audit` tới 26/12 còn đếm nhầm phiếu `stub-rules` do test cũ ghi vào.
- Kiểm chứng: `python -m unittest tests.test_entry_resync tests.test_risk_cap_base tests.test_signal_source`.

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

**Tích hợp hệ sinh thái Google Developer Program & GPU Colab (24/12/2026 — TESTNET & `atb-live/` đồng bộ code, giữ `MONITOR-ONLY` trên LIVE)**:
- **Hội đồng Gemini 4 LIVE trên TESTNET (`antigravity_cli`, `0` RAM local)**: chuyển `TESTNET/.env` (backup `.env.bak-gemini-20261224`, giữ nguyên toàn bộ secret) từ `copilot_cli` (hết quota tháng → `48/48` treo) sang `AGENT_PROVIDER=antigravity` (`gemini-4-hydrogen-low`, arbiter `gemini-4-carbon-low`, `AGENT_ANTIGRAVITY_TIMEOUT_SEC=60`). Đã probe live `2/2 OK` (`6.1s`/`7.0s`) và `agents.py --selftest` (`VETO`/`VETO`/`ALLOW`, `cache_hit=True`, `errors=0`).
- **Ghế hội đồng Gemini API (`gemini/`, `agents.py`, `config.py`, `tools/provider_probe.py`, `tools/model_audit.py`)**: endpoint OpenAI-compatible của Google AI Studio (`https://generativelanguage.googleapis.com/v1beta/openai`) hoặc Vertex AI ADC (`GEMINI_USE_ADC=true`), circuit breaker riêng (`provider="gemini"`), `reasoning_effort` top-level tự fallback khi HTTP `400`, lọc secret `AIza...`/`ya29....` (`SC-08`), tự tắt fail-open khi thiếu key. Kiểm tra sau khi điền `GEMINI_API_KEY`: `python tools/provider_probe.py --gemini gemini-2.5-flash`.
- **Pipeline GPU Colab Quant & ML Sweep (`tools/colab_quant_pack.py`, `notebooks/colab_gpu_quant_sweep.ipynb`)**: tối ưu tính tín hiệu nhân quả 1 lần mỗi `(symbol, mode)` + `ProcessPoolExecutor(4)` + kiểm tra `api_ban.json` (`B-044`). Đã chạy sweep thực tế **`1h 120d 8 cặp`** (`logs/colab_result_1h.json`: `V4` OOS `PF(R)=5.97..13.90`, `BE_bps=405..654`, `n=11..16 < 20`) và **`15m 45d 4 cặp`** (`logs/colab_result.json`: `V4` OOS sụp `PF(R)=0.14..0.82`, `V5/V6 + score>=65` đạt `1.62..1.88`, `n=6 < 20`). Đã áp learner refit OOS tốt nhất (`l2=2.0, rw=True`, `logloss 0.7032` vs `0.8389`) cho **TESTNET** (backup `learner.json.bak-refit-261224-084501`); `atb-live/` giữ nguyên `MONITOR-ONLY`.

**Mở 3 ranh giới rủi ro kill-switch — B-093 / B-094 / B-095 (23/12/2026 — TESTNET & `atb-live/` đã đồng bộ code, LIVE giữ `MONITOR-ONLY`)**:
- **`B-093` (`risk.py`, `turbo_demo.py`)**: khi người vận hành chạy `risk.py --reset` (xoá `risk_state.json`) lúc bot đang `monitor_only_loop`, `KillSwitch.clear_after_reset(equity)` xoá sạch `tripped`/`reason`/`trip_ts`/`consec_losses`/`errors`/`bot_daily_pnl` và re-baseline `start_equity`/`peak_balance` theo equity sàn; sửa tay `tripped=false` trên file vẫn giữ bộ đếm; `main()` đặt lại `_counted_at=time.time()` và `_late=[]` khi gỡ giữa chừng.
- **`B-094` (`risk.py`, `position_sync.py`, `turbo_demo.py`, `bot.py`)**: `effective_min_loss(equity)` = min(`MIN_LOSS_USDT`, max(0,02, 0,2% equity)) (~0,086 USDT ở 43 USDT; giữ 0,5 USDT ở ≥250 USDT; sàn 2 cent để DUST −0,0011 vẫn trung tính) thay cho ngưỡng 0,5 USDT cố định trong `register_close`, `settle_vanished`, `count_recovered`; lệnh đóng `SENT` ghi PnL/R/phí thật thay vì 0,0.
- **`B-095` (`risk.py`, `config.py`, `bot.py`, `turbo_demo.py`)**: `KILL_BOT_ONLY_DD` (mặc định `true` ở `TradingBot`; `KillSwitch()` trần giữ `bot_only_dd=False` để tương thích golden) tính DD ngày bằng −(`bot_daily_pnl` + `open_bot_pnl()`) / `base_equity`, tách khỏi nạp/rút/lệnh tay; `bot_daily_pnl` lưu trong `risk_state.json`, chỉ khôi phục khi cùng ngày UTC, xoá khi sang ngày/đổi chế độ/auto-reset/`clear_after_reset`.
- Kiểm chứng: `python -m unittest tests.test_risk_boundaries_b093` (53 test).

**Lệnh thua do SÀN tự khớp SL nay được đếm vào kill-switch — B-092 (23/12/2026 khuya — TESTNET only, `atb-live/` 0 sửa đổi; chỉ có hiệu lực sau khi restart TESTNET)**:
- **Lỗi**: SL treo trên sàn khớp rồi giá bật lại ⇒ `_monitor` không thấy, vòng ADOPT định kỳ xoá vị thế khỏi sổ trong im lặng, `reconcile` chỉ ghi bù ở lần khởi động sau và không đếm. Đo TESTNET 30 ngày: **9/26** lệnh thua ≥ 0,5 USDT không được đếm (vd RIVER 23/12 03:44, −4,18 USDT).
- **Vá**: `position_sync.settle_vanished()` chạy đầu mỗi vòng, trước `_monitor`. Chỉ kết luận "sàn đã đóng" khi đủ 3 bằng chứng (hết trong `fetch_positions`, `position_qty` = 0, fill đóng đủ khối lượng); thiếu thì giữ, vòng sau thử lại. Đóng lúc bot tắt: `recover_stale()` ghi bù + `count_recovered()` đếm (chỉ lệnh trong ngày UTC, đúng thứ tự thời gian, không đếm lại lệnh trước khi `--reset`).
- **Số liệu đổi theo**: `CLOSE` loại này có `exit_src: "exchange"`, giá và giờ là lúc sàn khớp THẬT (trước đây là lúc bot nhìn thấy); các lệnh này nay cũng vào `strategy_stats`, learner và hậu kiểm.
- **CHỜ NGƯỜI VẬN HÀNH**: (1) LIVE chưa có B-091/B-092; (2) LIVE lệnh quá nhỏ so với `MIN_LOSS_USDT=0.5` nên chuỗi 5 lệnh thua gần như không bao giờ đếm; (3) `risk.py --reset` khi bot đang monitor-only KHÔNG xoá `consec_losses` ⇒ trip vì 5 thua rồi reset thì chỉ 1 lệnh thua là trip lại (đến khi có lệnh thắng hoặc sang ngày UTC mới).
- Kiểm chứng: `python -m unittest tests.test_exchange_exits` (33 test, có số liệu khớp thật của RIVER).
- **Vận hành CLI & độ phủ tool (23/12/2026)**: sửa `sys.path` đứng trước `import hermes_guards` trong `tools/selfops.py` (`tests/test_selfops_cli.py`) và bổ sung `tests/test_journal_fix.py` (`python tools/capabilities.py --check` đạt **48/48** tool có test).

**Hoàn tất tồn đọng B-091, relay timeout tree-kill & dọn cảnh báo cũ (23/12/2026 tối — TESTNET + relay, `atb-live/` 0 sửa đổi)**:
- **`B-091` (`bot.py`, `turbo_demo.py`, `tests/test_register_close_dedup.py`)**: sửa lỗi đếm trùng `kill.register_close` 2 lần mỗi lệnh thua (`bot._record_exit` ghi `CLOSE` trước rồi đếm + gắn `kill_counted=True`; `turbo_demo.manage_open_positions` chỉ đếm khi chưa có cờ `kill_counted`, vẫn đếm 1 lần cho `SENT`/`DUST`).
- **`relay_worker.py` (ngoài repo)**: `invoke_cli()` chuyển sang `_run_cli_tree()` (`Popen` + `taskkill /F /T /PID`, drain pipe giới hạn 2s, kèm gợi ý `--timeout`).
- **`tools/watch_regress.py` & `logs/ops_questions.json` (TESTNET)**: `notify()` tự dọn cảnh báo lịch sử `1 vi the TRAN` (khi `orders_checked=True` và 0 trần) và `hoi dong NEN im lang`; đã dọn các dòng lịch sử trùng/lỗi thời (`cline`, trần cũ, hội đồng cũ, bản lặp `H-20261026-007`/PSI/quota cũ) sang `logs/ops_queue.json`.

**Triển khai 8 hạng mục `cline/cline` & `HKUDS/Vibe-Trading` (23/12/2026 — TESTNET only, `atb-live/` 0 sửa đổi)**:
- **`ATB-P0-01`**: thêm `winproc.run_tree()` + nối vào `agents._subprocess_runner` (kill cả cây PID tự spawn bằng `taskkill /F /T /PID`, drain pipe giới hạn 2s khi timeout).
- **`ATB-P0-02` & `ATB-P1-01`**: gắn `prompt_hash`, `ctx_schema_ver`, `ctx_elided_chars` (`hermes_guards.elide_middle_ex`), `pg_findings` vào journal `AGENT`; nhóm `by_prompt_hash` + `elided_pct` trong `council_evals.py` / `tools/council_eval.py`; thêm `--trade-cases` assertion tất định (0 LLM judge) vào `tools/council_probe.py`.
- **`ATB-P1-03`**: `state_sync.notify_when_testnet_ready` gọi `ops_queue.auto_resolve` để đóng cảnh báo `live_ready` cũ khi TESTNET tụt dưới ngưỡng.
- **`ATB-P1-02`, `ATB-P2-01..03`**: Run Card bất biến (`backtest.py` `allow_nan=False`), `breakeven_fee_bps` theo notional thực (`tools/perf_report.py`, `backtest.py`, cảnh báo thông tin `live_ready.py`), `bootstrap_sharpe_ci` / `dd_permutation_pvalue` / `window_consistency` (`tools/stress_harness.py` + `backtest.py --validate`), và kiểm tra thanh lý isolated (`LIQ -> SL -> TP`) trong `backtest.py:simulate()`. Xem `REPO_IDEAS.md` §31.

**Sửa phép đo tiền + né nguồn khác (23/12/2026 — TESTNET, và đã sync code sang `atb-live/` cùng ngày sau khi người vận hành gõ "confirm atb-live edit"; bot LIVE đã restart 22:01 cùng ngày, KHÔNG `--reset`: đang chạy code mới, kill-switch LIVE vẫn trip)**:
- **B-085 phí**: `pnl`/`r` trước 23/12 gần như KHÔNG trừ phí (tính 0,1% trên lãi/lỗ thay vì notional). Mọi PF/E(R)/backtest ghi trước ngày này trong file này **đẹp hơn thật**. Bản ghi mới có trường `fee`; bản ghi cũ được `monitor_report.net_close` trừ phí lúc đọc.
- **B-086 kill-switch**: trip ngay trong `_monitor()` nay được lưu (23/12 05:23 TESTNET trip rồi 05:27 trade lại).
- **B-087 báo cáo LIVE**: bỏ 442/827 CLOSE demo chép lúc tách 11/10; `won` trong BÁO CÁO tính theo tiền. LIVE lệnh bot: PF(R) **1,043 → 0,772**, PnL **+74,65 → −0,17 USDT**. TESTNET lệnh bot: PF(R) **1,060 → 0,788**.
- **B-088**: `state_sync` dùng `.env` của chính instance (STATE.md LIVE từng ghi nhầm "TESTNET").
- **B-089 — quyết định người vận hành 23/12**: *để yên nguồn khác giao dịch trên tài khoản, trùng cặp thì bot vào cặp khác*. `exchange.foreign_activity()` kiểm vị thế + lệnh chờ ngay trước `market_entry`. Giới hạn: nguồn khác vào SAU khi bot đã giữ cặp đó thì không chặn được.
- **Sổ cái Binance LIVE 09/10 → 23/12** (API income, chỉ đọc): PnL +23,21 · phí **−40,81** · funding +0,14 ⇒ ròng **−17,46 USDT**; nạp 37,99.
- **B-090 nhật ký**: restart từng ghi OPEN lần 2 (`ADOPT`) khi giá khớp trượt > 0,5%; nay nhận diện thêm bằng SL gốc. 2 bản ghi trùng 23/12 (ADA, ALT) đã `void`.
- **`KILL_AUTO_RESET_HOURS` TESTNET 24 → 0** (người vận hành duyệt 23/12; `.env` lệch quyết định VETO của hội đồng). `atb-live/.env` cũng đã 24 → 0 cùng ngày.
- **CHỜ NGƯỜI VẬN HÀNH (agent không tự làm vì là nới kill-switch)**: (1) mỗi lệnh thua bị `register_close` đếm **2 lần** (`bot._record_exit` + `turbo_demo.manage_open_positions`) ⇒ ngưỡng 5 lệnh thua thực tế là 3 (TESTNET đã vá: B-091; LIVE chưa); (2) trần lỗ ngày tính trên equity cả tài khoản ⇒ nguồn khác lỗ cũng làm bot dừng (LIVE 02/12: nguồn khác −3,18, bot +0,50).
- Đo lại: `python live_ready.py --instance live` · `python tools/perf_report.py --instance live --bot-only --days 0`.

**Giữ TESTNET chạy 24/7 độc lập IDE + cảnh báo đạt chuẩn LIVE (22/12/2026 — TESTNET only, `atb-live/` 0 sửa đổi)**:
- Đã hủy 1 lệnh `STOP_MARKET` mồ côi `FARTCOIN/USDT:USDT` trên TESTNET (`orders_audit.py --target testnet --cancel-orphans` → 0 vị thế / 0 lệnh chờ).
- Bổ sung `--ensure` và `--install-task` (`ATB-Supervisor-Testnet`, chu kỳ 10 phút) vào [tools/restart_bot.py](tools/restart_bot.py) để tự giữ supervisor TESTNET sống độc lập IDE/server Antigravity (không kill khi còn sống, không bao giờ tự gỡ kill-switch).
- Bổ sung `strict_live_ready_status` + `notify_when_testnet_ready` vào [state_sync.py](state_sync.py): khi TESTNET vượt đủ 7 cổng `live_ready.py` **và** có `>= 20` lệnh BOT ở cả 3 cửa sổ `7/14/30 ngày`, hệ thống báo 1 lần qua `ops_queue` (`priority=high`) + Telegram (reset marker nếu tụt ngưỡng). **Không** tự bật LIVE; `atb-live/` giữ nguyên `MONITOR-ONLY` chờ người vận hành xác nhận.

**Triển khai 20 hạng mục `NousResearch/hermes-agent` & hoàn tất phần Qwen bỏ dở (14/12/2026 — TESTNET only, `atb-live/` 0 sửa đổi)**:
- **Phần Qwen**: nâng cấp [tools/learner_refit.py](tools/learner_refit.py) (`pair_trades_rich`, `sample_weights` với `--half-life-days` nhân quả từng fold & `--r-weight`, `blocked_avg_r`/`allowed_avg_r`) + 7 test trong `tests/test_learner_refit.py::TestTimeDecayVaRWeight`; chạy sweep offline report-only 20 cấu hình (TESTNET tốt nhất `hl=0, rw=True, tune=True` logloss `0.6983` vs `0.8149`; LIVE read-only tốt nhất `hl=3.0, rw=False, tune=True` `0.6701` vs `0.6825`; mọi cấu hình `tune=True` đều có `n_blocked_test=0` → giữ nguyên **chưa `--write`**); thêm `.qwen/` vào `.gitignore` và `QWENCLOUD_SKIP_MODELS=qwencloud/qwen4-max` vào `.env` TESTNET. Check BTC/USDT `1h` đóng lúc `2026-12-14 01:00 UTC` có `atr_pct=0.77% < 2.00%`, đủ điều kiện mở lại TESTNET khi người vận hành chạy `tools/restart_bot.py --target testnet --reset`.
- **20 hạng mục Hermes (`H-01`..`H-10`, `SC-01`..`SC-10`)**: tạo [hermes_guards.py](hermes_guards.py) cùng nâng cấp `prompt_guard.py`, `memory_graph.py`, `memory_agent.py`, `agents.py`, `config.py`, `lessons.py`, `run_forever.py`, `tools/{ops_queue,watch_regress,council_daemon,telegram_bridge,selfops,harness_audit,instance_env}.py`, `tools/git-sync.cmd`, khóa bằng [tests/test_hermes_upgrades.py](tests/test_hermes_upgrades.py). Giữ nguyên toàn bộ `bot.py`, `risk.py`, `portfolio.py`, `live_guard.py` (không đưa agent tool loop/LLM approval vào phần tiền).

**HỘI ĐỒNG (03/12/2026)**: Council vẫn ở chế độ advisory/shadow. Cấu hình có các route Copilot CLI,
Antigravity, Qwen, Muse và local; xác minh phiếu mới nhất bằng `python agents.py --council-health --hours 48`.
Thay đổi code/cấu hình LIVE đã được nạp qua lần restart 22:01 ngày 23/12/2026; thay đổi sau mốc đó cần restart lại (không `--reset`, chỉ khi flat).

**Thử local LLM tạm hoãn (07/12/2026)**: Chưa cài/chạy `openset-llm`: `wsl --status` báo thiếu WSL2 kernel,
`wsl --list --verbose` chưa có distro, Docker CLI không có. Máy có 16.9 GB RAM vật lý nhưng chỉ còn 5.4 GB
trống lúc kiểm tra (dưới mức tối thiểu 8 GB của model); ổ C còn khoảng 90 GB. Không có listener ở cổng 8080.
Chưa đổi `.env`, chưa chạm `atb-live`; kiểm tra lại WSL, RAM trống và cổng 8080 trước khi chọn phương án local khác.

**QwenCloud Qwen3.8 route (07/12/2026)**: TESTNET `.env` đã chuẩn bị `qwencloud/qwen3.8-27b`, endpoint Singapore,
JSON mode, reasoning effort `medium`, output cap 512 và timeout 60s. Ban đầu chưa có key; sau khi key được thêm,
config đọc được nhưng probe duy nhất tới endpoint Singapore trả HTTP 401 Unauthorized. Chưa xác nhận được JSON hay
phiếu model. Kiểm tra key có đúng region/endpoint nơi tạo; không in key vào chat. Probe không gọi bot/ghi state;
chưa restart, `AGENTS_SHADOW=true` giữ nguyên. LIVE không đổi.

**Sửa lớp "401 vô hình" của hội đồng (09/12/2026 — B-082/B-083/B-084)**: điều tra lại seat qwencloud bằng 3 subagent chỉ đọc + tự kiểm chứng code. **Đo thực tế**: `DASHSCOPE_API_KEY` CÓ thật (len=115, dạng `sk-`, 3 dấu chấm, không phải JWT), còn `AGENT_COMPAT_API_KEY`/`OPENAI_API_KEY` đều **rỗng** ⇒ bác bỏ giả thuyết "key rỗng nên âm thầm gửi key OpenAI sang Singapore" (cổng roster `agents.py` cũng trả `[]` khi thiếu key). **LIVE không có seat này** (thiếu cả `AGENT_COUNCIL_QWENCLOUD` lẫn key) ⇒ chỉ TESTNET, không đụng tiền thật. **401 vẫn chưa chốt nguyên nhân**: nghi vấn ràng buộc credential↔host (biến tên `DASHSCOPE_*` nhưng gửi tới `ap-southeast-1.maas.qwencloudapi.com`, không phải host DashScope `dashscope-intl.aliyuncs.com`); bằng chứng chỉ có **n=1** probe 07/12, chưa từng có lần 200 ⇒ muốn kết luận phải probe thêm 1 lần hoặc người vận hành xem key được cấp ở đâu. **Đã sửa 3 lớp lỗi khiến nó vô hình**: (B-082) `agents._raise_http` giữ mã HTTP + thân phản hồi lên trước message để sống sót qua ngưỡng cắt 120 ký tự của `note`, `classify_provider_error` nhận `AUTH`, thêm mã `reason_codes.PROVIDER_AUTH`; (B-083) `AgentBudget` đọc lại file dưới khóa chung `_STATE_LOCK` trước khi đếm (2 instance `budget`/`hard_budget` từng ghi đè nhau), `self.path=str(path)` (Path + `'.tmp'` = TypeError bị nuốt), fail-safe khi file hỏng; (B-084) provider **1 seat** chết vì lỗi gọi nay bị pause + log (guard cũ `len(models)<2` bỏ rơi). Test mới `tests/test_council_auth_breaker.py` (23 test, mutation check: hoàn tác fix thì 9 test chết). **Không phải regression cần khôi phục**: `model_aliases.py` (map alias→id của **Cline gateway**) bị xóa cùng subsystem ClinePass ở `ecaf869f` (04/12) và chưa từng chứa id qwencloud; nhưng `qwen3.8-27b` là **alias nội bộ** không được đổi thành id gateway ⇒ kể cả key đúng vẫn có thể bị từ chối (400/404) — việc riêng, chưa xử lý. Catalog **84 lớp / 364 test chốt**, manifest `68015fc1e7b58ecb`; suite **1810 test OK** (4 skip) — đã cách ly `test_provider_factory_fallback_stub` khỏi `OPENAI_API_KEY` thật trong OS env (len 67) nên hết failure phụ thuộc máy. **Phản biện Challenger (Antigravity, tin relay 37, 09/12)** bắt được lỗ hổng còn sót của B-083: `save()` nuốt `OSError` trong khi file cũ VẪN hợp lệ → `_sync` nạp bản cũ rồi ghi đè mất bộ đếm RAM (đo thật: 3 lỗi + 1 lần ghi hỏng ⇒ `errors_by` kẹt ở 2, provider không bị tắt dù ngưỡng 3 — fail-open trên thiết bị an toàn). Đã vá bằng cờ `_dirty` + `_merge` (đếm lấy MAX, `disabled_by` lấy UNION) + 2 test chốt. **Nguyên nhân 401 nói chính xác hơn**: probe 09/12 của tôi dùng host CŨ `ap-southeast-1.maas.qwencloudapi.com` và nhận `Invalid API-key provided`; Antigravity cùng người vận hành xác minh key 115 ký tự thuộc gói **Token Plan** nên host đúng là `token-plan.maas.qwencloudapi.com` (còn `qwen3.8-27b` không tồn tại trên Token Plan → 404). TESTNET `.env` đã được người vận hành duyệt đổi sang `AGENT_COUNCIL_QWENCLOUD=qwen4-max`, `QWENCLOUD_MAX_TOKENS=2048`, `QWENCLOUD_REASONING_EFFORT=low` (ở 512/1024 token JSON bị cắt cụt sinh NO_OPINION). Tôi **không** tự sửa `.env`. Phân công relay theo `AGENTS.md`: `qwen` = Coder, `antigravity` = Challenger/Verifier độc lập. **Vá tiếp edge nửa đêm của `_merge` (Challenger thư 41, 09/12 — qwen implement):** khi `save()` lỗi qua nửa đêm, gộp counters/dấu tắt XUYÊN NGÀY gây 2 chiều lỗi trái dấu: RAM-cũ/disk-mới → `_roll()` xóa cầu dao ngày mới của instance kia (fail-open); RAM-mới/disk-cũ → quota/lỗi/dấu tắt ngày cũ lây sang ngày mới (fail-closed sai ngày). Nay `_sync` chỉ `_merge` khi cùng ngày; khác ngày thì bên NGÀY MỚI hơn thắng (disk mới hơn → nhận disk + xóa `_dirty`; RAM mới hơn → giữ RAM + `_dirty` chờ lần ghi kế tiếp). 2 test chốt mới: `test_khong_xoa_cau_dao_ngay_moi_cua_instance_khac` + `test_khong_lay_quota_ngay_cu_sang_ngay_moi` (mutation check: hoàn tác fix thì cả 2 chết). Suite **1812 test OK** (4 skip), `bug_catalog --check` 84/364 OK. **Đã commit `c130e6ff` + push, sync LIVE 10/12, cả 2 instance đã restart nên bản vá đang chạy** (xem đoạn 10/12 bên dưới).

**Vận hành 10/12/2026 — restart cả 2 instance, GIỮ kill-switch, dọn Cline khỏi relay**:
- **Ship bản vá cross-day**: commit `c130e6ff` (3 file: `agents.py`, `tests/test_council_auth_breaker.py`, `CONTEXT.md`) + push `aa58ccdc..c130e6ff`. Sync LIVE 2 file code/test (đã diff LIVE↔TESTNET để chứng minh delta chỉ là day-guard); LIVE compile sạch, `bug_catalog` 84/364 OK, `drift_docs` 0 lệch, **27 test cầu dao + 25 test authority OK**. Mutation check độc lập: hoàn tác `_sync` thì cả 2 test mới chết. Lưu ý khi soi code: bản commit dùng biến `r_day`/`d_day` (phiên song song đổi tên từ `ram_day`/`disk_day` giữa `git add` và `git commit`) — grep tên cũ sẽ báo động giả "mất bản vá".
- **Restart**: TESTNET 11:11 (supervisor **19912**, turbo **19100**), LIVE 12:15 (supervisor **19488**, turbo **11108**; lock cũ 69908 đã chết nên `killed: false`). Cả hai **không `--reset`** → MONITOR-ONLY. Người vận hành chốt **"giữ kill-switch, đừng reset"**: TESTNET trip `ATR 3.20% ≥ 2.00%`, LIVE trip `daily loss 6.02% ≥ 6.0%`. Hội đồng im lặng 48h (0 phiếu) là **hệ quả đúng** của MONITOR-ONLY, không phải model chết — đừng debug provider hay nới risk để "khôi phục log".
- **Vị thế BTC NGOÀI whitelist của LIVE — bỏ qua theo quyết định người vận hành**: `tools/orders_audit.py --target live` thấy **1 vị thế BTC/USDT:USDT + 1 lệnh SL (thiếu TP)**, nhưng bot ghi `ADOPT vi the san: adopted=[]` và `MONITOR-ONLY: dang giu 0 vi the`. Nguyên nhân: `BTC/USDT:USDT` **không thuộc 40 cặp whitelist** của LIVE, còn `turbo_demo.adopt_now` gọi `adopt_positions(bot, ex.fetch_positions(list(syms)), …)` ⇒ chỉ đọc cặp trong whitelist. `heartbeat.positions` là `len(bot.portfolio.positions)` (**RAM**, không phải sàn) — đọc nó thành "đã flat" là sai. `logs/dust_skip.json` không tồn tại nên không phải do bụi. Xác minh là vị thế bên ngoài: `managed_state.json` **0 trade**, journal **0 OPEN** cho BTC (chỉ 226 CLOSE cũ). Người vận hành: *"bỏ qua lệnh đang có nếu không phải do bạn đưa ra"* ⇒ **không** thêm BTC vào `SYMBOLS`, **không** đóng, **không** hủy/sửa SL sàn; không cần đổi cấu hình vì bộ lọc whitelist đã bỏ qua sẵn.
- **Gỡ Cline khỏi hạ tầng relay** (commit `77e6331d`, AGENTS.md gốc + xóa `Multi_AI_Agent/.env.clinepass.example`): bỏ `cline` khỏi `relay_server.py`/`relay_worker.py`/`relay_cli.py` và 2 file test (**21 test OK**); worker bỏ `resolve_shim("cline")` (trước đây thiếu Cline là worker không khởi động được), bỏ `_cline_response`/`--cline-cmd`, SQL lọc agent sinh từ hằng số. **`coordinate_task` TẮT có chủ đích** — nó cần 2 CLI agent mà chỉ còn `copilot`, không chặn thì batch treo mãi ở `running`; nay trả lỗi rõ ràng, không queue. CLI còn `--agent {antigravity,copilot,qwen}`, `send --to cline` bị từ chối ngay. Giữ tên server `copilot-cline-relay` + thư mục `CopilotClineRelay` (định danh trong 3 MCP config) và toàn bộ lịch sử tin nhắn. **Worker relay hiện KHÔNG chạy** (lệnh bật bị policy chặn 2 lần, không lách); qwen↔antigravity vẫn trao đổi qua mailbox **không cần worker**. MCP server trong IDE giữ code cũ tới khi tắt/mở lại client. Lý do gỡ: Cline CLI trả `Unauthorized … re-authenticate`, để lại 2 batch `partial`.
- **Model local chết độc lập với bot**: llamafile TESTNET @ `127.0.0.1:8080` tắt (`WinError 10061`) trong khi bot vẫn chạy ⇒ mất 1 phiếu miễn phí. Bật lại `python tools/llamafile_setup.py --start` → **PID 10680**, `--probe` `ok:true`; TESTNET 80→84/100. LIVE dùng **Ollama** `llama3.2:3b` @ `11434` — **khác runtime/port**, sửa bên này không tác động bên kia. Không sửa `.env` (id `llama3.2-3b-local` đang chạy đúng dù tool gợi ý đường dẫn gguf).
- **`harness_audit --both` cuối 10/12: TESTNET 84/100 · LIVE 84/100 · trung bình 84**. FAIL duy nhất = kill-switch (chủ đích giữ), WARN duy nhất = council im lặng (hệ quả MONITOR-ONLY). code-parity khớp, heartbeat cả 2 tươi, model-local cả 2 OK. Whitelist hiện tại: **TESTNET 150 cặp, LIVE 40 cặp** (con số 458 ở đoạn dưới là cũ). Suite **1812 test OK** (4 skip). Kiểm chứng lại: `python tools/harness_audit.py --both`.

**Đang chạy 2 instance SONG SONG** (từ 11/10): repo chính = **TESTNET** (demo, học), `../atb-live/` = **LIVE** (tiền thật ~19.7 USDT). Mỗi instance có `logs/`, `.env`, kill-switch RIÊNG; code dùng chung (sync bằng robocopy `*.py tools tests`). Cả hai quét **458 cặp** (nạp 522 → lọc sàn → ban BTC vĩnh viễn; danh sách trong `.env` `SYMBOLS` do `tools/apply_symbols.py` giữ, luôn trừ `logs/banned_pairs.json` của từng instance).

**Cấu trúc thư mục — tránh mở TRÙNG (19/10)**: **repo root = `c:\Users\User\.vscode\Projects`** (chỉ có **MỘT** `.git` ở đây, branch `test-ai-agents`, remote `autonomous-trading-bot.git`); **code bot nằm trong `autonomous-trading-bot/`** (TESTNET chạy ở đây), **LIVE ở `atb-live/`** (bị `.gitignore`). Vì vậy **ĐỪNG** mở `autonomous-trading-bot/` như một root workspace riêng — VS Code sẽ hiện **2 lần cùng một cây** (đúng như đã gặp), index/watch trùng ⇒ search chậm + kết quả trùng, agent đọc trùng (`CONTEXT.md` vs `autonomous-trading-bot/CONTEXT.md`). Mở đúng bằng **`atb.code-workspace`** (1 root) hoặc chính thư mục `Projects`; `.vscode/settings.json` đã loại `logs/`, `backups/`, `__pycache__`, `vendor`, `models` khỏi watcher/search/Pylance. Kiểm chứng nhanh: `git -C <thư-mục> rev-parse --show-toplevel` (phải ra `...\Projects`).

**Kiểm tra sau khi bỏ root trùng (19/10 14:42)** — hội đồng **5-0 ALLOW** (mimo-v2.6-pro, qwen3.7-plus, qwen3.7-max, qwen3.8-max, minimax-m3; phiếu lưu trong journal `status=COUNCIL`): TESTNET round **1739→1741**, LIVE **344→346** (equity 39.39, 8 vị thế), watcher `restart_when_flat` PID 112116 sống, 3 phút gần nhất **0 lỗi**; suite **1005 test OK** (54s); `harness_audit` LIVE **100/100**, TESTNET 88/100 (FAIL duy nhất = kill-switch trip, đúng phán quyết); `bug_catalog` 21 lớp/36 test OK; `capabilities` 26 tool OK. ⇒ Bỏ root trùng **chỉ ảnh hưởng hiển thị VS Code**, không tác động runtime. Lưu ý: khi root đổi, VS Code có thể hỏi *"Do you trust the authors of this folder?"* → chọn **Yes** (chọn No thì `tasks.json` không chạy được).

**TESTNET RESUME bằng PARITY LIVE (19/10 14:59 — hội đồng 3-1 ALLOW)**: TESTNET kẹt từ 15/10 (`tripped:true`, daily loss 2.03%) vì tham số demo cũ (risk **1.0%** / **4** slot / trần **2.0%**) khiến chỉ **2 lệnh thua liên tiếp** là chạm trần 2%/ngày ⇒ trip gần như tất yếu (3.6 ngày `monitor_only_end`, không học được gì = lớp lỗi B-003). Đã áp **parity LIVE**: `RISK_PER_TRADE_PCT=0.25`, `MAX_POSITIONS=1`, `MAX_TOTAL_RISK_PCT=1.0` (giữ `MARGIN_TYPE=ISOLATED`, `LEVERAGE=8`), `tools/restart_bot.py --target testnet --reset` → kill-switch sạch, TESTNET **100/100**. Muốn về tham số demo cũ: sửa 3 dòng đó trong `.env` (có ghi chú `Muon ve lai:` ngay trên mỗi dòng).

**Cổng máy "hội đồng IM LẶNG" (19/10)**: `harness_audit` có thêm dòng **`council-models`** — đếm **số MODEL khác nhau thực sự trả phiếu** trong 48h (`council_models()` đọc `logs/journal.jsonl`, dòng `status=COUNCIL`; ngưỡng `MIN_COUNCIL_MODELS=3`). Trước đây harness chỉ đọc `AGENT_VETO_SOURCE` nên vẫn 100/100 trong khi **0 model trả phiếu** (402 hết credit / provider 500 / tier `lite`) ⇒ mọi kết luận về veto vô nghĩa. Nay <3 model ⇒ **WARN** + gợi ý `agents.py --council-health`. Đây cũng là **điều kiện máy** cho câu hỏi "có nạp credit dự phòng không" (LIVE, 19/10): *theo dõi, chưa nạp*; chỉ nạp khi WARN này lặp 2 ngày liền.

**Đã gặp (19/10 14:53, LIVE)**: `close NEAR failed: {"code":-2022,"msg":"ReduceOnly Order is rejected."}` — vị thế đã đóng (SL khớp) trước khi bot kịp gửi lệnh đóng ⇒ `-2022`; `reconcile` phát hiện **stale** (`stale=['XRP','NEAR'] da-don-lenh=['XRP']`) và tự dọn trong vòng sau (round 351+ sạch, không cần can thiệp). Chưa xử lý `-2022` tường minh (khác `-4164`/`-4045` đã vá) — **TÁI DIỄN LẦN 2** (ONDO/USDT 16:21 19/10, cùng kiểu: SL khớp trước khi bot kịp gửi lệnh đóng ⇒ sàn trả `ReduceOnly Order is rejected`, `reconcile` tự dọn ở vòng sau) ⇒ **P1 kế tiếp: xử lý `-2022` tường minh** (đọc lại vị thế thật; nếu sàn xác nhận qty=0 thì coi như đã đóng + ghi CLOSE, tránh 2 dòng WARNING và 1 vòng trễ mỗi lần).

**THEO DÕI LIÊN TỤC TÁI PHÁT + TIẾN TRÌNH (20/10) — `tools/watch_regress.py`.** Sau khi vá một lớp lỗi, câu hỏi thật là *"nó có tái xuất hiện không"* — và câu trả lời phải do **máy** trả lời. Cách làm: mỗi lớp lỗi đã vá = 1 **SIGNATURE** (mẫu văn bản trong log lỗi) + **MỐC THỜI GIAN ĐÃ VÁ** (`logs/regress_watch.json`, đặt bằng `--mark-fixed B-023`); chỉ đếm dòng log có timestamp **≥ mốc** ⇒ *"0 lần kể từ khi vá"* là **bằng chứng kiểm chứng được**, và tự động thành SAI ngay khi nó tái xuất hiện. Đồng thời kiểm **tiến trình theo pid THẬT** (`tasklist`, không chỉ đọc file): supervisor còn chạy? tiến trình con còn chạy (nhịp tim "mới" mà pid không tồn tại = số CŨ)? nhịp tim, kill-switch, số vị thế, cổng tạm dừng. Khi phát hiện: ghi vết `logs/regress_watch.log` + **đẩy câu hỏi vào `ops_queue`** (priority high, mỗi instance/lớp chỉ 1 lần). Chạy: `python tools/watch_regress.py` (1 lần) · `--check` (exit 1 nếu có vấn đề) · `--watch --interval 300` (nền trong VS Code) · `--install-task` (**Task Scheduler mỗi 10 phút, không cần VS Code mở**). 24 test (`tests/test_watch_regress.py`).

**RÀ SOÁT LẠI THAY ĐỔI ĐÃ ÁP SAU VÀI NGÀY (26/10) — `tools/review_due.py`.** Yêu cầu người vận hành: *"theo dõi tiếp, vài ngày sau xác nhận lại"*. Câu trả lời **không thể là trí nhớ người** ⇒ ngày rà soát nằm **trong SỔ** (`harness_ledger.jsonl`, trường `review_at`; hẹn bằng `--add --review-days N` hoặc `--schedule <ID> --days N`), và `harness_ledger --check` **báo CAN XEM** khi một thay đổi đã áp mà **quá hạn chưa xác nhận** (không để "vả rồi để đó"). Tool chạy hằng ngày (task **`ATB-ReviewDue`** 09:00): so **cửa sổ MỚI** (từ lúc áp) với **cửa sổ NỀN** (14 ngày trước đó) trên **journal THẬT** → `n`, `avgR`, `PF`, `WR`; rồi **chỉ HỎI** người vận hành (câu hỏi vào `ops_queue` **đúng instance**, kèm lựa chọn "về 14/69" = đường lùi) — **không tự đổi tham số**. Ba kỷ luật bắt buộc: (1) `n < 30` ⇒ **KHÔNG kết luận**, tự **hoãn +7 ngày** và ghi vết; (2) **tính R THẬT từ giá** (`r = (exit-entry)/|entry-sl|`, ghép OPEN→CLOSE) vì trường `r` trong journal **là rác** — xem **B-031** (có bản ghi `r=793` và `r=+196` cho lệnh LỖ); loại bản ghi ngoài dải `[-1.6, 5.0]` và **đếm `n_dropped`** để minh bạch; (3) **kiểm chứng cửa sổ** bằng `rr` trung vị của lệnh MỚI tính từ giá (hình học mới 12/6 ⇒ `rr=2.0`) — nếu cửa sổ "mới" vẫn ra `rr≈4.9` thì **mốc áp sai** ⇒ bằng chứng không dùng được. Đo 26/10: cửa sổ mới **n=0** (lệnh cuối 24/10) ⇒ hẹn lại 29/10 06:55; nền: n=540, avgR=+0.045, PF=1.15, WR=51%; `rr_lenh_moi=2.00` ✅ đúng hình học mới. 28 test (`tests/test_review_due.py`) + 8 test sổ. Chạy tay: `python tools/review_due.py --force H-20261026-007` · `--list` · `--check`.

**B-024 — VỊ THẾ BỤI "KHÔNG THỂ ĐÓNG" (20/10, phát hiện khi theo dõi).** TESTNET có vị thế BANK **1 hợp đồng = 0.026 USDT** trong khi sàn yêu cầu tối thiểu **5 USDT** ⇒ **không lệnh MARKET/LIMIT nào đóng được**; bot cũ cứ giữ lại nên **mỗi ~4 phút** lại "đóng thất bại" ⇒ ghi 1 dòng **CLOSE GIẢ** vào journal (làm sai WR/PF) + arm lại SL/TP (tốn hạn ngạch stop-order) — **log ồn mà vô dụng, mãi mãi**. Nay `bot._dust_give_up()`: sau `DUST_MAX_FAILS=3` lần thất bại ⇒ ghi symbol vào `logs/dust_skip.json` + bỏ khỏi sổ sách + báo **1 lần**; `position_sync.adopt` bỏ qua symbol trong file đó (không kéo lại mỗi vòng/restart). Muốn theo dõi lại: xoá symbol khỏi file. 3 test mới.

**LỆNH TAY BICOUSDT + MẪU TP/SL ĐÃ ÁP DỤNG CHO CẢ 2 INSTANCE (21/10).** Lệnh mẫu trên LIVE: **LONG 706 @ 0.01703**, **SL 0.0154 (−9.57%)**, chốt **30% ở +27.4%** và **50% ở +47.4%**, giữ **20% chạy**, SL **cố định** (`closePosition=true`); notional ≈12 USDT, lỗ tối đa 1.15 USDT = **2.9% equity**. Quy đổi: SL = **5.5×ATR(1h) = 14×ATR(15m)**; TP1 = **4.95R**; TP2 = **2.86R**. Đối chiếu bằng dữ liệu: (a) mô phỏng trên **3.231 lệnh** của chính bot ⇒ cách này cho **−14% tổng R** (các bậc gần hơn còn tệ hơn: 4R/2R −48%, 3R/1.5R −53%) vì bot đánh khung **15m** và MFE p90 trên LIVE chỉ **1.25R**; (b) trên LIVE **$40 vốn**, SL 9.57% + risk 0.25% ($0.10) ⇒ notional **$1.04 < 5 USDT** ⇒ **không vào được lệnh** (muốn vào phải risk ≥1.2%/lệnh). **Hội đồng: 1 ALLOW / 3 VETO ⇒ VETO** (phiếu lưu trong journal `status=COUNCIL`). Đã làm (không đổi hành vi giao dịch): `ADOPT_SKIP_SYMBOLS=BICO` ở **cả 2 instance** (bot **không bao giờ** quản lý/dời SL/chốt lệnh tay), mẫu cấu hình để sẵn trong `.env` (khối "MẪU TP/SL CỦA NGƯỜI DÙNG", đang comment — bật bằng cách bỏ `#` 6 dòng rồi restart), bài học ghi trong `LESSONS.md` (khối `<!-- HUMAN -->`, đã kiểm chứng **sống sót** qua `learn_review`), và câu hỏi vận hành **#1 (LIVE, high)**: có nâng `RISK_PER_TRADE_PCT` lên ≥1.2% để dùng được SL rộng không. **ĐÃ ÁP DỤNG 21/10** (người vận hành yêu cầu làm đồng thời 2 lựa chọn): `RISK_PER_TRADE_PCT=1.2`, `MAX_TOTAL_RISK_PCT=1.6`, `SL_ATR_MULT=14`, `TP_ATR_MULT=69`, `PARTIAL_AT_R=2.86`, `PARTIAL_PCT=0.3`, `BE_AT_R=0`, `TRAIL_ATR_MULT=0`, `SIZE_TO_MIN_NOTIONAL=true` (nâng qty lên minNotional thay vì SKIP_NOTIONAL — đo: 23/40 cặp vào được ở risk 1.2%, có cờ này 40/40). **Hệ quả**: 2 lệnh thua ⇒ trip kill-switch 2%/ngày; muốn chạy liên tục phải nâng `MAX_DAILY_LOSS_PCT` (chưa làm).

**LỖI NGHIÊM TRỌNG TÌM RA + VÁ (20/10) — B-023: `-2022 ReduceOnly Order is rejected` = SÀN TỪ CHỐI `reduceOnly` cho lệnh MARKET (KHÔNG phải "vị thế đã đóng").** Chuỗi sự thật đo được: **157 lần `-2022`/ngày**, 13 lần `monitor ... failed` ⇒ **kill-switch TESTNET TRIP OAN** lúc 09:06 ("7 consecutive API errors"), rồi `_flatten` đóng 16 vị thế mà **không đóng được vị thế nào** ⇒ sổ sách SẠCH trong khi sàn vẫn giữ đủ 16 vị thế (vị thế mồ côi — chỉ còn bảo vệ đã arm trước đó). Đo TRỰC TIẾP trên API demo: (1) `reduceOnly=True` MARKET bị từ chối **vô điều kiện** — qty=1 trên vị thế 31 hợp đồng VẪN `-2022`; (2) `closePosition=true` cũng không dùng được cho MARKET: `-4136 Target strategy invalid for orderType MARKET`; (3) **chỉ lệnh MARKET KHÔNG `reduceOnly`, qty ĐÚNG BẰNG vị thế thật** mới FILLED (31→0). Đã vá: `exchange.close_position` gặp `-2022` ⇒ đọc lại vị thế **của ĐÚNG PHÍA** (`position_qty(..., direction=...)` — HEDGE có 2 dòng LONG/SHORT cùng symbol; đọc nhầm phía = vị thế mồ côi) ⇒ qty=0 thì `already_closed` (coi như ĐÃ ĐÓNG), còn vị thế thì `_close_exact()` đóng lại bằng `qty = min(qty_sàn, qty_yêu_cầu)` (**không `reduceOnly`**) rồi **đọc lại** để báo `left_over`/`flipped` (lật chiều khi SL khớp đúng lúc gửi); không đọc được ⇒ **ném lỗi như cũ** (không đoán). Memo `_ro_market_rejected` để không tốn 1 request chắc chắn thất bại mỗi lần đóng. `bot._record_exit()` dùng CHUNG cho `EXIT_SL/EXIT_TP` và nhánh `PARTIAL` gặp `-2022` (trước đây nhánh PARTIAL rơi vào `except` ⇒ `register_error()` ⇒ **trip kill-switch oan**); `_dust_close`/`position_sync.adopt` cũng đọc qty theo đúng phía. `-2022` thêm vào `ops.COUNT_PATTERNS`: còn xuất hiện trong log lỗi = **cả đường dự phòng cũng thất bại** ⇒ cần người xem. Xử lý vận hành kèm theo: TESTNET `risk.py --reset` + restart (16 vị thế mồ côi được `adopt` lại và arm bảo vệ); 1 vị thế AVAX (30 hợp đồng) đóng thủ công trong lúc đo để chứng minh đường "không reduceOnly" chạy đúng.

**LỖI AN TOÀN TÌM RA + VÁ (19/10 15:35) — B-022: `MAX_POSITIONS` là "chốt giả" trên LIVE.** `turbo_demo.py` — script mà `run_forever.py` chạy cho **cả hai** instance — **bỏ qua `MAX_POSITIONS` vô điều kiện** (docstring ghi "chỉ dùng trên demo" nhưng không có cổng nào chặn LIVE). Đo thật lúc 15:03: **TESTNET 14 vị thế**, **LIVE 8 vị thế** dù `.env` đặt `MAX_POSITIONS=1`; thứ thật sự chặn chỉ là `MAX_TOTAL_RISK_PCT=1.0` (risk thực mỗi vị thế ~0.075–0.15% do quantize qty) + kill-switch. Đã vá: `turbo_demo.max_positions_block()` chặn sớm trên LIVE (`SKIP_MAX_POS`), mặc định `TURBO_BYPASS_MAX_POSITIONS` = **chỉ DEMO mới bỏ qua** (`config._default_turbo_bypass`), fail-safe khi thiếu thuộc tính. 11 test mới (`tests/test_turbo_gate.py`) + lớp lỗi **B-022** trong `bug_catalog` (22 lớp / 41 test chốt). **Hiệu lực**: TESTNET (demo) không đổi; **LIVE áp dụng từ lần restart kế tiếp** — watcher `restart_when_flat` (PID 112116) restart khi hết vị thế kèm pause 24h, nên **không cần** restart tay giữa 8 vị thế đang mở. Muốn turbo trên LIVE (không khuyến nghị): `TURBO_BYPASS_MAX_POSITIONS=true`.


1. **B-040 — wrapper `.cmd` của npm phá dấu nháy.** `npm\copilot.cmd` chuyển tiếp tham số qua **cmd.exe**, mà cmd.exe phá dấu nháy kép trong prompt JSON ⇒ prompt `{"action":"VETO"}` thành **lệnh shell** ⇒ `rc=255: 'VETO' is not recognized as an internal or external command` (đo 06/11, chỉ 0,2s). Mọi lượt gọi Copilot đều lỗi ⇒ 5 lỗi liên tiếp ⇒ cầu dao **tự TẮT provider `copilot`** ⇒ hội đồng mất 1 giọng (và người vận hành tưởng "hết quota"). Vá: `agents._npm_loader_cmd()` đổi `.cmd` → `[node, node_modules/@github/copilot/npm-loader.js]` (argv **nguyên vẹn**), áp cho cả `CopilotCliProvider` và `QwenCliProvider`. **Đo lại sau vá: `{"action":"ALLOW","confidence":0.5}` trong 15,6s** (có `COPILOT_GITHUB_TOKEN` trong `.env`).
2. **B-041 — không ai được báo khi agent bị tắt/hết quota.** 05–14/10 Copilot hết quota tháng (**365** dòng `You have exceeded your monthly quota`) ⇒ cầu dao tắt provider suốt **9 ngày** mà **không có cảnh báo nào**: `watch_regress` chỉ kiểm nhịp tim/tiến trình/vị thế. Vá: `watch_regress.scan_instance()` đọc `logs/agent_state.json` (`disabled`, `disabled_by`) + đếm dòng quota trong 24h ⇒ `health()` báo **VẤN ĐỀ** kèm lệnh gỡ tay `python agents.py --reset-budget`.



**B-043 — "CHỈ TREO 1 LỆNH" (06/11, người vận hành báo).** Hiện tượng: bot giữ 1 vị thế và **không vào cặp khác**, chỉ chờ cặp đó chạm TP/SL. Có **2 nguyên nhân cộng dồn**:
1. **LỖI CODE**: `PortfolioManager.can_open()` có luật cứng *"single best setup"* — `if self.positions and not allow_hedge_opposite: return False` ⇒ đã có 1 vị thế thì **chặn MỌI cặp khác, dù `MAX_POSITIONS=4`**. Tăng `MAX_POSITIONS` một mình **không sửa được** (phát hiện bằng đọc code, không phải đoán). Vá: "single best setup" **chỉ còn đúng khi `max_positions <= 1`**; nhiều slot ⇒ cho phép nhiều cặp khác symbol, trần tổng risk vẫn do `can_add_risk(MAX_TOTAL_RISK_PCT)` giữ.
2. **CẤU HÌNH**: `MAX_POSITIONS=1` + `RISK_PER_TRADE_PCT=1.2` trong khi `MAX_TOTAL_RISK_PCT=1.6` ⇒ 1 lệnh đã ăn **1.42%**, lệnh thứ 2 vượt trần ⇒ `SKIP_RISK` **x1669+** (TESTNET) và `SKIP_MAX_POS` **x2777** (LIVE).

**Đã áp (chia nhỏ risk, KHÔNG tăng tổng risk):** TESTNET `MAX_POSITIONS=4` + `RISK_PER_TRADE_PCT=0.4` (**4×0.4 = 1.6%** = trần cũ). LIVE `MAX_POSITIONS=2` + `RISK_PER_TRADE_PCT=0.6` + `MAX_TOTAL_RISK_PCT=**2.0**` — **bài học ngay trong lần sửa này:** đặt 3.0% thì `live_guard` chặn cứng (`MAX_TOTAL_RISK_PCT=3 > 2`) ⇒ bot **THOÁT sau 5 giây**, supervisor restart mỗi 300s = **vòng lặp crash**, không vào được lệnh nào (phát hiện lúc 00:07). Ngưỡng ≤2% là **hằng số interlock**, không phải tham số nới được. Backup `.env.bak-b043`, `.env.bak-b043b`.

**Sửa thêm trong cùng lần:** (a) **LIVE kill-switch đang NGƯNG** từ 21:34 (daily loss 9.24% + 5 lỗi API) mà `KILL_AUTO_RESET_HOURS=0` ⇒ treo vĩnh viễn → đã `risk.py --reset`, đưa `errors/consec_losses` về 0, và đặt `KILL_AUTO_RESET_HOURS=24` (trip do lỗi API không treo cả ngày); (b) **TESTNET learner chặn** setup (`edge -0.48…-0.57`, ngưỡng `-0.30`, 15 lần/giờ) → `tools/learner_refit.py --target testnet --write` (holdout 187 lệnh: logloss **0.717 vs base 0.718**, `blocked_pct_test=0.0` ⇒ không chặn oan; backup `.bak-refit`).

**B-044 — SÀN CHẶN IP mà bot vẫn quét ⇒ tự làm bịn dài thêm (06/11).** LIVE có **367** dòng `418 I'm a teapot` từ **16:33 → 23:20**; thông báo thật: `{"code":-1003,"msg":"Way too many requests; IP(222.253.53.82) banned until 1793987694544"}` (chặn tới ~00:55). Bot vẫn gửi hàng trăm request mỗi vòng (40 cặp × nhiều endpoint) ⇒ Binance tăng thời gian ban (2 phút → 3 ngày); cộng dồn lỗi ⇒ `errors` chạm trần 5 ⇒ **kill-switch TRIP** ⇒ LIVE ngừng trade. Vá: `turbo_demo.parse_ban_until()` + `logs/api_ban.json` (chỉ tăng, atomic) ⇒ vòng lặp **bỏ qua vòng quét** (`phase=api_ban`) tới mốc, báo Telegram 1 lần; file hỏng ⇒ coi như không bị chặn (fail-open đúng chỗ).

**Kết quả kiểm chứng (07/11 00:1x):** **TESTNET**: sau restart **mở được nhiều vị thế** (12 vị thế bot đang quản lý; round 1 mở 1000BONK SHORT, không còn `single-best-setup` — 0 lần trong log). **LIVE**: multi-position **đã hoạt động** (round 1 mở **2 lệnh cùng lúc**: `1000000MOG` SHORT + `1000CAT` SHORT — trước đây lệnh thứ 2 bị chặn), nhưng ngay sau đó **kill-switch TRIP** vì `daily loss 28.31%` (equity thật 38.44 → **27.56** USDT; 0 vị thế lúc boot nên khoản lỗ phát sinh từ hoạt động TRƯỚC/ngoài bot — cần đối chiếu lịch sử sàn) ⇒ LIVE **đang dừng** (đúng luật bảo vệ), không tự ý chạy lại; `1000BONK` còn bị `-4164` (notional sau khi nâng lên min 5 USDT vẫn < 5 do qty step). **Sàn vẫn chặn IP từng lúc** (`-1003`, ban ngắn 5 phút) ⇒ guard B-044 đã bật. Bug catalog **43 lớp / 119 test chốt**; suite **1417 test OK** cả 2 instance.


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

Kiểm tra sức khoẻ vòng quét 458 cặp: đọc đuôi `logs/turbo_err.log` (mỗi instance) — không được có `FETCH_TIMEOUT`/`Connection pool is full`; `logs/heartbeat.json` phải tăng `round` mỗi ~300s.

---

## 1. Dự án là gì (1 đoạn)

Bot giao dịch **USDT-M Futures (Binance)** tự động trên Windows: vòng lặp `turbo_demo.py` quét 7 cặp → tính điểm tín hiệu (kỹ thuật + phái sinh + tin tức + learner) → đi qua các cổng an toàn **tất định** (risk, strategy block, learner score, urgent) → mở lệnh kèm SL/TP → `bot._monitor()` bảo vệ mỗi vòng. Ngoài ra có **hội đồng AI (LLM)** để *cố vấn* (chưa có quyền chặn lệnh) và **learner** học online trọng số từ kết quả thật.

## 2. Trạng thái hiện tại (12/10/2026 ~11:15 — số tự động xem `STATE.md`)

| Hạng mục | Giá trị | Ghi chú |
|---|---|---|
| Chế độ | **2 instance song song**: repo chính `BINANCE_TESTNET=true` (demo), `../atb-live` `BINANCE_TESTNET=false` (tiền thật ~19.7 USDT) | mốc tách `atb-live/logs/.split_ts`; code sync bằng robocopy |
| Cặp quét | **458 cặp**/instance (nạp 522 → lọc sàn → ban BTC vĩnh viễn) | `tools/apply_symbols.py --target both`; tôn trọng `logs/banned_pairs.json` |
| Vòng quét | `POLL_INTERVAL_SEC=300` (5 phút), `ROUND_TIMEOUT_SEC=280`, `SCAN_WORKERS=8` | 2 instance khởi động lệch ~90s để không chồng vòng 1 |
| Fetch | **cache OHLCV tăng dần** trong `exchange.py` (vòng đầu full; vòng sau chỉ ghep 8 nến; TF 1h+ TTL 900s; lỗi cooldown 120s) | hết `Connection pool is full`/`FETCH_TIMEOUT` nhờ cache + pool HTTP 32 |
| Kill-switch | LIVE: reset 12/10 ~10:50, baseline equity mới 19.70; TESTNET: reset ~11:05 (8 lệnh thua liên tiếp sáng 12/10 là thật, demo) | `risk.py --reset` chỉ có hiệu lực khi bot ĐÃ DỪNG (§6) |
| Vị thế LIVE | 0 vị thế mở trên sàn (12/10 ~11:00, `positions.py`) | các dòng OPEN cũ trong journal là lịch sử, không phải vị thế thật |
| `-4045` | **ĐÃ TÌM RA GỐC 12/10**: lệnh điều kiện ở **Algo Order API**, `fetch_open_orders` không thấy ⇒ re-arm mỗi 60s ⇒ **100 lệnh (TESTNET) / 200 (LIVE)** trùng lặp ⇒ chạm trần ⇒ `-4045` | đã vá `exchange.py` (`algo_orders`, `cancel_symbol_orders`, `fetch_protection`) + gom còn 1 SL/TP mỗi vị thế; xem `README §18.1`, `tools/orders_audit.py` |
| **Vị thế "bụi" mồ côi (LIVE, 13/10)** | Sau partial, phần còn lại nhỏ hơn minNotional ⇒ HEDGE mode không dùng được `reduceOnly` ⇒ sàn trả `-4164` ⇒ bot xoá khỏi sổ nhưng **vị thế VẪN nằm trên sàn, không SL/TP** (đo được: 1000PEPE/HYPE/ONDO trần) | đã vá: **bỏ qua partial nếu phần còn lại < minNotional** (`trade_mgmt.dust_notional`) + `_dust_close` **đọc lại vị thế thật**, nếu sàn vẫn giữ thì **giữ trong sổ + arm lại bảo vệ** (không bỏ rơi) |
| IP | `222.253.53.82` / `171.244.236.148` (dual-WAN) — đã whitelist đủ | không còn `-2015` |
| Hội đồng AI | 15 model; veto **KHÔNG được cấp quyền — đã đo dứt điểm 13/10 bằng luật `baseline`**: SETUP n_veto=57 avgR **+0.0210** vs baseline +0.0330 (gap **+0.012** — không phân biệt được); COUNCIL n_veto=33 avgR **+0.0717** vs baseline −0.0050 (gap **−0.077** = **NGƯỢC DẤU**, veto chặn nhầm lệnh tốt) | lý do thật: hội đồng trả **878 NO_OPINION** (model treo) nhưng chỉ **1 ALLOW** ⇒ luật cũ `n_allow≥10` là chờ vô định. Có **chốt chặn cứng** trong `agent_veto`: `gap_vs_baseline ≤ 0` ⇒ không bao giờ chặn. Đo lại: `python agents.py --authority --rule baseline` |
| **Vòng học (lessons) 13/10** | **TESTNET đã TẮT 24/12/2026 (§0), LIVE còn bật.** Lúc bật 13/10: TESTNET ngưỡng `n≥20 & avgR≤−0.20`; LIVE `≤−0.15`. **Tác động đo thật** (`--impact`): TESTNET tránh **48.68 USDT** lỗ, LIVE tránh **62.46**, bỏ lỡ **0** | sinh lại: `python tools/learn_review.py --target live --impact`; đổi ngưỡng = sửa 1 dòng `.env` + restart |
| **Model local (13/10)** | **Đã chuyển sang llamafile** (không daemon): binary thin `llamafile-0.10.6-thin.exe` + `Llama-3.2-3B-Instruct-Q4_K_M.gguf` (1.9 GB), server `http://127.0.0.1:8080/v1`. Cả 2 instance: `AGENT_COUNCIL_LOCAL=llama3.2-3b-local` | bật: `python tools/llamafile_setup.py --start`; tắt: `--stop`; đổi về Ollama: `python tools/switch_local_model.py .env ollama`. Lưu ý: binary THIN phải dùng `--model` (không phải `-m`) |
| **Tên provider (13/10)** | Journal ghi `copilot_cli` nhưng `.env`/hàm chặn dùng `copilot` ⇒ việc "bỏ review khi provider bị chặn" **không có tác dụng** (đã bỏ hậu tố `_cli` khi kiểm tra) | sửa trong `_provider_blocked()` — ảnh hưởng mọi chỗ gọi |
| **CLI in phiếu bị crash (13/10)** | `agents.py --council-multi-test` ném `UnicodeEncodeError` (console Windows cp1252) khi in trả lời model có dấu/emoji ⇒ mất toàn bộ bằng chứng phiếu | `main()` gọi `reconfigure(encoding="utf-8", errors="replace")` (theo quy ước có sẵn ở `memory_agent.py`) |
| **Cổng prompt (14/10)** | Payload hội đồng có thể chứa dữ liệu **ngoài lai** (`pattern`/`regime`/lý do đóng lệnh, sau này là tiêu đề tin) mà không có cổng nào khử chỉ thị ⇒ model có thể *nghe theo dữ liệu* thay vì phân tích số liệu | `prompt_guard.sanitize_payload()` gắn tại `build_prompt()` (điểm chặn duy nhất): bỏ mẫu chỉ thị (`ignore previous`, `system:`, `<|...|>`, `bỏ qua mọi hướng dẫn`), URL, ký tự điều khiển; cắt 120 ký tự/trường; trả `findings` để ghi log (không im lặng). 10 test |
| **Phiếu hội đồng bị nuốt (14/10)** | `multi_model_council` trả `votes` dạng **dict**, nhưng `AgentLayer.log_decision()` gọi `dec.to_dict()` ⇒ `AttributeError` bị `except Exception: return {}` **nuốt im lặng** ⇒ **mọi phiếu VETO/ALLOW của hội đồng KHÔNG vào journal** (chỉ model trở ngại được ghi). Hệ quả: `--council-health` luôn báo "0 VETO/0 ALLOW" dù hội đồng có ra VETO thật, và bằng chứng cấp quyền veto **không bao giờ tăng** | `log_decision()` nhận cả `Decision` lẫn `dict`; `turbo_demo` đọc `cache_hit` theo cả 2 dạng; nhãn provider theo đúng tiền tố (`_provider_label`) |
| **Ngưỡng lessons 13/10** | Quét ngưỡng (`learn_review --sweep`): **−0.05** tiết kiệm 82.33 (TESTNET) / 62.46 (LIVE) mà **bỏ lỡ 0** ⇒ siết từ −0.20/−0.15 về **−0.05** cả 2 instance | xem lại mỗi tuần: `python tools/learn_review.py --target live --sweep` |
| **Ràng buộc JSON cho model local (15/10)** | `raw_text` của model local là **ví dụ JSON lặp lại** (nó "dạy" định dạng chứ không phân tích lệnh) ⇒ phiếu rỗng thông tin, đo được `value_r = −1.303` (VETO chặn lệnh thắng +0.246R, ALLOW cho lệnh thua −1.057R) | `OpenAICompatProvider(json_mode=True)` thử **giảm dần độ chặt** `json_schema → json_object → off` (tự hạ cấp khi 400/404/422, lỗi khác ném ngay; ghi `json_mode_used`). Đã kiểm chứng: llamafile **nhận `json_schema`** và trả JSON sạch. Chẩn đoán: `python tools/probe_local_json.py` |
| **Đọc journal tăng dần (15/10)** | `learn_review` đọc lại **toàn bộ** journal mỗi lần (2.27 MB và lớn dần) — chi phí tăng tuyến tính theo lịch sử | `lessons.update_state()`/`build_from_state()` + cache `logs/lessons_cache.json` (offset + `resets`, xoay file an toàn); `--full` khi cần đọc toàn bộ. Đo trên journal thật: 0.11s → **0.00s**, 34 tổ hợp/834 lệnh/91 loại bỏ **khớp tuyệt đối** |
| **`restart_when_flat` nhắm SAI instance (15/10)** | `ROOT = Path(__file__).parent` **cố định** ⇒ chạy `restart_when_flat.py` từ `atb-live` vẫn đọc `.env` và kill supervisor của **TESTNET**: LIVE không bao giờ được áp cấu hình mới, và nguy hơn là kill nhầm instance đang có vị thế mở | thêm `--target {testnet,live}` + `chdir` vào instance **trước** khi đọc `Settings()`; truyền `root` xuống `restart_bot()`/`env_symbols()`/`open_positions()` (log ghi theo instance) |
| **Phiếu hậu kiểm làm nhiễu bảng điểm model (15/10)** | `council_eval` tính **cả phiếu của agent review** — phiếu này bỏ **sau khi lệnh đã đóng** nên đã biết kết quả ⇒ thiên lệch nhìn trước (đo được: dòng `claude-sonnet-5.5` +0.044 chính là model review, không phải phiếu hội đồng) | `council_evals.is_pre_trade()` loại `status=CLOSED/REVIEW` và vai `review/review_agent` khỏi `pair_cases()`; test chốt trong `tests/test_council_evals.py` |
| **Công cụ chạy "cho instance khác" đọc sai `.env` (15/10)** | `load_dotenv()` tìm `.env` theo **thư mục của `config.py`** (không theo cwd) ⇒ tool chạy từ repo chính nhưng nhắm `../atb-live` vẫn dùng `BINANCE_TESTNET=true` + key demo ⇒ `-2015 Invalid API-key`, và snapshot LIVE ghi `testnet=true` khiến `live_guard` **bỏ qua mọi chốt chặn** (nó tưởng đang ở testnet) | `config.py` nhận `ATB_ENV_FILE` (đặt **trước** khi import ⇒ đọc `.env` của instance đích, `override=True`); chẩn đoán: `python tools/instance_env.py` (đối chiếu `.env` file ↔ OS env ↔ `Settings()`, cảnh báo biến bị OS ghi đè) |
| **Quyết định vận hành có bằng chứng (15/10)** | Kill-switch TESTNET trip (6 lệnh thua liên tiếp) — trước đây chỉ 1 người quyết và không lưu vết | `tools/council_vote.py` triệu tập hội đồng và ghi phiếu vào journal (`status=COUNCIL`). Lần 1 (chưa nêu bằng chứng lessons): **2 ALLOW/3 VETO → VETO**. Sau khi bổ sung "4 tổ hợp lỗ đã bị `lessons.py` chặn": **3 ALLOW/1 VETO → ALLOW** ⇒ reset kill-switch + restart TESTNET (cùng lúc nạp `.env` mới) |
| **`state_sync` cho instance khác (15/10)** | Chạy từ repo chính mà nhắm LIVE ⇒ `Settings()` vẫn dùng `.env` testnet ⇒ snapshot/STATE.md của LIVE ghi `testnet=true`, `risk_pct=1.0`, `max_positions=4` (số của TESTNET) và `live_guard` **bỏ qua mọi chốt chặn** | `state_sync.py --target {testnet,live}`: nạp `.env` của instance đích bằng `config.load_instance_env()` + ghi vào `STATE.md`/`logs/state_snapshot.json` của instance đó. Đã kiểm chứng: snapshot LIVE = `testnet=false, live_confirm=true, risk_pct=0.5, max_positions=2`; STATE.md = "**LIVE (TIỀN THẬT)**" |
| **Vị thế do người/bot khác mở trên LIVE (15/10)** | Người vận hành yêu cầu "tạm bỏ qua lệnh có sẵn trên LIVE". Đo thực tế (`tools/orders_audit.py --target live`): 1 vị thế `BTW/USDT:USDT` + 1 `STOP_MARKET` bảo vệ, `managed_state.trades={}` ⇒ bot không quản lý. **Rủi ro tiềm ẩn:** nếu cặp đó **nằm trong danh sách cặp của bot** thì `ADOPT_POSITIONS=true` sẽ **nhận nuôi** và bot tự đặt SL/TP · chốt lời · đóng — trái ý người vận hành | thêm `ADOPT_SKIP_SYMBOLS` (nhận cả `BTW` lẫn `BTW/USDT:USDT`): vị thế bị **bỏ qua hoàn toàn** (không vào `portfolio`/`managed`, không đặt lệnh nào, không tính vào slot), log `ADOPT: BO QUA n vị thế theo ADOPT_SKIP_SYMBOLS`. `.env` LIVE: `ADOPT_SKIP_SYMBOLS=BTW` (tạm thời, bỏ khi hết vị thế); TESTNET: rỗng |
| **Margin CROSS lẫn giữa vị thế người dùng và bot (16/10)** | Phiếu VETO của `qwen3.7-plus` (hội đồng LIVE): tài khoản chỉ ~41 USDT mà có vị thế **CROSS** do người dùng mở (`BTW`) ⇒ **chiều margin chung** với 4 vị thế của bot, phép tính rủi ro của bot không biết nó tồn tại. Đo thật (`tools/margin_audit.py --target live`): **5/5 vị thế CROSS**, ví 41.66 · dùng 5.45 · còn 36.19 | Người vận hành chọn (a): `MARGIN_TYPE=ISOLATED` — bot đặt margin type cho cặp **ngay trước khi vào lệnh** (`exchange.set_margin_mode`, fail-open, `-4046` = đã đúng). **Binance KHÔNG cho đổi margin type khi cặp còn vị thế/lệnh chờ** ⇒ 5 vị thế đang mở vẫn CROSS tới khi đóng; mọi lệnh MỚI vào ISOLATED |
| **Adopt định kỳ 13/10** | `ADOPT_EVERY_ROUNDS=10`: cứ 10 vòng đọc lại vị thế thật, dọn entry "ma" + huỷ lệnh mồ côi | trước đây chỉ adopt lúc khởi động ⇒ LIVE giữ `BNB` trong `managed` khi sàn đã đóng |
| Kill-switch trip là THẬT | 08 lệnh thua liên tiếp 12/10 (AAVE r=-1.15, FLOKI -1.35, MOG -1.42, PEPE -1.37…) đúng thiết kế | sau reset, nếu thị trường tiếp tục xấu sẽ trip lại — đó là đúng ý |
| **Probe "OK" ≠ bỏ được phiếu (18/10)** | `muse-spark-1.3-contributor` probe trả JSON hợp lệ nhưng **3/3 lần đều vào `abstained`** (2 lượt bỏ phiếu vận hành + 1 lượt chẩn đoán riêng `--json --raw`): `votes={}, abstained=["muse-spark…"]` ⇒ hội đồng "6 model" thực chất 5. Nhãn `[ngan sach]` trong `why` **không phải hết tiền** mà là `escalated` (nâng bậc vì thiếu phiếu) — nhãn dễ gây hiểu sai | Gỡ khỏi danh sách hội đồng (giữ `minimax-m3` — model này bỏ phiếu được khi hỏi riêng, 26s). Nguyên tắc: **danh sách liệt kê = số model thật sự bỏ phiếu**; `council_vote` đã in `KHONG TRA VE PHIEU` để không mất dấu |
| **Đổi `.env` KHÔNG tự có hiệu lực (18/10)** | `.env` chỉ đọc **lúc import** ⇒ bot đang chạy vẫn dùng cấu hình cũ (log còn `> 2.00% (MAX_TOTAL_RISK_PCT)` trong khi `.env` đã ghi 1.0%) — lớp lỗi "chạy config cũ" quay lại | Người vận hành chốt: siết `MAX_TOTAL_RISK_PCT` 2.0 → **1.0** (LIVE) để daily-loss 2%/ngày không bị chạm chỉ sau 2–3 lệnh thua. Áp bằng **watcher nền** `pythonw restart_when_flat.py --target live --max-hours 48` (chờ hết 8 vị thế rồi restart, KHÔNG cắt ngang lệnh đang mở; log `atb-live/logs/restart_when_flat.log`) |
| **Hội đồng VETO 5–0 việc gỡ kill-switch LIVE (18/10)** | Triệu tập hội đồng đúng quy trình ("quyết định có bằng chứng"): `0 ALLOW / 5 VETO` — lý do: daily loss 2.38% vừa trip, 6/7 lệnh lỗ, chưa qua 24h nguội, chế độ thị trường khớp kém. Thực tế LIVE **đã được gỡ khoá trước đó** (đang giữ 8 vị thế SHORT, tổng risk 1.96%, `orders_audit`: 16/16 lệnh bảo vệ, gọn) | Giữ nguyên phán quyết làm chuẩn phòng ngừa: **phản hồi bằng siết tham số** (`RISK_PER_TRADE_PCT=0.25`, `MAX_POSITIONS=1`, `MAX_TOTAL_RISK_PCT=1.0`) thay vì gỡ khoá thêm lần nữa. Muốn gỡ mạnh hơn ⇒ cần phiếu hội đồng mới có bằng chứng mới |
| **Kill-switch không tự xoá ⇒ instance kẹt pause (18/10)** | TESTNET trip "daily loss 2.03%" **15/10** rồi **kẹt 3.6 ngày** (round 1690 `monitor_only_end`, lượt gọi LLM cuối cùng `15/10`) — vì `risk.note_equity()` cố ý **không bao giờ tự xoá `tripped`** (chống restart làm mất kill-switch). Không ai báo ⇒ demo "sống" nhưng **không học được gì** | Phát hiện bằng đối chiếu `logs/risk_state.json` (`day` cũ + `tripped:true`) ↔ `logs/agent_state.json` (`last_ts`) ↔ heartbeat. Quy trình đúng: **triệu tập hội đồng** (`tools/council_vote.py`) rồi `python risk.py --reset` + restart |
| **TRUY VẾT 1 lệnh — mắt xích thiếu lớn nhất (19/10)** | Không có chỗ nào trả lời "**vì sao bot mở lệnh này**": journal có, bảng điểm model có, lessons có, nhưng rời rạc. Đo thật: lệnh `SOL` 11/10 05:43 thuộc tổ hợp `B_BREAKOUT_RETEST \| BOS_UP \| COMPRESSION \| LONG` **đang bị chặn** (n=23, avgR=-0.083) mà không ai thấy | `tools/trace_trade.py --pair SOL` → chuỗi 1) vào lệnh (feature + size/risk) 2) phiếu hội đồng quanh lúc vào 3) tầng SETUP/review 4) đóng lệnh (r/pnl/MFE/thời gian) 5) **tổ hợp + mã bằng chứng `EV-xxxxxx` + đang bị chặn?**. `--key "<tổ hợp>"` in bằng chứng (n/avgR/mốc thời gian + lệnh tệ nhất & tốt nhất) — **truy nguoc từ journal, không tin file tổng hợp** |
| **Kho tri thức phải có MÃ BẰNG CHỨNG (19/10)** | `LESSONS.md` chặn lệnh thật nhưng không ai kiểm chứng được kết luận (và tổ hợp GIẢ `? \| ? \| ? \| ?` từng lọt vào "NÊN ƯU TIÊN") | `lessons.evidence_code(key)` → mã **ổn định** `EV-xxxxxx`; `lessons.evidence(journal, key)` đọc lại **journal** để đếm n/avgR/PnL + mốc thời gian + mẫu lệnh tệ nhất/tốt nhất; `LESSONS.md` thêm **cột Mã** + dòng hướng dẫn truy ngược |
| **"Đang chờ người vận hành cái gì?" không được ghi ở đâu (19/10)** | TESTNET kẹt 3.6 ngày; cổng pause BTW phải viết watcher riêng — vì không có chỗ ghi *"đang chờ trả lời gì, chờ bao lâu"* | `tools/ops_queue.py` (2 file/instance: `logs/ops_questions.json` đang chờ, `logs/ops_queue.json` lịch sử đã trả lời): `add/list/answer/resume`; `--check` exit 1 khi có câu hỏi quá 24h. **Đã ghi 2 câu LIVE + 1 TESTNET**; thêm vào nghi thức đầu phiên ở §0 |
| **"Lớp lỗi cũ còn chốt chặn không?" (19/10)** | Repo ~980 test nhưng **không có bản đồ lớp lỗi ↔ test** ⇒ sửa rồi xoá/đổi tên test = mất chốt chặn mà không ai biết | `tools/bug_catalog.py`: **21 lớp lỗi** (B-001…B-021) kèm triệu chứng/cách chặn/file; `--check` đọc `tests/` và **báo test bị thiếu** (36 test chốt). Luật "mỗi lớp lỗi phải có test" nay **kiểm tra được bằng máy** |
| **TEST ghi đè STATE của instance THẬT (19/10)** | Chạy suite xong, `logs/heartbeat.json` của TESTNET thành `{"pid": 28000, "round": 2, "phase": "monitor_only"}` — **pid 28000 không tồn tại**. Nguyên nhân: `turbo_demo.heartbeat()` luôn ghi vào hằng số `_HEARTBEAT` (state thật) nên `tests/test_p0_safety.py::TestMonitorOnly` (chạy nhánh monitor-only) ghi đè nhịp tim thật bằng pid của tiến trình test | Hệ quả nếu bỏ qua: `ops.py`/`deadman`/`harness_audit`/`STATE.md` đọc số liệu MA, watchdog có thể tưởng bot còn sống (hoặc ngược lại). Sửa 3 lớp: `heartbeat(path=…)` · `ATB_HEARTBEAT_PATH` · **chạy dưới test runner ⇒ tự động ghi file tạm**; test chốt: `TestHeartbeatKhongGhiStateThat` + `TestMonitorOnly` set env trong `setUp` |

Lệnh kiểm tra nhanh: `python _chk.py` → `logs/chk_out.txt` (script tạm, xoá sau khi ổn định); chính thức dùng `python status.py` + `python positions.py` (mỗi instance).

## 3. Hiệu suất hiện tại (đọc từ `logs/journal.jsonl`, ngày 09/10 ~00:10)

```
CONG HOAN THANH TESTNET -> LIVE | n_toan_bo=301/300 | PF(R)=1.616 | PF($)=1.492
  7 ngay    223  67.7%  PF(R)=1.935  PF($)=1.834  E(R)=+0.1471  PnL=+273.21$
  14 ngay   278  66.6%  PF(R)=1.573  PF($)=1.434  E(R)=+0.1076  PnL=+217.67$
  30 ngay   301  67.1%  PF(R)=1.616  PF($)=1.492  E(R)=+0.1178  PnL=+272.77$
VERDICT: HOAN THANH  (khong con cong nao bi chan)
```

⚠️ **Đây là số của tài khoản DEMO** — đừng kết luận "có lãi thật" từ bảng này (xem §5).

Làm mới: `python live_ready.py` · `python monitor_report.py --days 7` · `python monitor_report.py --days 14`.

---

## 4. Cổng LIVE và quy trình sang tiền thật

**Cổng 1 — `live_guard.py`** (tự chạy trong bot, chặn cứng): n≥50 · PF≥1.2 · `MAX_TOTAL_RISK_PCT`≤2% · `LEVERAGE`≤10 · kill-switch sạch · **`LIVE_CONFIRM=true`**.

**Cổng 2 — `live_ready.py`** (chặt hơn, chạy tay mỗi ngày): PF(R)≥1.2 **và** PF($)≥1.1 ở **mỗi** cửa sổ 7/14/30 ngày · n≥300 · risk/lev như trên · chiến lược có n≥10 & avgR≤−0.10 phải nằm trong `STRATEGY_BLOCK` · mỗi hướng LONG/SHORT ≥5 lệnh.

**Quy trình khi đạt**: sửa `.env` → `BINANCE_TESTNET=false` + `LIVE_CONFIRM=true` → restart bot. 20–30 lệnh LIVE đầu nên hạ `RISK_PER_TRADE_PCT=0.25–0.5` và `MAX_POSITIONS=3` để tự đo edge bằng tiền thật với rủi ro nhỏ.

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

| Việc | Lệnh |
|---|---|
| Sức khoẻ 2 instance (1 lệnh) | `python tools/ops.py` |
| Restart an toàn (dừng→reset→chạy) | `python tools/restart_bot.py --target both --reset --wait-flat` |
| Chọn/nạp danh sách cặp | `python tools/pick_symbols.py --target live --top 40` → `python tools/apply_symbols.py --target live` |
| Bot có sống? | `python status.py` (xem `supervisor lock pid=…`) |
| Xem vị thế thật trên sàn | `python positions.py` |
| Đối soát journal ↔ sàn | `python reconcile.py` |
| SL/TP có trên sàn chưa | `python arm_protection.py` (`--arm` để thử đặt lại) |
| **Trần lỗ NGÀY (22/10)** | **6.0%** (hội đồng 2 ALLOW / 1 VETO): 11/15 ngày lỗ >2%, 9/15 >3.6% ⇒ trần 2% bị chạm gần như mỗi ngày ⇒ trip + reset tay liên tục. Phanh chính nay là `MAX_CONSECUTIVE_LOSSES=5` + `MAX_TOTAL_RISK_PCT=1.6` + cổng tạm dừng có hạn |
| **Tự gỡ kill-switch** | Cơ chế `KILL_AUTO_RESET_HOURS` đã có (7 test) nhưng **hội đồng 0–2 VETO** ⇒ để **TẮT (0)**, vẫn reset tay. Từ 28/12 TESTNET tự gỡ sau 1 giờ theo yêu cầu người vận hành (`B-115`), LIVE vẫn reset tay; chống trì trệ bằng cảnh báo tự động khi trip (`watch_regress` → `ops_queue`) |
| **ĐÃ ĐỔI hình học SL/TP: 14/69 → 6/12 (26/10 13:50)** | Hội đồng **đổi quyết định khi có bằng chứng mạnh hơn**: 10:14 = **4 VETO** (n=31) → 13:45 = **4 ALLOW chọn B** (backtest rộng 10 cặp × 60 ngày, có slippage: 14/69 PF **0.57** n=162 · 6/12 PF **0.81** n=305 · 4/8 PF 0.963 n=558). Đã áp `.env` cả 2 instance: `SL_ATR_MULT=6`, `TP_ATR_MULT=12`, `PARTIAL_AT_R=1.0` (backup `.env.bak-hinhhoc1346`) + restart (TESTNET 35868, LIVE 115512). **Về lại:** `SL_ATR_MULT=14`, `TP_ATR_MULT=69`, `PARTIAL_AT_R=2.86` + restart. Sổ: `H-20261026-007` (adopted). **Người vận hành chốt giữ 6/12 ngày 24/12/2026**: n=314 avgR +0,085 so với nền n=540 +0,045, trong ngưỡng nhiễu; mục này thôi hỏi lại |
| **DỰNG LẠI LEARNER bằng fit offline + kiểm định holdout (28/10, hội đồng 4 ALLOW/0 VETO)** | Phát hiện **B-033**: learner online (SGD) lệch calibration — TESTNET **WIN thực tế 58% nhưng dự đoán p=23%** ⇒ chặn 64% setup. Nay `tools/learner_refit.py`: fit logistic (L2) trên train 80% + **kiểm định holdout 20%** (log-loss vs base-rate) + **LƯỚI AN TOÀN: không thắng base-rate ⇒ learner TRUNG TÍNH (w=0, b=logit(base_rate)) — không bao giờ chặn**. Kết quả: TESTNET model THẮNG (0.6885 < 0.6940) ⇒ **0% setup bị chặn**; LIVE KHÔNG thắng ⇒ TRUNG TÍNH ⇒ **0% chặn** (backup `.bak-refit`). Sau restart: **`BLOCKED_LEARN` = 0** ở cả 2; chỉ còn chặn bởi giới hạn hợp lệ (`SKIP_RISK` trần risk danh mục ở TESTNET, `SKIP_MAX_POS` ở LIVE) |
| **THI HÀNH 5 QUYẾT ĐỊNH NGƯỜI VẬN HÀNH (01/11)** | (1) lệnh trùng ⇒ **tự gom** (`watch_regress.auto_dedupe`, mặc định BẬT; LIVE kiểm tra: giữ 2 huỷ 0); (2) **đổi provider**: bỏ `minimax-m3` (treo 4/4) + `AGENT_COUNCIL_COPILOT_UNTIL` rỗng (Copilot quay lại hội đồng) — backup `.env.bak-provider`; (3) **bỏ model local khỏi hội đồng** `LOCAL_SKIP_MODELS=local/llama3.2-3b-local` (value_r −1.303 n=36, veto_precision 0.343 — nó *đảo dấu* chất lượng; ở SHADOW nên chưa đổi giao dịch, lợi ích đến khi nâng veto); (4) **cổng nâng hội đồng** `council_eval --ready` (≥30 phiếu · value_r>0 · brier≤0.25) → **CHƯA ĐỦ** (brier 0.314) ⇒ giữ SHADOW; (5) **B-034 vá** (`learner.save()` giữ khoá lạ = khối `refit`) + **B-039** tự gom lệnh trùng. Popup VS Code: **không có setting tắt** (issue #205429 closed) ⇒ diệt nguyên nhân: task **`ATB-TerminalHygiene` mỗi 5 phút** + `gpuAcceleration=off` + scrollback nhỏ. Còn lại: **B-035** (tên model chia đôi mẫu eval) |
| **VÁ 2 LỖI "AGENT LÀM NHIỄU" phát hiện khi điểm danh (01/11)** | **B-036** hàng đợi bị spam: LIVE có **90 câu OPEN / 88 dòng Y NGUYÊN** (1 câu/giờ trong 4,5 ngày) vì `ops_queue.add()` **không chống trùng** ⇒ nay câu y nguyên đang OPEN chỉ tăng `n_repeat` + `last_ts` (giữ `ts` gốc), đã trả lời thì hỏi lại được, CLI hiện `(lặp xN)`. **B-037** báo động SAI: `list_pids()` lỗi trả `set()` rỗng ⇒ báo "pid KHÔNG chạy" cho **cả supervisor lẫn con** dù `Get-CimInstance` xác nhận cả 2 VẪN SỐNG ⇒ nay lỗi trả `None` = KHÔNG BIẾT và `health(pids=None)` bỏ qua phần kiểm pid (`build_report` thêm `pids_known`, không còn `len(None)`). **Dọn hậu quả: cả 2 hàng đợi về RỖNG** (93 câu cũ → lịch sử kèm lý do). Bug catalog **35 lớp lỗi / 86 test chốt**, 5 test mới |
| **ĐIỂM DANH AGENT AI THÁNG 10 (01/11) — hội đồng chết vì HẾT QUOTA, không vì code** | Chạy bộ công cụ có sẵn (`council_eval`, `agents --council-health/--stats`, `model_audit`, `harness_audit --both`) + phân tích 45 ngày journal (TESTNET 2416 / LIVE 1536 sự kiện). **Nguyên nhân gốc 3 tầng**: (1) **hết quota THÁNG Copilot CLI** — 365 lần `rc=1: You have exceeded your monthly quota` (05→14/10) ⇒ hội đồng im lặng 10 ngày; (2) **circuit breaker tự TẮT agent sau 5 lỗi liên tiếp** (286+178 lần) và không tự bật lại; (3) **trần cuộc gọi/ngày** 60/10 (76+62 lần). **Chi phí không phải vấn đề** (tháng 10: $0.083 / $0.056). **Chất lượng khi còn nói**: chỉ `claude-sonnet-5.5` có `value_r > 0` (+0.099); `local/llama3.2-3b-local` **value_r = −1.303 với n=36 (đủ mẫu)**; `critic` = **máy VETO** (423 VETO / 9 ALLOW / 1101 NO_OPINION); brier TESTNET **0.302** (khai 83% nhưng thật 57%) ⇒ **không dùng `confidence` để quyết tiền**. LIVE im lặng từ 22/10 (`harness_audit` 96/100 WARN). **Hội đồng bỏ phiếu 01/11: 5 ALLOW / 6 VETO → BỎ model local** (chưa áp dụng — chờ người vận hành). Quota **đã reset 01/11** (13 cuộc gọi, 0 lỗi). Chi tiết: `REPO_IDEAS.md` §24; 2 lỗi mới đề xuất **B-034** (learner mất dấu vết refit) + **B-035** (tên model chia đôi mẫu eval) |
| **ĐÃ THI HÀNH 3 quyết định của người vận hành (28/10)** | (1) **Sửa gốc `r`**: `trade_mgmt.risk_distance_ok/r_multiple/trade_result` trả R=0 + `r_valid=False` khi khoảng cách 1R không hợp lệ (trước: `or 1e-12` ⇒ R tới **793R** và kích hoạt chốt-một-phần OAN); `bot.py` ghi `r_valid`; **loại R rác** ở `monitor_report._r_ok` / `lessons.R_BAND` / `strategy.R_BAND`; **dựng lại `logs/strategy_stats.json`** (trước: `NONE sum_r=826.94`/550 lệnh = rác). (2) **Đo lại bằng R THẬT rồi gỡ `STRATEGY_BLOCK`**: `A_TREND_PULLBACK` **n=3** (không thể kết luận) ⇒ gỡ ở 2 `.env` (backup `.bak-goblock`) + restart; hội đồng **4 ALLOW / 0 VETO**. (3) **`orders_audit --target live --dedupe`**: 1 vị thế / 2 lệnh bảo vệ, **giữ 2 huỷ 0**. Kết quả: `BLOCKED_STRAT` = **0**; LIVE chuyển sang `SKIP_MAX_POS` (MUỐN vào lệnh, chỉ vướng trần 1 vị thế) |
| **B-032: nhãn `won` cho learner SAI ⇒ bot đứng yên (28/10)** | Đo thật: **220/1717 lệnh LÃI bị đánh dấu THUA (13%)** (FLATTEN=189, DUST=28, CLOSE=3), **0 chiều ngược lại** ⇒ learner (học từ `won`) lệch **một chiều về phía bi quan** ⇒ `edge` âm ⇒ `BLOCKED_LEARN` chặn gần hết setup (349 lượt/500 dòng log). Đã vá: `learner.money_label(pnl)` = **sự thật TIỀN**; **dựng lại `learner.json`** bằng replay journal theo thứ tự thời gian (backup `.bak-b032`): TESTNET 913 lần học (63% WIN theo tiền), LIVE 560 (67%) |
| **Đo lệch khai báo vs thực tế + lệch đầu vào (28/10)** | `tools/drift_probe.py` (task **`ATB-DriftProbe`** 08:30): so `.env` (ý định) với journal (**giá trị bot ĐANG CHẠY**) ⇒ bắt "sửa .env nhưng CHƯA restart"/hình học không được áp/SL không còn theo ATR; + **PSI** từng đặc trưng so nền 30 ngày (ngưỡng 0.1/0.25) ⇒ **báo vào `ops_queue`**. Kỷ luật: **`n < 10` ⇒ KHÔNG kết luận**; câu hỏi phải kèm số đo được. Hội đồng **4 ALLOW / 0 VETO** (`REPO_IDEAS` §23) |
| **B-031 → CHẶN CHIẾN LƯỢC → BOT ĐỨNG YÊN (28/10, `drift_probe` phát hiện)** | `.env` có `STRATEGY_BLOCK=A_TREND_PULLBACK` + `STRATEGY_GATE=true` (đặt theo **đề xuất của agent** dựa trên *digest từ journal*: `sum_r=-2.465`, `avg_r=-0.066` — chính là trường `r` **RÁC** của B-031) ⇒ ~6000 dòng log cuối: **18.048 `BLOCKED_STRAT`** + 19.357 `SKIP_RISK` + 22.606 `BLOCKED_LEARN` nhưng chỉ **2 `OPENED`** ⇒ **không có lệnh mới từ 26/10 21:50** ⇒ hình học 6/12 **không thể xác nhận**. Đã đẩy **câu hỏi #2 (high)**: gỡ block hay đo lại bằng R thật trước? |
| **Rà soát lại thay đổi đã áp (26/10)** | `tools/review_due.py` (task **`ATB-ReviewDue`** 09:00 mỗi ngày): hẹn ngày bằng `harness_ledger --add --review-days N` / `--schedule <ID> --days N`; tới hạn thì tự đo lại bằng journal THẬT, **`n < 30` ⇒ tự hoãn +7 ngày (không kết luận)**, đủ mẫu thì **hỏi** người vận hành (vào `ops_queue`). `harness_ledger --check` báo CAN XEM khi **quá hạn chưa xác nhận**. Chạy tay: `--force <ID>` · `--list` · `--check` |
| **B-031: `r` trong journal là RÁC (ảnh hưởng CỔNG SANG LIVE)** | Mọi thống kê đọc `r` từ journal đều vô nghĩa (đo 26/10: `r=793`, `r=+196` cho lệnh LỖ). **`STATE.md` báo PF(R)=5.345 trong khi PF(R) THẬT chỉ 1.013** (937 lệnh ghép được, R tính từ giá; avgR=+0.004, WR=53% ⇒ bot **hoà vốn**) — và `live_ready.py`/`live_guard.py` dùng chính `pf_r` này làm cổng (PF(R)≥1.2) ⇒ **cổng sang LIVE đang chấm bằng số rác**. Đã đẩy câu hỏi **#1 (high)** vào `ops_queue`. Tạm dùng `tools/review_due.pair_trades()` (R từ giá, ghép OPEN→CLOSE) cho mọi đo lường |
| **B-030: báo động giả "OPENED" (26/10)** | `ops.py` đếm `"OPENED"` (status của lệnh mở **THÀNH CÔNG**) vào "lỗi 7 phút" ⇒ báo `CAN XEM` sai mỗi lần vào lệnh ⇒ người vận hành quen báo động ⇒ **bỏ sót báo động thật**. Đã bỏ khỏi `COUNT_PATTERNS`, tách `ops.count_errors()` để test; lỗi thật (`ORDER_FAILED`/`ERROR`/`REJECTED`) vẫn đếm. Sau khi sửa: `ops.py` → **KET LUAN: OK** cả 2 instance |
| **Stress-test đường tiền — kiểm chứng trần 6% bằng số (26/10)** | `tools/stress_harness.py` (bootstrap từ phân phối R thật, 3000 đường × 200 lệnh, seed cố định). **LIVE** (n=649, E(R)=0.085): P(kết thúc âm)=13%, drawdown p90=13.7R (~16.4% equity), **P(chạm trần NGÀY)=16% với trần 2% → 0.3% với trần 6%** ⇒ quyết định nâng trần của hội đồng 22/10 **đúng và đo được**. **Sức chịu chi phí**: +0.05R/lệnh ⇒ P(âm) 13%→35%; +0.10R ⇒ **62%**; +0.20R ⇒ 93% ⇒ edge LIVE **rất mỏng**, kiểm soát chi phí là ràng buộc chính. TESTNET (n=3342): P(âm)=0%, DD p90=10.3R, trip 9.1%→1.2% |
| **Chất lượng proxy biến động (ATR) — đo thật (26/10)** | `tools/atr_quality_probe.py`: trên journal thật (TESTNET n=955, LIVE n=599) **biên độ THUẬN trung vị chỉ 0.20–0.33R** (p90 1.13–1.36R) trong khi **chi phí = 0.10–0.16R** (~40–50% biên độ thuận trung vị). Lấy ATR thật từ sàn (mẫu 30): ATR(14,15m) trung vị **0.580%** vs biên độ thuận thật **0.23%** ⇒ **mfe/ATR = 0.37**, Spearman = **0.23** (ATR phóng đại ~3× và tương quan yếu) |
| **Hình học SL/TP 14/69 — hội đồng VETO đổi (26/10)** | Đề xuất đổi sang 6×ATR/12×ATR (backtest 30 ngày 4 cặp lớn, **có slippage**: 14/69 ⇒ n=31, WR 16.1%, PF **0.20**; 6/12 ⇒ PF 0.65; 4/8 ⇒ PF 0.82). Hội đồng **0 ALLOW / 4 VETO** (n=31 quá nhỏ; mẫu 14/69 do người vận hành chọn) ⇒ **GIỮ NGUYÊN**; ghi `H-20261026-005` kèm điều kiện mở lại (≥100 lệnh/arm, nhiều symbol, hoặc người vận hành yêu cầu) |
| **Mô phỏng có SLIPPAGE (26/10)** | `trade_mgmt.SLIPPAGE_PCT` (0.02%/chiều, `SLIPPAGE_PCT` trong `.env`) + `COST_ROUNDTRIP_PCT`; `backtest.py` truyền `slippage_pct` ⇒ mọi so sánh tham số nay gồm **phí + trượt giá**. **Không đổi số thật** (mặc định 0.0 — giá khớp thật đã bao gồm trượt giá) |
| **Cầu nối Telegram 2 chiều (26/10)** | `tools/telegram_bridge.py` + task `ATB-Telegram` (1 phút/lần, `--once`): đẩy câu hỏi đang chờ ra Telegram (**nhắc lại sau 6h** nếu còn treo) và nhận lệnh `/status /health /list /ask /answer`; lệnh **GHI** (`/dedupe /reset <t> confirm /restart <t>`) nay đã **BẬT** (`TELEGRAM_ALLOW_WRITE=true`), chỉ nghe chat_id trong `.env`, argv cố định (không `shell=True`), ghi vết `logs/telegram_bridge.log` |
| **Kronos (foundation model K-line) — hội đồng VETO (26/10)** | 0 ALLOW / 4 VETO: máy Windows CPU-only đang chia tài nguyên cho llamafile, chưa có bằng chứng vượt ATR hiện tại ⇒ **không thêm torch/weight**. Ghi sổ `H-20261026-002` kèm **điều kiện mở lại**: có GPU/máy riêng, hoặc có giả thuyết đo được (biến động Kronos vs ATR(15m) ở bước đặt SL) — khi đó chỉ **probe offline**. 3 thứ lấy được ngay không cần torch: (a) đo chất lượng proxy ATR bằng MAE/MFE thật, (b) backtest phải mô phỏng phí/slippage, (c) sinh dữ liệu tổng hợp từ 3.335 lệnh để stress-test harness |
| **Hàng đợi vận hành ghi theo cwd (B-029, 26/10)** | `ops_queue` dùng đường dẫn tương đối ⇒ task Scheduler (cwd = `C:\Windows\System32`, **có** `System32\logs` nhưng **không ghi được**) làm cảnh báo mất im lặng (đo thật 24/10: log có dòng `VAN DE naked @ LIVE` nhưng hàng đợi trống). Nay nhận diện instance bằng **dấu hiệu bot** (`logs/` + `turbo_demo.py`/`config.py`), không thì dùng repo; lỗi ghi báo ra stderr + ghi vết vào `regress_watch.log`; câu hỏi của LIVE đi đúng `atb-live/logs/ops_questions.json` |
| **Vấn đề tiến trình phải vào HÀNG ĐỢI, không chỉ in ra (B-028, 22/10)** | `watch_regress.notify()` đẩy cả `problems` (kill-switch TRIPPED, supervisor/con chết, nhịp tim cũ, **vị thế TRẦN**, **cặp lệnh bảo vệ TRÙNG**) vào `ops_queue` theo **loại** vấn đề ⇒ báo lại mỗi 1h khi còn lỗi (không spam, không tắt). Task `ATB-WatchRegress` (10 phút/lần) nay chạy `--check --orders`: tự kiểm kê bảo vệ trên sàn + ghi `logs/orders_snapshot.json` cho `ops.py` đọc |
| **Bụi ≠ TRẦN** | `orders_audit.load_dust()` tách vị thế **bụi** đã ghi `dust_skip.json` (qty < minNotional ⇒ sàn không cho đặt SL/TP) khỏi vị thế **TRẦN** thật; kết luận có dòng riêng cho TRẦN (trước đây báo động giả cho bụi rồi vẫn kết luận "gọn" ⇒ che mất TRẦN) |
| **Luật phá thế hoà của hội đồng** | `council_vote.resolve_verdict`: quorum ≥2 → đa số → tổng confidence → **giữ nguyên hiện trạng**. Không bao giờ trả `NO_OPINION` cho quyết định vận hành (người vận hành yêu cầu "đừng để chia rẽ ⇒ trì trệ") |
| Reset kill-switch | `python risk.py --reset` |
| Chạy lại bot | `pythonw run_forever.py` (chạy từ thư mục project) |
| Test toàn bộ | `python -m unittest discover -s tests` (hiện **555 test OK**) |
| Đẩy code lên GitHub | `tools\git-sync.cmd "mo ta thay doi"` |

⚠️ Khi sàn đang chặn SL/TP (`-4045`): **đừng tắt bot** — tắt là mất luôn lớp monitor mềm.

⚠️ **Gotcha kill-switch (09/10)**: `python risk.py --reset` **chỉ có tác dụng khi bot đã DỪNG** — bot đang chạy sẽ **ghi lại state cũ** (tripped=true) ngay sau đó vài giây ⇒ reset trơ, bot vẫn bị chặn. Quy trình đúng:

```bash
# 1) dung bot (kill supervisor + tien trinh con)
# 2) python risk.py --reset        -> "reset: True", logs/risk_state.json bi xoa
# 3) chay lai: pythonw run_forever.py
# => start_equity moi = equity hien tai -> ngan sach lo ngay 2% duoc cap lai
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

---

## 8. Việc đang mở / tiếp theo

- [x] **Đủ n≥300** (n=301) → `live_ready.py` = `HOAN THANH` (09/10 00:07).
- [x] **Sang LIVE thực chiến (11/10)**: 2 instance song song, `../atb-live` dùng key thật (~19.7 USDT), risk 0.5%, `MAX_POSITIONS=2`.
- [x] **Mở rộng lên 458 cặp** (12/10): cache OHLCV tăng dần, pool HTTP 32, SCAN_WORKERS=8, POLL 300s, SKIP_VOL/SKIP_DATA, ATR BTC cho kill-switch toàn cục, ban BTC vĩnh viễn (`pair_audit.py`).
- [x] **Sửa hạ tầng quét nhiều cặp**: `Connection pool is full` → pool 32; `FETCH_TIMEOUT` → cache tăng dần + cooldown lỗi 120s; `atr_levels` data xấu → SKIP_DATA; watcher chỉ đếm cặp của bot.
- [ ] Theo dõi LIVE: kill-switch trip 12/10 10:45 (daily loss 2.17% — PnL realized hôm trước, không phải lệnh mới); nếu 458 cặp gây thua lỗ liên tiếp trên LIVE, cân nhắc thu hẹp danh sách LIVE.
- [ ] Theo dõi `-4045`: **12/10 đã tìm ra gốc = lệnh điều kiện trùng lặp tích tụ ở Algo Order API** (đã vá `exchange.py` + gom còn 1 SL/TP mỗi vị thế). Kiểm tra định kỳ: `python tools/orders_audit.py --target live` — kỳ vọng **= 2 × số vị thế đang mở**; nhiều hơn ⇒ `--dedupe`.
- [ ] (tuỳ chọn) Bật veto thật cho hội đồng khi có đủ bằng chứng **cả 2 nhóm** (`python agents.py --authority` phải `granted=True`), rồi `AGENT_VETO_SOURCE=COUNCIL`.
- [ ] (tuỳ chọn) Muse: nạp credit → tạo API key → `muse auth set` → điền lại `AGENT_COUNCIL_MUSE_CLI`.
- [ ] (tuỳ chọn) I/O offload: ghi journal async, Telegram ở thread riêng.
- [ ] Dọn script tạm (`_chk.py`, `_g.py`, `_run_test.py`, các log `logs/*_out*.txt`) sau khi ổn định.

---

## 9. Thay đổi gần đây (git log)

| Commit | Ngày | Nội dung |
|---|---|---|
| `ee25859` | 08/10 23:32 | Vá cấp quyền veto (đòi đủ 2 nhóm) + docstring learner + README §14 |
| `5d753a0` | 08/10 16:26 | Thêm `live_ready.py` (cổng HOÀN THÀNH TESTNET) + 13 test |
| `b5a5391` | 08/10 16:11 | Verify sandbox Windows (owner `ProgramData\muse` → Administrators) |
| `4b9babc` | 08/10 16:03 | Bỏ **hoàn toàn** Muse khỏi hội đồng → còn 15 model |
| `8795fa7` | 08/10 15:47 | Sandbox setup + quyền `ProgramData\muse` |
| `7b1b39f` | 08/10 15:27 | Nối GitHub (SSH) + 3 script trong `tools/` |

---

## 10. Giữ file này luôn đúng (quan trọng)

- **Sửa gì đáng nhớ → cập nhật CONTEXT.md trong cùng commit đó** (nhất là §2 trạng thái, §5 bài học, §8 việc mở).
- Số liệu hiệu suất: **đừng chép số mới vào đây mỗi ngày** — chỉ cần ngày + lệnh làm mới; số cũ để nguyên làm mốc lịch sử.
- Nếu thấy điều gì **trái với file này** ⇒ tin **bằng chứng chạy được**, rồi **sửa file này**.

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

---

## 12. (09/10) Bài học từ phân tích lỗ — các việc cần quyết

Chạy `python loss_report.py` (chi tiết: README §17). Kết quả trên n=360 lệnh (tổng R +23.49 · tổng R âm 78.52):

| Phát hiện | Số liệu | Trạng thái |
|---|---|---|
| **BTC** = nguồn lỗ lớn nhất | n=68 · avgR −0.064 · **28% tổng lỗ** | ⏳ **chờ bạn quyết**: bỏ khỏi `SYMBOLS` (như đã bỏ ETH 01/10) |
| **D_RANGE_REVERSAL** âm rõ | n=24 · avgR **−0.190** | ✅ runtime auto-gate đã chặn (`STRATEGY_GATE=true`) |
| **FLATTEN** (đóng vị thế cưỡng bức do lỗi API) | n=81 · **25–38% tổng lỗ** | ⏳ xem tần suất `api errors` (nguồn: sàn demo chập chờn) |
| **Giữ lệnh > 8 giờ** | n=52 · avgR −0.076 · 19% lỗ | ⏳ cân nhắc max-hold (cần thêm code) |
| **SL** chiếm 64% số lần thoát | avgR +0.022 (gồm chốt lãi sau dời SL) | ⏳ cân nhắc nới SL (ATR) |
| **B_BREAKOUT_RETEST** tốt nhất | n=85 · WR 76.5% · avgR **+0.239** | 💡 nên ưu tiên |
| **COMPRESSION** chiếm 60% số lệnh | avgR +0.016 nhưng **67.8% tổng lỗ** | ⏳ cân nhắc siết ngưỡng vào lệnh |

**Nguyên tắc**: bot **KHÔNG** tự sửa config — đề xuất chỉ để bạn quyết; mọi thay đổi đi qua `.env` + restart bot.

---

## 13. (09/10) Key LIVE đã điền — và bẫy lỗi `-2015` do IP

Trạng thái: `BINANCE_LIVE_API_KEY`/`_SECRET` **đã điền** (64 ký tự, che dạng `K3IP20…DobC`). Đọc được ví THẬT: **21.96 USDT** ⇒ mức **`balanced`** (risk 0.5% · 2 vị thế; cặp SOL/XRP + ADA/DOGE/AVAX).

Nhưng: **đọc được NGẮT QUÃNG (2/6 · 3/5 · 1/5 lần)** với `-2015 Invalid API-key, IP, or permissions`.

**Bằng chứng quyết định (cùng key, cùng lúc)**: request ra bằng IP `171.244.236.148` → **OK** (đọc 21.99 USDT); request ra bằng `222.253.53.82` → **-2015** (Binance nêu đúng IP này trong message). ⇒ **key/secret/quyền ĐÚNG**, chỉ **IP bị chặn**: whitelist của key **thiếu `222.253.53.82`**. Máy có **2 đường ra Internet** (2 WAN/cân bằng tải) nên ~50% request đi nhầm đường; ipify và Binance có thể thấy IP khác nhau cho cùng 1 thời điểm.

**Việc cần làm (Binance side)**: API Management → key → **Edit restrictions** → **TẮT** *"Restrict access to trusted IPs only"* (khuyến nghị — không có IP tĩnh thì whitelist sẽ lỗi tiếp) hoặc thêm **cả** `222.253.53.82` **và** `171.244.236.148`; tick đủ *Enable Reading* & *Enable Futures* → Lưu → đợi 1–2 phút.

**Đã cải thiện code** (để lần sau chẩn đoán trong 10 giây):
- `exchange.fetch_balance_usdt` **ghi lại mã lỗi thật** vào `last_error` (trước đây nuốt lỗi ⇒ log chỉ có "không doc duoc").
- `exchange.request_ip_from_error()` — lấy **IP mà Binance thấy** trong message `-2015`.
- `state_sync.real_equity_health(cfg, tries=5)` — đọc ví **5 lần**, trả `ok_n/tries/stable`; **chốt 4b**: `decide_go_live(..., key_stable=...)` **CHẶN sang LIVE khi key không ổn định** (≥4/5 = 80%). Đo thực tế: **1/5 ⇒ CHẶN** — nếu không có chốt này, chỉ cần 1 lần đọc được là bot đã tự sang LIVE với key lỗi ~75% (rất nguy hiểm: không đặt được SL).
- `state_sync.last_live_error()` + ghi mã lỗi vào `logs/state_sync.log`.
- `check_live_key.py`: đọc 5 lần (`x/y lần thành công`) + **bảng theo từng IP** (`ip_diag`) + **IP mà Binance TỪ CHỐI** (lấy từ message `-2015`, chính xác hơn ipify vì máy đổi đường ra giữa 2 lần gọi) + cảnh báo IP đã đổi; `--retry N`, `--json` (kèm `by_ip`/`rejected`); exit 2 nếu key không ổn định.
- README **§16.3** ghi lại toàn bộ sự cố + cách sửa. Tests: **612 OK** (thêm `tests/test_check_live_key.py` 7 test).

---

## 15. (09/10) Chế độ "theo dõi & học" — watcher + bản tin

Yêu cầu: **KHÔNG restart khi đang mở vị thế**; chỉ restart khi **hết vị thế**; trong lúc đó **theo dõi + học + cập nhật tin tức** để vào lệnh.

- **`restart_when_flat.py`** (đang chạy nền, PID trong `logs/restart_when_flat.log`): 30s/lần đọc vị thế THẬT; khi **0 vị thế** ⇒ kill supervisor + chạy lại `run_forever.py` (áp code mới). Đọc sàn lỗi ⇒ không restart (fail-safe). Xem README §19.1.
- **`market_brief.py`**: bản tin 5 phần — tin tức/sentiment (RSS, không cần key) · bối cảnh từng cặp (giá/ATR/regime/funding/OI) · vị thế & rủi ro · **vì sao chưa vào lệnh** (vòng quét cuối) · **bot học được gì** (`logs/learner.json`). Xem README §19.2.
- Trạng thái 09/10 20:45 (LIVE): equity **22.88 USDT** (từ 22.11 lúc sang LIVE), 5 vị thế (~39 USDT notional), tất cả cặp `COMPRESSION` (AVAX `BREAKDOWN`), learner n=189 (`sent +0.517`, `retest +0.421`, `htf −0.571`, `macd −0.398`).

---

## 16. (11/10) CHẠY SONG SONG TESTNET + LIVE (2 instance, hội đồng quyết định)

Yêu cầu: vừa TESTNET để học vừa LIVE để thực tế nhanh hơn; **hội đồng AI** chọn phương án phù hợp nhất.

- **2 instance, `logs/` RIÊNG** (journal/learner/risk_state/heartbeat dùng chung ⇒ ghi đè lẫn nhau, hỏng số liệu):
  - Repo chính `autonomous-trading-bot/` = **TESTNET** (demo key, 7 cặp, risk 1.0%, `MAX_POSITIONS=4`, `MIN_PF=1.2`)
  - `../atb-live/` = **LIVE** (key thật, 5 cặp, risk **0.5%**, `MAX_POSITIONS=2`, `MIN_PF=1.05`/`MIN_TRADES=30`, git local riêng — không đụng GitHub)
  - Ghi lại cấu hình: `python tools/setup_parallel_env.py`; **mốc tách** `atb-live/logs/.split_ts`
- **`compare_modes.py`**: bảng so sánh 2 chế độ (chỉ tính lệnh **sau mốc tách**) + **quy tắc tất định** + **hội đồng AI tư vấn** (5 phương án); `--apply` ghi vào `.env` LIVE trong **trần cứng** (risk 0.25–1.0%, max_positions 1–3).
- **`MIN_PF`/`MIN_TRADES` nay cấu hình được qua `.env`** (mặc định 1.2/50) ⇒ mỗi instance ngưỡng riêng.
- Trạng thái 11/10 00:50: TESTNET equity **4290** (demo) · LIVE **21.59** với 4 vị thế (ADA/DOGE/SOL của bot + `1000RATS` mở tay). 666 tests OK.

---

## 14. (09/10) ĐÃ SANG LIVE + 5 lỗi LIVE-only đã sửa (xem README §18)

**Trạng thái hiện tại**: bot chạy **LIVE** từ 16:35:47 (`.env`: `BINANCE_TESTNET=false`, key LIVE, risk 0.5% · `MAX_POSITIONS=2` · SOL/XRP+ADA/DOGE/AVAX). Sau ~3.5h: equity **22.11 → 22.6 USDT**, các lệnh đóng đều `r` dương (soft-SL chốt lãi: AVAX `r=+0.82`, SOL `r=+0.48`).

**5 lỗi LIVE-only đã sửa (đều có test)**:
1. **Con chạy config cũ**: `run_forever.child_env()` đọc lại `.env` mỗi lần spawn (trước: `Popen` kế thừa env lúc supervisor start ⇒ `.env` LIVE nhưng bot vẫn demo, heartbeat `equity=4348`).
2. **Kill-switch trip oan khi đổi chế độ**: `risk.KillSwitch.mode` — DEMO↔LIVE ⇒ mốc lại DD (`note_equity(mode=...)`); đã gặp `daily loss 99.49%` do mốc demo 4355 vs equity LIVE 22.
3. **HEDGE mode**: `exchange.hedge_mode()` tự dò; gửi `positionSide`, KHÔNG gửi `reduceOnly` (hedge trả `-1106`). Trước đó mọi lệnh `-4061`.
4. **"Vị thế ma"**: `position_sync.adopt()` dọn cả `bot.portfolio` (chỉ xoá khi sàn xác nhận `qty=0`; lỗi đọc ⇒ giữ).
5. **Test phụ thuộc `.env`**: `test_bot`, `test_live_guard` tự set config ⇒ chạy đúng ở cả demo và LIVE.

⚠️ **`-4045` — CHẨN ĐOÁN CŨ ĐÃ SAI (sửa 12/10)**: kết luận "giới hạn phía Binance, không phải lỗi bot" là **SAI**. Gốc thật: từ 2025-12-09 Binance chuyển lệnh điều kiện sang **Algo Order API** (`/fapi/v1/algoOrder`); ccxt `fetch_open_orders()` (và `cancel_all_orders`) **chỉ** thấy lệnh thường ⇒ bot tưởng vị thế chưa được bảo vệ ⇒ `_rearm_missing()` đặt lại mỗi 60s ⇒ **tích tụ 100 lệnh (TESTNET) / 200 (LIVE)** trùng lặp + lệnh mồ côi của cặp đã đóng (19 cặp TESTNET / 14 cặp LIVE) ⇒ **chạm trần stop-order của tài khoản** ⇒ mọi SL/TP mới bị `-4045`. Đã vá: `exchange.algo_orders()` (đọc algo), `fetch_protection()` (đọc cả 2 nguồn), `cancel_symbol_orders()` (huỷ cả algo), `turbo_demo.protection_drift()` (phát hiện SL/TP lệch giá) + công cụ `tools/orders_audit.py` (kiểm kê/`--dedupe`/`--cancel-orphans`). Đã gom: TESTNET 100→20, LIVE 200→4 (mỗi vị thế đúng 1 SL + 1 TP). Chi tiết: `README §18.1`.








## 15/10 — 4 viec van hanh (lam tron goi)

1. **Supervisor tu chay llamafile** (`run_forever.ensure_llamafile`, goi moi lan restart):
   do duoc hoi dong chi con `local/llama3.2-3b-local` bo phieu (10 VETO/3h) => server local
   chet = hoi dong CAM ma khong ai bao. Quyet dinh la ham THUAN TUY (`plan_autostart`),
   probe `GET /v1/models` (3s), tat bang `LLAMAFILE_AUTOSTART=false`. Dau vet:
   `logs/turbo_err.log` dong `[llamafile] <hanh dong>`.
2. **Dead-man switch** `tools/deadman.py` (+ `--install-task`, mac dinh 15 phut): doc CUNG
   nguon voi `tools/ops.py`. Coi la CHET khi: nhip tim cu / khong co supervisor /
   kill-switch dang ngung / co loi (bo qua `SKIP_DATA` vi do la hanh vi dung). Co URL
   Healthchecks thi ping `<url>` (OK) hoac `<url>/fail` (loi); khong co URL thi ghi
   `logs/deadman.json` + `logs/deadman.log`. Bao tri co chu dinh: `--mute` hoac file
   `logs/deadman_mute`. Chay that 15/10: bat ngay TESTNET kill-switch tripped.
3. **`/evolve` + `/prune` cho lessons** (`lessons.py`): `evolve()` rut **KY NANG co ten**
   (`tranh:` / `uu_tien:`, xep theo |avgR| x n) — ten lay tu KHOA to hop vi bucket chi
   chua so lieu (loi that: doc truong `strategy/...` tu bucket => luon ra `"?"`).
   `prune_stale()` truc xuat to hop khong con lenh trong N ngay (ly do luu vao
   `logs/lessons_archive.jsonl`, khong xoa). Vi `turbo_demo.lessons_gate()` tinh lai gate
   TU `buckets`, day la cach duy nhat go duoc vong chan cu. CLI:
   `python tools/learn_review.py --prune --stale-days 30 --evolve`.
4. **Backup dinh ky**: `python tools/backup.py --install-task` (03:30 hang ngay, go bang
   `--uninstall-task`) => `backups/atb-<instance>-<ts>.zip` (da kiem chung doc lai; `.gitignore` chan `backups/`).

Watch: TESTNET kill-switch trip lai (6 loi lien tiep, muc 12) — reset demo-only; LIVE co
1 `LIVE INTERLOCK` trong cua so (xem tiep).

**B-046 — "đã test xanh" không có nghĩa là "hành vi không đổi" (09/11, 3 tài liệu giải pháp).**
Đối chiếu 3 tài liệu (Golden-Set Eval / Decision Log / Measured Context) với code: hai trụ cột
đầu **đã có** ở mức tốt (`OPEN` 36 trường + `feats` 20 chiều; `AGENT` có cost/latency/shadow;
`learner_refit` holdout 80/20 + lưới trung tính; `backtest` tính phí + khớp bi quan). Thiếu đúng
**lớp giữa**: (a) bộ ca **cố định, có đáp án** chạy được trước khi đổi code; (b) **mã lý do** để
đếm/so sánh được thay vì văn bản tự do (grep `reason_code` = **0** kết quả trong 7.071 dòng
journal); (c) `decision_id` nối phiếu ↔ lệnh (vì thiếu nên §28.6 chỉ ghép được **31/133** phiếu).
Đã làm (a)+(b): `tools/golden_build.py` sinh `golden/cases.jsonl` **26 ca** (normal 11 / edge 10 /
failure 5) phủ **8 cổng** — ca gọi **thẳng** `learner.extract_features`/`OnlineLearner.edge`/
`strategy.classify_strategy`/`gate_check`/`lessons.gate_list`/`portfolio.can_add_risk`/
`can_open` và đọc `feats` **thật** trong journal; `tools/golden_set.py` so `sha1(output)` với
`golden/baseline.json` ⇒ `--check` **kêu cả khi ca vẫn "xanh" nhưng hành vi đã đổi** (DRIFT) —
đúng thứ `tests/` không làm được; `reason_codes.py` = 31 mã / 7 nhóm + `classify_text()` đọc
được lý do **cũ** ("tran risk danh muc" → `RISK_CAP`). Test chốt `tests/test_golden_set.py`
(**20**): suite **1437 OK**. Tự bắt 2 lỗi của chính harness khi chạy (gộp `must`/`must_not` ⇒
`must_not` bị **đảo nghĩa**; `extract_features` có 2 tham số bắt buộc ⇒ ca "trung tính" ném
`TypeError`) — giữ lại làm bằng chứng harness có tác dụng. **Chưa làm**: gắn `reason_code` +
`decision_id` vào đường GHI của bot (cần restart 2 instance), TTL/freshness theo nguồn, golden
set cho `entries_gate`/`api_ban`/kill-switch/equity lệch. Chi tiết + thứ tự: `REPO_IDEAS.md` §29.

**B-045 — không có mã lý do và không có khoá nối phiếu↔lệnh (09/11, đợt 2).** Đo trên
`logs/journal.jsonl`: **0** trường `reason_code` (7.071 dòng) và **0** khoá chung giữa `AGENT`
và `OPEN` ⇒ `council_eval` chỉ ghép được **31/133** phiếu, còn `brier 0,341` (hội đồng khai 83%
nhưng thắng 57%) không có cơ chế nào chặn. Đã sửa: `reason_codes.py` **40 mã** + `STATUS_CODES`
(status thật của vòng quét → mã) + `new_id()`; `turbo_round` gán mã cho **mọi** kết quả ở **một
chỗ** cuối vòng, ghi `decision_id`+`reason_code` vào `OPEN`, truyền cùng id vào mọi phiếu `AGENT`;
`pair_cases` ưu tiên ghép theo `decision_id` và `match_stats()` tách "chính xác" khỏi "đoán";
`agents.cap_confidence` **hạ trần confidence về 0,7 khi n<20 mẫu** (env `AGENT_CALIB_*`), lý do
ghi vào `note`. Test: `tests/test_reason_codes_wiring.py` (**18 test**).

**B-046 (tiếp) — golden set 26 → 40 ca, 8 → 13 cổng (09/11, đợt 2).** Thêm `entries_gate`
(pause / hết hạn tự mở / file hỏng), `api_ban` (-1003 đọc mốc ms), `kill_switch` (5 lỗ liên tiếp,
lỗ ngày 28,3%, loss DUST), `go_live` (thiếu key LIVE, ví < ngưỡng), `council_ready` (autonomy
ladder thành luật kiểm tra được). Số đo: golden **40/40 PASS** + `--check` = 0, suite **1456 test
OK**, bug catalog **45 lớp / 133 test**.

> Ba lỗi **thật** bắt được trong đợt 2: `insufficient` khớp nhầm `DATA_MISSING` (lệnh `-2019` bị
> xếp nhóm data thay vì execution); câu lệnh hiệu chuẩn làm prompt vượt ngân sách token
> (`1140 > 1000` ký tự); và hạ trần confidence làm đổi kết quả test council cũ ⇒ phải **viết lại
> test cho đúng luật mới** + thêm test ngược (đủ mẫu thì KHÔNG hạ), không nới ngưỡng cho xanh.
> **Đã có hiệu lực trên cả hai bot**: `decision_id`/`reason_code` có trong `logs/journal.jsonl`
> từ 09/11/2026 (TESTNET 19:13, LIVE 23:28).

**Đợt 3 (09/11) — hội đồng tự biết mình thiếu gì, tự vận hành có giới hạn, và tài liệu bị máy kiểm.**
Bốn việc còn thiếu của §29 đã xong; số đo lấy từ máy, không chép tay.

- **#4 Tuổi dữ liệu theo nguồn** — `freshness.py`: `TTL_SEC` (nến 900 s, phái sinh 1200 s), `REQUIRED=("candles",)`,
  `level_of()` → `ok/warn/stale/dead`. `turbo_demo` ghi `candles_ts`/`deriv_ts`/`liq_ts`, tính `data_age`,
  dữ liệu quá **3× TTL** ⇒ `SKIP_STALE` (chặn quyết định, không chỉ cảnh báo); `data_age` vào payload + `OPEN`;
  prompt hội đồng có dòng tuổi dữ liệu để model **nói được** "tôi đang nhìn dữ liệu cũ". Test: `tests/test_freshness.py`.
- **#7 Ngữ cảnh sạch cho phiếu review** — `agents.review_payload`/`sanitize_review` chỉ cho qua `REVIEW_KEYS`
  (allowlist), cắt text dài, phiếu mang `decision_id` ⇒ hết chuyện model thấy cả journal thô.
- **B-047 Tài liệu lệch code + DRIFT giả (09/11).** Trong một ngày tài liệu lệch code **3 lần** (31→38 mã,
  26→45 ca, 43→47 lớp) — mỗi lần chỉ do người tình cờ thấy; **6 tool** trong `tools/` không tài liệu nào nhắc tên.
  Đồng thời `golden_set --check` báo DRIFT **mỗi ngày**: ca `jrn-feats-integrity` đọc journal thật nên digest
  gồm `n_checked`/`n_open_rows` (số tăng theo dữ liệu) ⇒ đỏ dù hành vi không đổi. Sửa: `tools/drift_docs.py`
  so **từng lời khai** trong tài liệu với giá trị **tính từ code**, bắt tool không được nhắc, bắt mã lý do gõ sai
  (khoảng cách sửa ≤ 2, miễn trừ biến môi trường đọc từ `config.py`); `golden_set` chỉ hash `_contract_view()`
  = các key **đã khai** trong `expect.output`. Test: `tests/test_selfops.py::TestDriftDocs`, `tests/test_golden_set.py::TestDigestHopDong`.
- **B-048 Không tự biết thiếu gì / không tự vận hành được (09/11).** Đo: `brier 0,3467` (>0,25), ghép phiếu→lệnh
  **0% chính xác** (chưa có `decision_id`), 11 model chưa đủ mẫu, 1 model `value_r ≤ 0` — nhưng không có danh sách
  nào nói "đang thiếu gì"; nếu cho tự xử lý **không giới hạn** thì bước tiếp theo là tự restart / tự gỡ kill-switch
  trên **tài khoản thật**. Sửa: `tools/council_gaps.py` sinh thiếu hụt **từ số liệu** (bắt buộc `metric/value/target/
  needs/action/auto`) → `COUNCIL_GAPS.md`; `tools/selfops.py` `plan()` thuần tuý, `run()` mặc định **DRY-RUN**,
  ghi `logs/autonomy.jsonl`; **chặn cứng**: việc đụng state (`restart`, `kill_reset`) chỉ tự chạy trên instance
  không phải LIVE, và trên TESTNET chỉ gỡ kill-switch khi **đã sang ngày UTC + không còn vị thế**; refit chỉ khi
  đủ mẫu và ≥ 12 giờ. Chạy `python tools/selfops.py --instance live` **không** đụng state LIVE trừ khi thêm
  `--allow-live-state` (và việc bị chặn vẫn được ghi log, không im lặng). Test: `tests/test_selfops.py`.

> Lỗi thứ ba của chính harness: digest "ổn định" ban đầu vẫn đổi theo ngày, và **hai test cũ chốt sai luật**
> (đổi *key không khai* từng bị coi là drift; so digest với một view **bằng** chính nó). Đã viết lại test theo
> luật mới: **đổi giá trị key đã khai ⇒ PHẢI drift**, thêm key không khai ⇒ **KHÔNG** drift — không nới ngưỡng.
> Số đo đợt 3 (TESTNET): golden **45/45 PASS / 14 cổng** + `--check` = 0, `drift_docs --check` **0 lệch**,
> bug catalog **47 lớp / 148 test**, suite **1499 test OK**. `reason_codes` giữ **38 mã / 7 nhóm**.
> Vẫn chờ người vận hành: (a) đối soát equity LIVE 27,56 USDT, (b) quyết định đóng 12 vị thế legacy TESTNET
> đang chiếm hết ngân sách rủi ro, (c) xoay key Blockworks (403 ở mọi đường dẫn).

**Đợt 4 (09/11 đêm) — THI HÀNH 4 việc "chờ người quyết", và lỗi thật thứ 5 lộ ra trong lúc thi hành.**

1. **Đối soát LIVE (B-050).** Vi thật **27,90 USDT** (đỉnh 38,44), kill-switch trip "daily loss 28,31 %".
   Journal nói ngược: 675 dòng `CLOSE`, tổng `pnl` **+124,50**. Đối chiếu **fill thật** (7 ngày, 720 fill):
   **102 vòng lệnh**, chỉ **3** khớp `OPEN` trong journal, **99 vòng KHÔNG có `OPEN`** = người đặt tay,
   PnL **−4,61 USDT**; **bot 0 vòng** trong cửa sổ đó. ⇒ Khoản lỗ **không phải do chiến lược**. Đã
   `reconcile.py --apply` ghi bù **1 `CLOSE`** thiếu (backup `journal.jsonl.bak-20261109-195958`);
   `positions.py` xác nhận **1 vị thế ETH mở tay** ngoài `managed_state`.
2. **B-049 — trần tổng risk tính sai mẫu số (lỗi thật, do số liệu bắt được).** `position_size()` tính risk
   trên `size_base = min(BALANCE_USDT, equity)` = **1000** nhưng `can_add_risk()` được gọi với `bot.equity`
   thật của ví demo (**3239**) ⇒ mỗi lệnh 4 USDT chỉ chiếm **0,13 %** thay vì **0,40 %** ⇒ trần 1,6 % cho phép
   ~12 vị thế; chốt thứ hai (`max_positions_block`) lại **cố ý bỏ qua ở DEMO** ⇒ không còn gì chặn. Bằng chứng:
   journal **13 `OPEN` trong 45 giây** (09:27:41 → 09:28:07) và **21 vị thế** còn mở. Sửa:
   `portfolio.risk_cap_base(balance, equity)` + truyền `_cap_base` vào **cả hai** chỗ gọi `can_add_risk`,
   ghi `cap_base` vào kết quả `SKIP_RISK`. Test chốt **số vị thế tối đa** (mô phỏng mở liên tiếp): **4** với
   hàm mới, **12** nếu dùng mẫu số cũ (giữ lại làm bằng chứng). Sau khi restart: bot mở đúng **4 lệnh**
   (20:43:10 → 20:43:22) rồi các ứng viên sau bị chặn với lý do **"đang 1,59 % + mới 0,40 % > 1,60 %"**
   (trước khi sửa: "mới 0,13 %").
3. **Dọn TESTNET về trạng thái phẳng.** Dừng bot → đóng **20/21** vị thế bằng `BinanceFutures.close_position()`
   (đường `_close_exact`, vì `reduceOnly` bị sàn từ chối `-2022`; `STOP_MARKET closePosition` trả `-4120`
   "dùng Algo Order API") → xoá `managed_state` (backup) → chạy lại. Tổng uPnL lúc đóng **+8,87 USDT**.
   Còn **1 vị thế dust AXS qty=1 (notional 0,83 USDT)** không thể đóng: `reduceOnly` → `-2022`,
   không `reduceOnly` → `-4164` (notional < 5) ⇒ **giới hạn của sàn demo**, ghi lại thay vì lách.
4. **LIVE: giữ MONITOR-ONLY có chủ đích** (kill-switch vẫn treo), nhưng **chạy code mới** để thống nhất bản
   revision. Quyết định dựa trên số: equity 27,90 USDT ⇒ risk 0,6 % = **0,17 USDT/lệnh**, mà sàn đòi notional
   ≥ 5 ⇒ `SIZE_TO_MIN_NOTIONAL` sẽ nâng qty lên 5 USDT ⇒ risk thật ~0,5 USDT ≈ **1,7 %** mỗi lệnh, sát trần 2 %
   — chưa xứng đáng khi hội đồng còn `brier 0,34`. Một lệnh để mở lại khi anh quyết:
   `python tools/restart_bot.py --target live --reset`. **Lưu ý đã đo được**: restart LIVE làm bot **adopt**
   vị thế mở tay (ETH short) và chốt 30 % tại 1,87R + dời SL về hoà vốn (bảo vệ tốt hơn, nhưng là vị thế của người).
5. **Blockworks: KHÔNG có trong code.** `grep -i blockworks` trên toàn repo (`*.py`, `tools/`, `*.md`) = **0 kết quả**,
   `.env` không có biến nào ⇒ key chỉ dùng trong lần khảo sát §28.4. Việc cần làm duy nhất là **thu hồi key**
   ở `app.blockworks.com` (không phải sửa code).

> Số đo sau đợt 4 (TESTNET & LIVE): bug catalog **49 lớp / 156 test chốt** (`--check` OK),
> golden **45/45 PASS / 14 cổng** (`--check` = 0), `drift_docs --check` **0 lệch**, suite **1507 test OK**.
> Đây là lần thứ ba liên tiếp một lỗi **tiền/đo lường** chỉ lộ ra khi *chạy trên dữ liệu thật* — nên
> quy trình từ nay: mọi kết luận về tiền phải đi qua `reconcile.py` + `positions.py` trước.



**Đợt 5 (10/11) — đóng nốt 3 việc tồn: dust, mở lại LIVE, và hội đồng "câm" vì tên model.**

1. **Dust AXS (notional 0,83 USDT) — đã đóng được, đường làm rõ ràng.** Thử theo thứ tự:
   `reduceOnly` → `-2022`; market không `reduceOnly` → `-4164` (notional < 5); `STOP_MARKET
   closePosition` qua endpoint thường → `-4120` ("dùng Algo Order API"); Algo API trigger cách xa →
   treo (không kích hoạt), trigger sát → `-2021 Order would immediately trigger`.
   **Đường duy nhất chạy được**: nâng vị thế lên ≥ 5 USDT bằng 1 lệnh cùng chiều (7 hợp đồng,
   notional 5,78) rồi đóng TOÀN BỘ 8 hợp đồng bằng market không `reduceOnly` (notional 6,6 — chính
   đường `_close_exact` của bot). Kết quả: **`DA PHANG`**. TESTNET còn đúng **4 vị thế** do code mới mở.
2. **Mở lại LIVE** (`tools/restart_bot.py --target live --reset`): kill-switch gỡ, bot vào lại đường
   giao dịch. Bằng chứng ngay sau đó: `TURBO OPEN LONG 1000000MOG qty=53.9 … | size_base=27.88
   risk=0.20$ (0.60% cua size_base)`; các cặp khác bị `SKIP_MAX_POS` ("max positions 2 reached") ⇒
   **cả hai chốt (risk% và MAX_POSITIONS) đều hoạt động**. Journal LIVE có `OPEN` với
   `decision_id = d-20261109-162812-064d20`, `reason_code = TAKE`, `data_age` ⇒ telemetry mới đã chạy
   trên tài khoản thật.
3. **B-051 — hội đồng "câm" vì tên model không có trong GÓI.** Log chỉ ghi `critic loi -> NO_OPINION`
   rồi `2/2 model copilot deu abstain -> provider 'copilot' bi chan (pause)`. Đọc kỹ: `Error: Model
   "claude-haiku-4.5" from --model flag is not available.` Đo lại bằng `tools/provider_probe.py --copilot`:
   **15/15** tên model trong tài liệu CLI đều `MODEL_GATED`, **chỉ `--model auto` chạy được** (rc=0, 24 s);
   (`OK/MODEL_GATED/AUTH/QUOTA/ERR/RATE`), `provider_probe --copilot` (đo từng model, `{prompt}` là MỘT đối số),
   `.env` cả 2 instance → `AGENT_COUNCIL_MODELS=auto` (kèm ngày + bằng chứng). Sau restart:
   TESTNET `hoi dong 5 model: 0A/4V`, LIVE `5 model: 1A/4V`.
   **Kiểm lại sau khi đăng nhập OAuth** (`copilot login` → "Signed in as johntuan0906-ux"): vẫn **1/4**
   (`auto` OK 20 s; `claude-sonnet-5.5`, `gpt-6.1-sol`, `grok-4.7` đều `MODEL_GATED`) ⇒ gói này **chỉ có
   `auto`**, nên `auto` là cấu hình ĐÚNG, không phải giải pháp tạm.

> **Bài học lặp lại lần thứ 4**: cả ba việc trên đều "im lặng" — không dòng log nào *nói* nguyên nhân.
> Quy ước ghi vào `OPERATIONS.md`: mỗi lần "hội đồng im" phải chạy `tools/provider_probe.py --copilot`
> **trước** khi sửa code; mỗi lần "không đóng được vị thế" phải ghi **mã lỗi sàn** (`-2022`/`-4164`/
> `-4120`/`-2021`) vào CONTEXT, không thử mò.


**Kiểm tra provider (12/11):** Copilot CLI chỉ chấp nhận `--model auto` trên gói đã thử. Dùng
`python tools/provider_probe.py --copilot` để kiểm tra và làm mới `logs/model_probe.json`.
Qwen CLI có probe riêng; model id phải theo định dạng `modelType/model`.

**Candidate Copilot:** `AGENT_COUNCIL_MODELS_CANDIDATES` được tự thêm vào roster khi cache báo `OK`
trong thời hạn `AGENT_COUNCIL_PROBE_TTL_DAYS`; không cần sửa cấu hình sau mỗi lần thay gói.
6. **B-053 — "hội đồng nói dối" có chỉ số (làm ngay Bước 1 của roadmap).** `tools/selfops.py` thêm 3 chỉ
   số + 3 mã lý do (`COUNCIL_SILENT`, `MODEL_DORMANT`, `ROUTINE_SILENT`), tất cả `auto=False`:
   - **`roster_drift`** — khai báo vs phiếu THẬT trong 24h. Đo trên máy 13/11:
     TESTNET `khai 5 model, 24 giờ qua chỉ 1 model có phiếu; 4 model CÓ GỌI nhưng trả NO_OPINION`;
     LIVE `khai 5, 24h qua 0 model có phiếu`.
   - **`model_dormant`** — từng có phiếu trong 7 ngày, nay im: TESTNET/LIVE đều báo 4–5 model
   - **`routine_silent`** — `logs/autonomy.jsonl` không có bản ghi `applied` mới: TESTNET **101 giờ**,
     LIVE **chưa bao giờ** ⇒ "tự vận hành" trước nay chỉ chạy khi có người gõ lệnh.
   Hàm mới đều THUẦN TUY và đọc theo INSTANCE: `read_env`, `roster_from_env` (áp tiền tố provider, lọc
   `*_SKIP_MODELS`/`AGENT_COUNCIL_IGNORE`, bỏ `..._CANDIDATES`), `vote_stats` (tách `votes` và
   `attempts` — để phân biệt "hết credit" với "không được gọi"), `_last_applied_ts`; `state(root=...)`
   nạp cả 3. 10 test chốt trong `tests/test_selfops.py::TestCrewNoiDoi`.
7. **Audit bảo mật theo 6 pha + sửa 3 lỗ thật (B-054, B-055).** `SECURITY_AUDIT.md` (6 pha của
   `cloudflare/security-audit-skill`) + `security/findings.json` + `tools/security_audit.py --check`
   (máy đọc lại code để xác nhận bằng chứng, không tin văn xuôi). **Đo được, không suy đoán**:
   - **F-01 (high, đã sửa)** — `serve_glow.py` phục vụ cả thư mục repo: `HEAD /.env` → **200,
     `Content-Length: 29804`** = đúng size `.env` (key Binance futures + `BINANCE_LIVE_*` + token
     Telegram). Sau khi sửa: **404**. Chặn theo tên + theo thư mục trong `translate_path`.
   - **F-02 (medium, đã sửa)** — `telegram_bridge`: allowlist `chat_id` **rỗng thì cho qua** ⇒ ai nhắn
     cho bot cũng điều khiển được (`/status` lộ vị thế, `/ask` ghi hàng đợi, và vì cả 2 instance đang
     `TELEGRAM_ALLOW_WRITE=true` nên `/restart`, `/reset ... confirm` cũng chạy). Đảo thành fail-closed.
   - **F-04 (low, đã sửa)** — token Telegram nằm trong chuỗi lỗi `urllib3` (`url: /bot<TOKEN>/...`) rồi
     được ghi ra `logs/telegram_bridge.log` ⇒ `redact()` ở cả 2 nơi.
   - Chấp nhận có lý do: F-03 (bridge Copilot không token — đo được quyền veto = 0 nên chưa có tác
     động tiền), F-05 (`state_sync` ghi key vào `.env`), F-06 (`restart_bot` kill PID từ file).
   - Loại (không đủ bằng chứng): "prompt injection từ tin tức" ⇒ ghi thành hardening note kèm điều kiện
     đổi trạng thái (trước khi bật `AGENT_VETO_AUTHORITY`).
8. **Bước 3 roadmap: đo lường tử tế (B-056, B-057).**
   - `tools/perf_report.py` — 8 chỉ số (CAGR · Sharpe · Sortino · Calmar · MaxDD · Ulcer · PF · kỳ vọng)
     từ **journal thật**, tách theo `setup_type`/`market_regime`, ghép context OPEN→CLOSE FIFO.
     Đo trên TESTNET 7 ngày: **PF 1,38 · WR 66,4% · MaxDD 4,69% · Ulcer 3,15%** (125 lệnh).
     Hai cảnh báo tự động: kỳ vọng R và USDT **ngược dấu** (dấu vết B-050), và vốn về ≤ 0.
   - `PAIR_COOLDOWN_MIN=60` trong `entries_gate.in_cooldown()` — cặp **vừa THUA** không vào lại
     trong 60′; đọc journal (sống qua restart), **không** chặn lệnh thắng (khác `COOLDOWN_SEC` đối
     xứng + chỉ trong RAM). Cache theo `(path, mtime, size)` vì hàm chạy cho ~460 cặp mỗi vòng.
   - `exchange.classify_error()` — **một** bảng phân loại lỗi sàn (13 nhóm + `retryable` + `ban_until`);
     `is_reduce_only_rejected()` và `turbo_demo.parse_ban_until()` chỉ còn là vỏ của nó.
9. **Thi hành trên máy thật (15/11, sau khi được duyệt).**
   - **Restart cả 2 instance** để code mới có hiệu lực: TESTNET supervisor **102884** (round 1,
     equity **3226,95**, 4 vị thế), LIVE supervisor **80788** (round 1, equity **38,04**, 3 vị thế);
     `ops.py` báo **0 lỗi/7 phút**, không mất vị thế nào (9 + 3 vị thế trước/sau như nhau).
   - **Quyền key (đo bằng API, không đoán):** `enableWithdrawals=false`, `enableInternalTransfer=false`,
     `permitsUniversalTransfer=false`, `enableFutures=true`, `ipRestrict=true` ⇒ **không rút được tiền**;
     riêng `enableSpotAndMarginTrading=true` là **quyền thừa** → đưa vào `ops_queue` #17.
   - **Token Telegram trong log:** quét cả 2 instance = **0 lần** ⇒ F-04 chưa từng xảy ra, không cần rotate.
   - **Cooldown theo cặp:** kiểm bằng đồng hồ giả trên journal thật — AERO −1,0147R: t+10′ **chặn**,
     t+60′+ **cho qua** (đúng nghiệm thu). Vị thế lỗ gần nhất lúc kiểm đã 213 phút trước nên bot chưa có
     gì để chặn — đúng như thiết kế.
   - **Dọn bụi + danh sách cũ:** thêm `tools/close_dust.py` (nâng cùng chiều → đóng **toàn bộ** → đọc lại,
     DRY-RUN mặc định, LIVE cần `--yes-live`); đóng **ACE** (0,19 USDT) thành công **1/1**; `--prune-skip`
     làm `dust_skip.json` từ **14 → 0** symbol. Nhờ vậy `orders_audit` hết in nhãn "BỤI" sai và lộ ra
     **1 vị thế TRẦN thật**: `BAT` (27,7 USDT, không SL/TP) — cùng `BANK` (103) và `1000SHIB` (76) là
     **lệnh mở tay**, bot không quản lý ⇒ `ops_queue` #18 chờ người quyết (đóng / skip / adopt),
     KHÔNG tự đóng tiền của người khác.
10. **Hội đồng tự kiểm + đóng nốt 5 mục roadmap (15/11, đợt chót).**
   - `ops_queue`: trả lời **16 câu** bằng số đo (provider 402 ⇒ theo dõi bằng B-053; 7/7 vị thế đủ
     SL/TP; supervisor/child đã chạy; PSI **0 cảnh báo/0 vừa** khi đo lại; B-023 = lớp provider chứ
     không phải lỗi shell; H-20261026-007 **chốt là tốt hơn nền** n=128 avgR +0,272 vs +0,045), #17/#18
     bỏ qua theo quyết định người vận hành; **chỉ còn #8 (thu hồi key Blockworks) là việc của người**.
   - **#6** `tools/lessons_wiki.py`: `LESSONS.md` sinh từ journal + trích dẫn + `--check` từ chối
     "số không khớp nguồn" (đo: **31 khóa** đủ mẫu n≥8, ví dụ `B_BREAKOUT_RETEST` −0,736R/8 lệnh).
   - **#8** `bug_catalog --manifest` → `golden/bug_manifest.json` (hash **214** test chốt) ⇒ xoá/đổi
     tên test là `--check` đỏ (chống "xoá test cho xanh").
   - **#11** `freshness.candle_gaps()` + `turbo_demo` ghi `data_gaps`/cảnh báo khi coverage < 90%
     (trước đây `age_sec` chỉ biết "dữ liệu cũ", không biết "dữ liệu thủng lỗ").
   - **#10/#12** `AGENTS.md`: thêm mục **Harness (5 subsystem)** và bảng **Approval boundary**.
11. **Nhiệm vụ "vào LIVE tăng lãi đến cuối năm": hội đồng đọc 28 nguồn + quyết định bằng số (15/11).**
   Báo cáo: `RESEARCH_1115.md`. **Kết luận: KHÔNG bật LIVE hôm nay** — và lý do là một phát hiện mới:
   - Tách sổ: TESTNET có **1.086 lệnh bot (+44,72 USDT)** và **2.425 lệnh tay (−1.135,29 USDT)**; LIVE có
     622 lệnh bot (+138,16) / 80 lệnh tay (−9,38). Số **gộp** (PF(R) 1,83) là số của lệnh tay ⇒ vô nghĩa.
   - Sửa cổng: `live_ready.py` thêm `bot_pairs()/bot_stats()` + `MIN_BOT_TRADES_GATE=20`, cổng PF($) nay
     tính **riêng lệnh bot** và in cả 2 con số. Đo lại: **PF($) bot = 1,052** (14 ngày **0,750**, 30 ngày
     **0,481**) ⇒ chưa đạt 1,1. 4 test mới chốt (bỏ lệnh tay, đủ/thiếu mẫu, bot lỗ thật vẫn bị chặn).
   - **No-lookahead** (mục 2 của báo cáo): `exchange.fetch_ohlcv` bỏ **nến đang hình thành** theo
     `DROP_FORMING_CANDLE=true` (đã thêm vào `.env` 2 instance + `tools/instance_env.py`), 4 test.
     Đồng thời sửa lỗi nối dây `candle_gaps`: `df["ts"]` là datetime nên phải đổi sang epoch giây.
   - Kế hoạch 4 mốc đến 31/12 (M1 số đo sạch → M2 forward 14 ngày → M3 LIVE nhỏ với vốn ≥150 USDT →
     M4 tăng dần), mỗi mốc có điều kiện đo được; điều kiện bắt buộc trước M3: **PF($) bot ≥ 1,1** và
     PF(R) bot ≥ 1,2 trên 14 ngày, MaxDD ≤ 5%.
   - Hội đồng **không hứa lợi nhuận**; cam kết duy nhất: không vào LIVE bằng số sai + báo cáo PF($) bot mỗi tuần.
12. **Bỏ ngưỡng ">150 USDT" — tự điều phối phí theo số dư thật (15/11).** Làm toán lại thì thấy yêu cầu
   cũ **sai**: `phí/kỳ vọng = 2·fee/(exp_r·SL%)` — **không có `equity`** trong công thức; vốn chỉ ảnh
   hưởng `notional ≥ 5 USDT` và margin. Vì vậy thay bằng cổng `fee_edge.plan()` chạy trước mỗi lệnh:
   - `FEE_TAKER_PCT=0.05` · `MAX_FEE_RATIO=0.35` · `EXP_R_ASSUMED=0.086` (đo từ `perf_report --bot-only`).
   - Không đạt ⇒ `SKIP_FEE_EDGE` + nói rõ **"cần SL rộng ≥ X%"** (X = `2·fee/(exp_r·max_ratio)`), thay
     vì bắt người dùng đoán. Mã lý do mới `FEE_EDGE` (policy) ⇒ **42 mã**.
   - Đo thực tế: SL 5,1% (TESTNET) + exp_r 0,086 ⇒ phí **23%** kỳ vọng (đạt); SL 1,5% ⇒ **77%** (chặn).
     Nghĩa là: với 38 USDT **vẫn trade được**, miễn SL đủ rộng — đòn bẩy chỉ đổi margin, không đổi phí.
   - `tools/perf_report.py --bot-only` (mục 10) đã có: LIVE 30 ngày **66 lệnh · PF 1,57 · kỳ vọng 0,217R**.
13. **Copilot OK + ECONNRESET có mã riêng (17/11).**
   - `python tools\provider_probe.py --copilot`: **1/1 model dùng được** (`auto` → `OK` sau **66s**), cache
     `logs/model_probe.json` được ghi ⇒ hội đồng tự thêm model ở lần đo sau.
   - Lỗi người vận hành gặp: `Cannot connect to API: read ECONNRESET (Request ID: Xpmdd…)` khi chạy
     proxy/TLS inspection), KHÔNG phải sai key hay hết tiền. **Vì sao lặp liên tục**: code cũ xếp lỗi
     này vào `ERR` (không có mã mạng) và retry **0,3s cố định × 2** ⇒ hỏng cả 2 lần ⇒ cầu dao TẮT
     provider ⇒ hội đồng im lặng (B-058).
   - **Đã sửa**: mã `NETWORK` cho 8 biến thể (econnreset/connection reset/aborted/refused/epipe/
     socket hang up/network unreachable/getaddrinfo), **backoff luỹ thừa** 0,3→0,6→1,2… trần 8s,
     `AGENT_RETRY_ATTEMPTS` mặc định **3**; lỗi vĩnh viễn (401/400) vẫn fail ngay. 7 test chốt.
   - Antigravity CLI: cài bằng `irm https://antigravity.google/cli/install.ps1 | iex` ⇒ **v1.5.9** ở
     `%LOCALAPPDATA%\agy\bin\agy.exe`, thư mục đã có trong PATH người dùng (mở terminal mới rồi `agy`).
14. **B-059 — công cụ chỉ-đọc cũng làm ban dài thêm (17/11).**
   - Đo thật: 16:33 hết ban → bot quét lại, chạm `-1003`, ghi `api_ban.json` = **17:50**; ngay sau đó
     chạy `orders_audit.py --target live` "kiểm kê" ⇒ request vẫn đi ra ⇒ Binance **cộng thêm giờ**.
   - Vá: `orders_audit.ban_until(base)` đọc `logs/api_ban.json` **trước** khi tạo client; đang bị chặn ⇒
     in `[CHO] ... con N phút (tới HH:MM:SS) -> KHONG goi API`, `exit 3`, **0 request**. File hỏng/không có
     ⇒ 0 (fail-open). 3 test chốt.
   - Vận hành: **không chạy tool đọc sàn khi đang bị chặn**; bot tự nghỉ `phase=api_ban` rồi tự chạy lại.
15. **B-060 — `strategy` chỉ sống trong RAM ⇒ cổng chặn chiến lược bị MÙ (19/11).**
   - Đo thật: `logs/strategy_stats.json` của LIVE có `NONE` n=455 (mới) nhưng `D_RANGE_REVERSAL` /
     `B_BREAKOUT_RETEST` / `A_TREND_PULLBACK` **đứng im từ 11/11** — trong khi
     `perf_report --split strategy` (đọc `strategy` ở bản ghi OPEN) vẫn thấy
     **D_RANGE_REVERSAL −81 USDT** và **B_BREAKOUT_RETEST +186 USDT**.
   - Nguyên nhân: `_pending_feats[sym]["strategy"]` là dict RAM; restart (hoặc vị thế được adopt lại) ⇒
     `pend=None`, `exr` không có strategy ⇒ `strat="NONE"` ⇒ `bump()` cộng sai vào nhóm `NONE` ⇒
     `strategy.gate_check` (tự động) **không bao giờ** thấy chiến lược đang lỗ.
   - Vá: `ManagedTrade.strategy` + `managed_state.FIELDS` (sống qua restart) · `turbo_demo` gán
     `_mng.strategy` ngay khi mở (cả 2 đường) · lúc đóng: `pend → managed → last_exits → NONE` ·
     `bot._record_exit` ghi `strategy` vào `last_exits` + dòng CLOSE journal (3 đường: thường/DUST/FLATTEN).
     3 test chốt + 1 test `perf_report --split strategy`.
   - **Quyết định chiến lược (bằng chứng 2 instance, `--bot-only --days 0`):**

     | Chiến lược | TESTNET (n) | LIVE (n) | Kết luận |
     |---|---|---|---|
     | `B_BREAKOUT_RETEST` | PF **1,30**, +0,770R, **+170 USDT** (n=257) | PF **2,63**, +0,198R, **+186 USDT** (n=118) | **GIỮ — nguồn lãi duy nhất** |
     | `NONE` | PF 1,02, +0,029R, +27 (n=736) | PF 1,07, +0,080R, +35 (n=440) | hoà vốn; chưa đủ bằng chứng để chặn |
     | `D_RANGE_REVERSAL` | PF 0,44, −0,191R, **−84** (n=49) | PF 0,41, −0,137R, **−81** (n=49) | **CHẶN** |
     | `A_TREND_PULLBACK` | PF 0,43, −0,264R, **−78** (n=41) | PF 0,82, +0,075R, −2,6 (n=11) | **CHẶN** |

     Đã đặt `.env` **cả hai instance**: `STRATEGY_BLOCK=A_TREND_PULLBACK,D_RANGE_REVERSAL` (chặn CỨNG,
     không phụ thuộc số liệu tích luỹ) — kiểm chứng `gate_check` trả `blocked=True` cho 2 mã trên và
     `blocked=False` cho `B_BREAKOUT_RETEST`.
   - **Kích thước lệnh: KHÔNG tăng.** Risk 1%/lệnh (≈0,38 USDT trên vốn 37,82), trần tổng rủi ro LIVE
     2,0% (TESTNET 1,6%), `MAX_POSITIONS` 2 (LIVE) / 4 (TESTNET). Kỳ vọng +0,20R/lệnh nhưng cổng
     `live_ready.py` còn CHẶN (`PF($)` 30 ngày bot-only 0,426 < 1,1) ⇒ tăng size lúc này là tăng rủi ro
     trên edge chưa được chứng minh.
   - **Hàng đợi người vận hành: ĐÃ ĐÓNG HẾT 4 câu** (#8 Blockworks, #9 `1000SHIB`, #10 `1000PEPE`,
     #11 hình học SL/TP). `#9/#10` là **vị thế mở TAY** (notional ~0,004–0,008 USDT < minNotional 5 ⇒
     sàn không cho đặt SL/TP — `dust_skip`, B-024), không phải lỗi bot. `#11`: **6×ATR/12×ATR đã được
     áp dụng** (`SL_ATR_MULT=6`, `TP_ATR_MULT=12`, giá trị cũ 14/69 comment lại) và đang chạy.
     `#8` còn lại **một việc của người**: thu hồi key trên `app.blockworks.com` (code **0** tham chiếu).
   - Catalog **59 lớp / 229 test chốt**; `bug_manifest` digest `3dbce49d`.
16. **B-068 — CHU KỲ BAN IP lặp lại: 40 cặp/vòng + quét NGAY khi vừa hết ban (19/11).**
   - Đo thật: `logs/api_ban.json` của LIVE **11:18:36 → 11:59** (chỉ 1 request đọc cũng bị cộng giờ),
     rồi **→ 20:30** sau vòng quét 40 cặp ngay lúc restart 18:31. Cả ngày LIVE gần như không quét
     được vòng nào ⇒ **không tự đặt lại được SL/TP** (2–3 vị thế nằm trần).
   - Nguyên nhân: 2 instance + hội đồng + công cụ **dùng chung 1 IP**; 40 cặp × `SCAN_WORKERS=8`
     đẩy weight 1 phút sát trần 2400 ⇒ `-1003`; và mỗi request **trong lúc bị chặn** lại cộng giờ.
   - Vá: `scan_plan.pick_scan_batch()` — quét **từng đợt** quay vòng, **vị thế đang mở luôn được quét**
     (`must_include`), `batch=0` ⇒ giữ hành vi cũ · `scan_plan.warmup_seconds()` — chờ `SCAN_WARMUP_SEC`
     trước vòng quét **đầu tiên** sau restart và **ngay sau khi ban hết hạn** (`_resume_after_ban`).
     `.env`: LIVE `SCAN_BATCH=12`/`SCAN_WORKERS=4`, TESTNET `SCAN_BATCH=20`/`SCAN_WORKERS=6`, cả hai
     `SCAN_WARMUP_SEC=120` ⇒ ~150–200 weight/phút thay vì ~600–900, còn địa cho hội đồng + công cụ.
     7 test chốt (cả 2 hướng: phải cắt đợt / phải lấy hết, phải chờ / phải không chờ).
   - Catalog **67 lớp / 260 test chốt**.
17. **B-069 — `arm_protection.py --arm` ĐẶT TRÙNG SL/TP trên LIVE (20/11).**
   - Đo thật: chế độ đọc in đúng `LENH TREO: 15` (mỗi vị thế 2 lệnh) nhưng `--arm --yes-live`
     vẫn đặt thêm **14 lệnh** ⇒ 6 vị thế còn lại thành **4 lệnh bảo vệ/vị thế**
     (STOP_MARKET=14, TAKE_PROFIT_MARKET=13) + 3 lệnh mồ côi (BTC/ETH đã đóng).
   - Nguyên nhân: chế độ đọc chỉ **in** số lệnh treo; nhánh `--arm` đặt **vô điều kiện**
     (`for tag, otype, price in (("SL",...), ("TP",...))`), không hề so với lệnh đang có.
   - Vá: `arm_protection.missing_legs(existing, sl, tp)` — hàm **thuần**, phân loại theo `type`
     (`STOP_MARKET/STOP/STOP_LOSS/TRAILING_STOP_MARKET` = đã có SL; `TAKE_PROFIT_MARKET/
     TAKE_PROFIT/TAKE_PROFIT_LIMIT` = đã có TP; `LIMIT`/không type **không** tính; giá ≤ 0 ⇒ bỏ
     chặn đó). `--arm` chỉ đặt chặn còn thiếu, vị thế đủ bảo vệ in `-> KHONG dat them`.
   - Dọn hậu quả (đã làm, LIVE): `orders_audit --target live --dedupe` (huỷ 15, giữ 12) →
     `--cancel-orphans` (huỷ 2) ⇒ **6 vị thế × 2 lệnh**, `KET LUAN: gon`.
   - 7 test chốt (cả 2 hướng: phải đặt / phải không đặt). Catalog **68 lớp / 267 test chốt**.
18. **B-070 — `close_dust.py`: lệnh NÂNG nhỏ hơn minNotional ⇒ vị thế bụi SÁT NGƯỠNG không bao giờ đóng được (21/11).**
   - Đo thật TESTNET: `--apply` đóng được 3 vị thế (0,00–0,01 USDT) nhưng **NEAR** (qty 1.0 = 2,87 USDT)
     lỗi `-4164 Order's notional must be no smaller than 5`: tool cần thêm 3,13 USDT để lên 6 ⇒
     **lệnh nâng** chỉ 3,13 USDT ⇒ sàn từ chối ⇒ vị thế nằm lại, không SL/TP (dưới minNotional).
   - Nguyên nhân: `plan_raise()` tính USDT cần cho **vị thế**, nhưng Binance kiểm notional của
     **từng lệnh**.
   - Vá: `add_order_usdt(need, min_notional) = max(need, min_notional)` cho lệnh nâng; sau khi làm
     tròn theo step còn kiểm lại `qty*price >= minNotional`, thiếu thì nâng thêm bước (×1,5, tối đa
     3 lần); vẫn thiếu ⇒ **không đặt lệnh**, báo `step quá lớn, phải đóng tay` (trước đây đặt rồi ăn `-4164`).
   - 4 test chốt (gồm đúng ca NEAR 2,87 USDT @ 3,13). Catalog **69 lớp / 271 test chốt**.
19. **B-071 — Đọc bảo vệ lỗi bị coi là "không có bảo vệ" ⇒ bot đặt TRÙNG cặp SL/TP thứ 2 (22/11).**
   - Đo thật LIVE 23:37: `orders_audit --target live --json` → `orders=12, positions=5,
     dupes={"ETH/USDT:USDT": 4}`; `arm_protection.py` đã vá (B-069) và bot dùng `cancel_first=True`
     nên nghi vấn rơi vào đường **re-arm định kỳ**.
   - Nguyên nhân: `algo_orders()` nuốt lỗi đọc Algo API rồi trả `[]` ⇒ `fetch_protection()` trả
     `{sl: None, tp: None}` ⇒ `_rearm_missing()` kết luận "thiếu bảo vệ" ⇒ đặt lại với
     `cancel_first=False` ⇒ **mỗi lần đọc lỗi là thêm 1 cặp** (chạm trần stop-order, cặp cũ vẫn nằm
     đó và có thể kích hoạt sai).
   - Vá: `algo_orders(..., raise_on_error=False)` · `fetch_protection()` thêm khoá **`unknown`**
     ("KHÔNG ĐỌC ĐƯỢC", chỉ bật khi thiếu thông tin) · `_rearm_missing()` gặp `unknown` ⇒ không huỷ,
     **không đặt thêm**, log `RE-ARM BO QUA … (API loi)`, thử lại vòng sau.
   - Dọn trạng thái (đã làm, LIVE): `orders_audit --dedupe` đưa 12 → **10 lệnh / 5 vị thế**,
     `dupes={}`, `naked=[]`.
   - 6 test chốt. Catalog **70 lớp / 277 test chốt**.
20. **B-072 — Vị thế "NỬA BẢO VỆ" không bao giờ được đặt chặng còn thiếu (23/11).**
   - Đo thật LIVE 10:55: `arm_protection.py --target live` → **SOL/USDT chỉ có 1 lệnh** (4 vị thế khác
     có 2); `orders_audit --json`: `STOP_MARKET=4, TAKE_PROFIT_MARKET=5`, `naked=[]` ⇒ cặp "nửa bảo vệ"
     **lọt** mọi cổng (chỉ đếm số lệnh, và `naked` chỉ bắt vị thế 0 lệnh).
   - Nguyên nhân: `_rearm_missing()` chỉ xử lý khi **thiếu cả hai** chặng (`continue` ở mọi trường hợp
     khác), còn `stop_tp_orders()` luôn đặt **cả hai** ⇒ không có đường nào chỉ vá 1 chặng; huỷ rồi đặt
     lại có nguy cơ mất chặng tốt (vị thế trần).
   - Vá: `stop_tp_orders(..., legs=("tp",))` chỉ đặt chặng yêu cầu (mặc định vẫn cả 2) ·
     `_rearm_missing()` tính `half` từ `prot` ⇒ đặt **đúng chặng thiếu**, `cancel_first=False` ·
     `arm_protection.py` in `<-- THIEU SL/TP` và tổng kết "N vị thế chỉ còn MỘT chặng".
   - 5 test chốt. Catalog **72 lớp / 292 test chốt**.
20. **B-073 — ADOPT ghi `OPEN` lặp cho CÙNG một vị thế ⇒ journal đầy `OPEN` "mồ côi" (26/11).**
   - Đo thật LIVE 09:25: `journal.jsonl` = **721 OPEN / 747 CLOSE** nhưng `positions.py`/`live_ready.py`
     báo `OPEN` chưa `CLOSE` mãi (8 → 59 trong 30 phút), `live_guard.py` cảnh báo mỗi lần chạy.
   - Nguyên nhân: `position_sync.adopt()` chạy lại **mỗi lần restart** và **mỗi `ADOPT_EVERY_ROUNDS`**,
     mỗi lần lại ghi `OPEN adopted=True` cho cùng vị thế (B-050) ⇒ ETH 0.016 @1708.79 có **7 bản ghi**
     24–25/11, XRP 7.3 @0.9362 có 6, SOL 0.09 @71.82 có 5 ⇒ `n`/`PF`/`WR` bị pha loãng.
   - Vá: `journal.pending_keys()` (key = cặp + hướng + khối lượng + giá vào, khớp với `CLOSE`) ·
     `position_sync.adopt(..., unclosed_fn=...)` ⇒ vị thế **đã có OPEN chưa CLOSE** thì không ghi lại
     (`rep["journal_skip"]`; lỗi đọc journal ⇒ ghi như cũ) · `turbo_demo._open_keys()` cache theo
     `(path, mtime)`.
   - Dọn lịch sử: `tools/journal_fix.py --apply` thêm `void: true` (có backup, **không xoá**);
     `monitor_report.load_journal` bỏ qua bản ghi `void` ⇒ mọi báo cáo tự sạch.
   - 10 test chốt. Catalog **73 lớp / 299 test chốt**.
21. **B-074 — `reconcile` bỏ sót fill cũ ⇒ OPEN không bao giờ có CLOSE (26/11).**
   - Đo thật LIVE: `reconcile.py --days 30 --apply` báo `can ghi bu=0` nhưng `positions.py` vẫn còn
     1000BONK (19/10), MOG/1000CAT (20/11), AAVE (20–23/11) chưa có CLOSE.
   - Nguyên nhân kép: `fetch_fills()` **`break` ngay khi một cửa sổ 7 ngày trả rỗng** (fill cũ hơn bị
     bỏ; chỉ đọc được 48 fill) và `pair_episodes_to_opens()` đòi giá vào lệch ≤ 0,3% nên vị thế ADOPT
     giữa đời bị coi là "lệnh tay" (AAVE journal `97.02` vs fill `96.48` = 0,56%).
   - Vá: quét **đủ** mọi cửa sổ 7 ngày (chỉ dừng khi lỗi API) · mặc định chỉ hỏi fill cho **cặp còn
     OPEN chưa CLOSE** (`--all-symbols` để quét hết) · bước 2 `_loose_pair()`: cặp + hướng + qty ±2% +
     thời gian ±10 phút + giá vào lệch ≤ 3%, **đúng một** ứng viên ⇒ ghi bù `recon_src="exchange_loose"`.
   - Kết quả LIVE: ghi bù AAVE (entry 97,02 → exit 103,14, R −1,00).
   - Kèm `tools/journal_fix.py --void-stale`: OPEN cũ (> 1 ngày) **không còn vị thế trên sàn** và không
     ghi bù được ⇒ `void_reason=NO_FILL_EVIDENCE`; đọc vị thế lỗi (0 vị thế) ⇒ **bỏ qua** (không void).
   - 7 test chốt. Catalog **73 lớp / 299 test chốt**.
22. **B-075 — Giá vào của lệnh quản lý = giá KẾ HOẠCH, không phải giá KHỚP (27/11).**
   - Đo thật LIVE: `managed_state.json` giữ MOG `entry=0.07926` trong khi sàn báo `0.07963`
     (0,47%) — cùng qty 64.7 ⇒ 1R, mốc BE/partial và cột `r` trong journal đều lệch theo tỉ lệ đó.
   - Nguyên nhân: đường mở lệnh tạo `ManagedTrade`/`Position` bằng `lv["entry"]` (giá đóng nến tín hiệu)
     chứ không phải giá khớp trung bình của lệnh market; không chỗ nào sửa lại sau khi khớp.
   - Vá: `position_sync.fill_entry(order)` (`average` → `avgPrice` → `price`) · `turbo_demo` và
     `bot.Bot.open` dùng giá khớp cho `Position`/`ManagedTrade`/`journal OPEN` · `position_sync.sync_entry()`
     đồng bộ `mt.entry` khi state lệch > `ENTRY_RESYNC_PCT` (0,2%), **giữ** `initial_sl`/`init_qty`,
     đếm vào `rep["entry_fix"]` + log (không sửa state trong im lặng).
   - 11 test chốt. Catalog **74 lớp / 310 test chốt**.
23. **B-076 — Chặn `OPEN` lặp của ADOPT không hề chạy: `_open_keys` không tồn tại (27/11).**
   - Phát hiện khi rà lại đường dây B-073: `adopt_now` gọi `journal.rec_key(**kw) in _open_keys(cfg)`,
     nhưng **`_open_keys` không được định nghĩa ở bất kỳ đâu** và module `journal` còn **không được import**
     ⇒ mỗi lần gọi là `NameError`, bị `position_sync.adopt` nuốt (`except Exception: dup = False`)
     ⇒ B-073 **không có tác dụng trên bản thật**, adopt vẫn ghi `OPEN` lặp mỗi vòng.
   - Nguyên nhân phụ: `rec_key` so khớp **tuyệt đối** cả `qty` ⇒ vị thế đã partial (qty giảm) hoặc giá
     journal là giá kế hoạch (B-075) thì không bao giờ khớp ⇒ lại ghi `OPEN` lần 2.
   - Vá: `turbo_demo._pending_rows(cfg)` (cache theo `(path, mtime)`, tự làm mới khi bot ghi thêm) +
     `journal.pending_positions()` (cặp + hướng + giá vào, **bỏ qty**) + `journal.matches_pending()`
     (giá vào lệch ≤ `ADOPT_ENTRY_TOL_PCT` 0,5%; giá không đọc được ⇒ coi là khớp) · `import journal`
     ở cấp module · test gọi **thật** `_pending_rows()` nên hàm bị xoá/đổi tên sẽ đỏ ngay.
   - 11 test chốt. Catalog **75 lớp / 321 test chốt**.
24. **B-077 — `match_pairs` ghép `CLOSE` với `OPEN` KHÁC HƯỚNG trên cùng cặp (27/11).**
   - Đo thật LIVE 11:12: `live_guard` cảnh báo **22 OPEN chưa có CLOSE** trong khi
     `positions.py`/`journal_fix` báo **3** (đúng số vị thế đang mở).
   - Nguyên nhân: khoá ghép chỉ là **cặp** (`pending[pair]`) ⇒ một `CLOSE` SHORT "ăn" mất
     bản ghi `OPEN` LONG của cùng cặp (và ngược lại) ⇒ vị thế đã đóng bị coi là còn mở,
     cảnh báo sai mỗi lần chạy `live_guard`/`monitor_report`.
   - Vá: `monitor_report._match_key(rec)` = **(cặp, hướng)** cho cả hai phía; bản ghi cũ
     không có `direction` vẫn có đường lùi: OPEN không hướng ghép theo cặp, CLOSE không hướng cứu theo cặp; vẫn giữ FIFO và
     bất biến `open.ts <= close.ts`.
   - 4 test chốt. Catalog **77 lớp / 330 test chốt**.
25. **B-078 — `journal.pending_*` đếm THÔ `số OPEN - số CLOSE` ⇒ vị thế ĐANG MỞ bị coi là đã đóng (27/11).**
   - Đo thật LIVE 11:12: 3 `OPEN` được ghi lại đúng lúc vị thế vẫn mở (ETH `1705.46`,
     XRP `0.9621`, SOL `70.11`). Chạy lại `pending_positions` trên journal TRƯỚC 11:12: 71 dòng
     nhưng KHÔNG có dòng nào của 3 vị thế đó — bộ đếm thô theo cặp + hướng ra số ÂM vì
     lịch sử của cặp đó có nhiều CLOSE hơn OPEN (CLOSE ghi bù của `reconcile`, đóng tay,
     OPEN bị `void` ở B-073) ⇒ `matches_pending` trả False ⇒ `adopt` ghi `OPEN` lập mỗi lần restart.
   - Vá: `journal._unclosed_opens(opens, closes)` ghép TỪNG CẶP bản ghi (cặp + hướng + giá vào
     lệch ≤ `ADOPT_ENTRY_TOL_PCT` 0,5%, `open.ts <= close.ts`, lệch ≤ `CLOSE_MAX_LAG_SEC` 30 ngày);
     CLOSE thừa bị bỏ qua nên không kéo vị thế thật xuống · `pending_keys()` và
     `pending_positions()` đều đi qua hàm này.
   - 5 test chốt. Catalog **77 lớp / 330 test chốt**.
