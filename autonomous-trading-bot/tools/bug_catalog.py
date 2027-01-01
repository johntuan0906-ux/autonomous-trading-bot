"""Danh muc LOP LOI da tung xay ra + TEST chot lai (bug catalog).

    python tools/bug_catalog.py                 # bang tom tat
    python tools/bug_catalog.py --grep "hoi dong"   # tim lop loi theo trieu chung
    python tools/bug_catalog.py --kind im-lang # loc theo loai
    python tools/bug_catalog.py --code B-003    # chi tiet 1 lop
    python tools/bug_catalog.py --json
    python tools/bug_catalog.py --check         # XAC MINH moi test duoc dan CO THAT

Vi sao (19/10, REPO_IDEAS §15.3 — "verification: traceability"): repo co ~960 test nhung
**khong co ban do "lop loi -> test"**. Da gap that: sua mot lop loi roi ve sau vo tinh
xoa/doi ten test => **mat chot chan ma khong ai biet** (dung lop loi "im lang" cua du an).
`--check` doc `tests/` va bao test bi thieu => "moi lop loi phai co test chot" tro thanh
luat KIEM TRA DUOC bang may, khong phai loi nhac.

Quy uoc `tests`: `file.py` (ca file) hoac `file.py::Class::test` (chinh xac) hoac
`file.py::Class` (ca lop) — de khi doi ten 1 test le khong bao dong gia.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

#: (15/11, RESEARCH §1 muc 8 — "witness/manifest") Hash danh sach TEST CHOT de phat hien
#: test bi XOA/DOI TEN lang le (lop loi B-001/B-002: "sua mot lop loi roi ve sau vo tinh xoa
#: test ⇒ mat chot chan ma khong ai biet"). `--check` so manifest voi code; lech ⇒ bao loi.
#: Doi test CO CHU Y thi chay `--manifest` (ghi lai hash), khong duoc de `--check` do.
MANIFEST_PATH = ROOT / "golden" / "bug_manifest.json"


KINDS = {
    "im-lang": "That bai IM LANG (khong ai biet he thong da bo qua / quyet khac)",
    "rui-ro": "Lien quan TIEN / rui ro / bao ve vi the",
    "cau-hinh": "Cau hinh bi doc sai / thay doi khong co hieu luc",
    "van-hanh": "Van hanh: watcher, pause, restart, khoi phuc",
    "ai": "Hoi dong AI: phieu, provider, do tin cay",
    # (26/10) Lop moi: DU LIEU SAI (journal/log/so lieu) — nguy hiem hon loi code vi no
    # khong lam he thong dung, no lam MOI KET LUAN ve he thong thanh RAC (B-031: `r` trong
    # journal co ban ghi 793R) ⇒ nguoi van hanh "sua" theo so lieu sai.
    "du-lieu": "Du lieu SAI (journal/log/so lieu) ⇒ moi ket luan dua tren no deu rac",
}

# Moi muc: code (on dinh, dung de tham chieu trong CONTEXT.md), title, kind, symptom
# (cach NHAN RA), guard (cai gi dang chan bay gio), files, tests, seen (ngay gap that).
CLASSES = [
    {
        "code": "B-001", "kind": "im-lang", "seen": "12/10/2026",
        "title": "Phieu hoi dong bi NUOT (log_decision gap dict)",
        "symptom": "`--council-health` bao 0/0 du hoi dong da bo phieu; journal thieu ban ghi COUNCIL",
        "guard": "`log_decision` chiu ca dict lan Decision; council_health nhom theo MODEL that (khong theo `critic_agent`)",
        "files": ["agents.py", "tools/council_vote.py"],
        "tests": ["test_agent_authority.py::TestCouncilHealth::test_phieu_hoi_dong_nhom_theo_model_khong_theo_critic_agent",
                  "test_agents.py::TestMultiModelCouncil::test_chay_het_cac_model_va_bo_qua_model_treo"],
    },
    {
        "code": "B-002", "kind": "ai", "seen": "16/10/2026",
        "title": "Tier `lite` => 0 phieu khi model phu hop bi xep `hard`",
        "symptom": "Log `do kho 0.00 -> tier 'lite' (1 model)` + `hoi dong 1 model: 0A / 0V` ngay tren duong vao lenh",
        "guard": "`_council_models_by_tier()` loai model bi IGNORE TRUOC khi chon tier + mo rong dan khi <2 model; `AGENT_COUNCIL_SINGLE_BELOW=0`",
        "files": ["agents.py", ".env"],
        "tests": ["test_agents.py::TestMultiModelCouncil::test_tier_lite_khong_tra_ve_model_bi_ignore",
                  "test_agents.py::TestMultiModelCouncil::test_tier_lite_van_tra_du_model_khi_khong_co_ignore"],
    },
    {
        "code": "B-003", "kind": "cau-hinh", "seen": "15/10/2026",
        "title": "Danh sach SKIP khong khop TIEN TO => model da chet van duoc goi",
        "symptom": "Model trong danh sach `*_SKIP_MODELS` van xuat hien trong luot goi (cham, rac journal)",
        "guard": "`agents._apply_skip()` so khop CA 2 dang ten (co/khong tien to provider), ap cho ca 5 provider",
        "files": ["agents.py", ".env"],
        "tests": ["test_agents.py::TestMultiModelCouncil::test_liet_ke_model_bi_skip"],
    },
    {
        "code": "B-004", "kind": "im-lang", "seen": "15/10/2026",
        "title": "Model bi SKIP BIEN MAT im lang (khong vao `abstained`)",
        "symptom": "Thieu phieu nhung khong biet vi sao: `votes` rong + `abstained` cung rong",
        "guard": "`multi_model_council` tra them `skipped` (model -> ten bien SKIP) va gop vao `abstained`; `turbo_demo` ghi ro ly do vao journal",
        "files": ["agents.py", "turbo_demo.py"],
        "tests": ["test_agents.py::TestMultiModelCouncil::test_model_bi_danh_sach_skip_hien_dien_trong_abstained"],
    },
    {
        "code": "B-005", "kind": "cau-hinh", "seen": "15/10/2026",
        "title": "`.env` doc theo THU MUC MODULE (khong theo cwd) => tool nham instance dung sai key/mode",
        "symptom": "`-2015 Invalid API-key` khi nham `../atb-live`; snapshot LIVE ghi `testnet=true` => `live_guard` BO QUA moi chot chan",
        "guard": "`config.load_instance_env()` + bien `ATB_ENV_FILE` (dat TRUOC khi import, `override=True`); chan doan: `python tools/instance_env.py`",
        "files": ["config.py", "tools/instance_env.py", "state_sync.py"],
        "tests": ["test_ops_tools.py::TestEnvTheoInstance::test_load_instance_env_ghi_de_bien_cu",
                  "test_ops_tools.py::TestEnvTheoInstance::test_state_sync_duong_dan_theo_instance"],
    },
    {
        "code": "B-006", "kind": "van-hanh", "seen": "15/10/2026",
        "title": "`restart_when_flat` nham SAI instance (kill supervisor cua instance kia)",
        "symptom": "LIVE khong bao gio duoc ap cau hinh moi; nguy hon: kill nham instance dang co vi the mo",
        "guard": "`--target {testnet,live}` + `chdir` vao instance TRUOC khi doc `Settings()`; truyen `root` xuong moi ham con",
        "files": ["restart_when_flat.py"],
        "tests": ["test_ops_tools.py::TestRestartWhenFlatTarget::test_anh_xa_instance",
                  "test_ops_tools.py::TestRestartWhenFlatTarget::test_target_la_thi_thoat"],
    },
    {
        "code": "B-007", "kind": "rui-ro", "seen": "02/10/2026",
        "title": "Kill-switch trip OAN do lenh DUST (lo khong dang ke)",
        "symptom": "Trip voi `5 consecutive losses` nhung tong lo < 1 USDT (1 lenh pnl = -0.0011)",
        "guard": "`MIN_LOSS_USDT` (mac dinh 0.5): lo nho hon nguong la TRUNG TINH, khong tinh vao chuoi thua",
        "files": ["risk.py"],
        "tests": ["test_p0_safety.py::TestKillSwitchLoNho::test_lo_that_van_tinh_va_trip_dung_lan_thu_5"],
    },
    {
        "code": "B-008", "kind": "van-hanh", "seen": "18/10/2026",
        "title": "Kill-switch KHONG tu xoa => instance ket pause VO THOI HAN",
        "symptom": "TESTNET `tripped:true` tu 15/10, round van chay `monitor_only_end`, luot goi LLM cuoi cung 15/10 (3.6 ngay khong hoc duoc gi)",
        "guard": "Co y KHONG tu xoa (`risk.note_equity`) — phai `risk.py --reset`; do la diem chan an toan, nen phai CO NGUOI/TIEN TRINH NHAC (xem `tools/ops_queue.py`)",
        "files": ["risk.py"],
        "tests": ["test_p0_safety.py::TestRiskStateSongSotRestart::test_sang_ngay_moi_KHONG_tu_mo_lai_kill_switch",
                  "test_risk_mode.py::TestNoteEquityMode::test_doi_che_do_khong_tu_xoa_tripped"],
    },
    {
        "code": "B-009", "kind": "van-hanh", "seen": "19/10/2026",
        "title": "Cong tam dung vao lenh KHONG co han => 'tam dung roi quen mo lai'",
        "symptom": "`logs/entries_pause.json` `paused:true` tu nhieu ngay; bot khong mo lenh moi ma khong ai biet",
        "guard": "`entries_gate.pause(..., hours=N)` ghi `until`; qua han TU MO LAI + ghi vet `by` (provenance)",
        "files": ["entries_gate.py", "restart_when_flat.py"],
        "tests": ["test_ops_tools.py::TestEntriesGateExpiry::test_het_han_thi_tu_mo_lai",
                  "test_ops_tools.py::TestEntriesGateExpiry::test_until_hong_thi_van_tam_dung",
                  "test_ops_tools.py::TestRestartWhenFlatPause::test_pause_truoc_khi_restart"],
    },
    {
        "code": "B-010", "kind": "ai", "seen": "18/10/2026",
        "title": "`402 Payment Required` => hoi dong IM LANG (va co the tu hoi sau vai gio)",
        "symptom": "Moi model tra 402; `--council-health` chi thay `treo`; probe lai thay 7/8 model OK",
        "guard": "Chot chan provider theo thoi han (`AGENT_PROVIDER_BILLING_PAUSE_SEC`, mac dinh 12h) + bao nguoi van hanh; gap 402 thi LUON `python tools/provider_probe.py` lai truoc khi ket luan het tien",
        "files": ["agents.py", "tools/provider_probe.py"],
        "tests": ["test_agents.py::TestProviderLoiThanhToan::test_loi_thuong_van_pause_ngan",
                  "test_agents.py::TestProviderPause::test_pause_het_han_tu_mo_lai"],
    },
    {
        "code": "B-011", "kind": "ai", "seen": "18/10/2026",
        "title": "Probe 'OK' KHONG co nghia la BO DUOC PHIEU (muse-spark)",
        "symptom": "`council_vote` liet ke 6 model nhung chi 5 phieu; model tra JSON hop le khi hoi rieng van vao `abstained` (3/3 lan)",
        "guard": "`council_vote` in ro `KHONG TRA VE PHIEU (n)`; nguyen tac: danh sach liet ke = so model THUC SU bo phieu",
        "files": ["tools/council_vote.py", ".env"],
        "tests": ["test_ops_tools.py::TestCouncilVoteReport::test_model_khong_tra_phieu_duoc_bao_ro"],
    },
    {
        "code": "B-012", "kind": "rui-ro", "seen": "15/10/2026",
        "title": "Lenh CLOSE khong co OPEN (DUST) sinh to hop GIA `? | ? | ? | ?`",
        "symptom": "`LESSONS.md` co muc n=84 avgR=+0.383 trong 'NEN UU TIEN' — tin hieu khong co that",
        "guard": "`load_closed(unpaired='mark')` gan `origin='no_open'`; `bucket_stats` loai cac lenh nay khoi thong ke",
        "files": ["lessons.py"],
        "tests": ["test_lessons.py::TestLoadClosed::test_close_khong_co_open_van_dem_duoc"],
    },
    {
        "code": "B-013", "kind": "rui-ro", "seen": "12/10/2026",
        "title": "Lenh STOP/TP treo CU khong bi huy => nhieu lenh bao ve chong nhau, co the dong nham vi the MOI",
        "symptom": "`orders_audit` thay nhieu hon 2x so vi the; vi the moi bi dong ngay sau khi mo",
        "guard": "`cancel_symbol_orders()` TRUOC khi arm; dong lenh cung don lenh treo; partial re-arm theo qty con lai",
        "files": ["exchange.py", "turbo_demo.py", "tools/orders_audit.py"],
        "tests": ["test_p0_safety.py::TestBotSafety::test_close_don_sach_lenh_treo",
                  "test_p0_safety.py::TestBotSafety::test_partial_arm_lai_sl_tp_theo_qty_con_lai"],
    },
    {
        "code": "B-014", "kind": "rui-ro", "seen": "12/10/2026",
        "title": "Loi mang SAU khi lenh da khop => tuong that bai roi MO TRUNG",
        "symptom": "2 vi the cung cap; `managed_state` lech so voi san",
        "guard": "Ghi so TRUOC khi arm + doi chieu lai san khi loi mang (khong mo lai khi da khop)",
        "files": ["turbo_demo.py", "position_sync.py"],
        "tests": ["test_p0_safety.py::TestBotSafety::test_loi_mang_ma_lenh_DA_khop_thi_ghi_nhan_khong_mo_trung"],
    },
    {
        "code": "B-015", "kind": "rui-ro", "seen": "12/10/2026",
        "title": "Vi the do NGUOI khac mo tren LIVE bi bot 'nhan nuoi' (tu dat SL/TP, tu dong)",
        "symptom": "Vi the khong do bot mo bi dong/chot loi ngoai y muon",
        "guard": "`ADOPT_SKIP_SYMBOLS` (nhan ca `BTW` lan `BTW/USDT:USDT`): bo qua hoan toan; doc qty loi thi GIU vi the (khong xoa mu)",
        "files": ["position_sync.py", ".env"],
        "tests": ["test_p0_safety.py::TestDonViTheMa::test_khong_doc_duoc_qty_thi_GIU_vi_the",
                  "test_p0_safety.py::TestDonViTheMa::test_san_xac_nhan_qty_0_thi_xoa_khoi_portfolio"],
    },
    {
        "code": "B-016", "kind": "rui-ro", "seen": "12/10/2026",
        "title": "Tran risk danh muc / DD tinh tren BALANCE hardcode => tran 2% khong dung nghia 2% tai khoan",
        "symptom": "4 vi the x 1% = 4% > `MAX_DAILY_LOSS_PCT` 2%; DD bao sai so voi equity that",
        "guard": "`MAX_TOTAL_RISK_PCT` (theo moc 1R) + `risk.note_equity` lay EQUITY THAT dau ngay lam moc DD",
        "files": ["risk.py", "portfolio.py"],
        "tests": ["test_p0_safety.py::TestRiskDanhMuc::test_can_add_risk_chan_khi_vuot_tran",
                  "test_p0_safety.py::TestBotSafety::test_equity_tach_khoi_balance_tran_size",
                  "test_p0_safety.py::TestRiskStateSongSotRestart::test_dd_tinh_tren_equity_that_khong_phai_balance_hardcode"],
    },
    {
        "code": "B-017", "kind": "ai", "seen": "15/10/2026",
        "title": "Phieu HAU KIEM lam nhieu bang diem model (thien lech nhin truoc)",
        "symptom": "Bang diem co dong cua model `review` (bo phieu SAU khi lenh dong) => +0.044 gia",
        "guard": "`council_evals.is_pre_trade()` loai `status=CLOSED/REVIEW` + vai `review/review_agent` khoi `pair_cases()`",
        "files": ["council_evals.py", "tools/council_eval.py"],
        "tests": ["test_council_evals.py::TestPairCases::test_bo_phieu_hau_kiem_khoi_bang_diem"],
    },
    {
        "code": "B-018", "kind": "ai", "seen": "19/10/2026",
        "title": "Hoa phieu hoi dong bi hieu nham la 'da dong thuan'",
        "symptom": "2 ALLOW / 2 VETO => khong ai biet phai lam gi; de bi doc thanh 'hoi dong dong y'",
        "guard": "`_tally` tra `NO_OPINION` khi bang phieu; `council_vote` in `hoa/khong du phieu`; hoa => GIU NGUYEN trang thai (fail-safe)",
        "files": ["agents.py", "tools/council_vote.py"],
        "tests": ["test_agents.py::TestMultiModelCouncil::test_hoa_phieu_thi_no_opinion_khong_chan_lenh"],
    },
    {
        "code": "B-019", "kind": "im-lang", "seen": "19/10/2026",
        "title": "Thay doi `.env` KHONG co hieu luc voi tien trinh DANG chay",
        "symptom": "`.env` ghi tran 1.0% nhung log van `> 2.00% (MAX_TOTAL_RISK_PCT)`",
        "guard": "Ap bang watcher `restart_when_flat.py` (restart khi HET vi the, khong cat ngang lenh) + ghi vet vao CONTEXT.md; kiem chung `Settings()` bang `ATB_ENV_FILE`",
        "files": ["restart_when_flat.py", "config.py"],
        "tests": ["test_ops_tools.py::TestRestartWhenFlatPause::test_pause_ghi_dung_file_instance"],
    },
    {
        "code": "B-020", "kind": "van-hanh", "seen": "19/10/2026",
        "title": "Cong cu khong TU MO TA duoc => agent/nguoi phai doc code moi biet no lam gi",
        "symptom": "Tool chay duoc nhung khong biet muc dich, tham so, co test hay khong",
        "guard": "`tools/capabilities.py` (manifest: ten, muc dich, test) + `--check` bao tool thieu docstring / khong co test",
        "files": ["tools/capabilities.py"],
        "tests": ["test_ops_tools.py::TestCapabilities::test_quet_duoc_tool_va_muc_dich",
                  "test_ops_tools.py::TestCapabilities::test_check_phat_hien_tool_thieu_docstring"],
    },
    {
        "code": "B-021", "kind": "im-lang", "seen": "19/10/2026",
        "title": "TIEN TRINH TEST ghi de STATE cua instance THAT (nhip tim ma)",
        "symptom": "`logs/heartbeat.json` = `{\"pid\": 28000, \"round\": 2, \"phase\": \"monitor_only\"}` nhung pid 28000 KHONG ton tai; chay suite xong `ops.py`/`STATE.md`/`deadman` doc phai so lieu MA",
        "guard": "`turbo_demo.heartbeat(path=None)` nhan `path`/`ATB_HEARTBEAT_PATH`; dang chay duoi test runner (`__main__.__file__` chua `unittest`/`pytest`) thi TU DONG ghi vao file tam — khong bao gio cham state that",
        "files": ["turbo_demo.py", "tests/test_p0_safety.py"],
        "tests": ["test_p0_safety.py::TestHeartbeatKhongGhiStateThat::test_duoi_test_runner_thi_tu_dong_ghi_file_tam",
                  "test_p0_safety.py::TestHeartbeatKhongGhiStateThat::test_chi_dinh_path_thi_ghi_dung_do",
                  "test_p0_safety.py::TestMonitorOnly::test_kill_cleared_doc_state"],
    },
    {
        "code": "B-022", "kind": "cau-hinh", "seen": "19/10/2026",
        "title": "`MAX_POSITIONS` la \"chot gia\" tren LIVE: `turbo_demo` bo qua VO DIEU KIEN",
        "symptom": "`.env` dat `MAX_POSITIONS=1` nhung LIVE co **8** vi the, TESTNET **14** vi the (do that 19/10 15:03); nguoi van hanh + hoi dong tuong da gioi han concurrency 1",
        "guard": "`turbo_demo.max_positions_block()` chan som tren LIVE (`SKIP_MAX_POS`); mac dinh `TURBO_BYPASS_MAX_POSITIONS` = DEMO-moi-bo-qua (`config._default_turbo_bypass`); thu pham chan that su con lai la `MAX_TOTAL_RISK_PCT` + kill-switch",
        "files": ["turbo_demo.py", "config.py", "run_forever.py"],
        "tests": ["test_turbo_gate.py::TestMaxPositionsBlock::test_live_het_slot_thi_chan",
                  "test_turbo_gate.py::TestMaxPositionsBlock::test_demo_thi_bo_qua",
                  "test_turbo_gate.py::TestMaxPositionsBlock::test_thieu_thuoc_tinh_thi_ton_trong_gioi_han",
                  "test_turbo_gate.py::TestMacDinhTheoCheDo::test_live_mac_dinh_ton_trong",
                  "test_turbo_gate.py::TestMacDinhTheoCheDo::test_demo_mac_dinh_bo_qua"],
    },
    {
        "code": "B-023", "kind": "rui-ro", "seen": "20/10/2026",
        "title": "`-2022 ReduceOnly Order is rejected`: san tu choi `reduceOnly` cho lenh MARKET",
        "symptom": "`close X failed: ... -2022` + `monitor X failed: ... -2022` hang chuc lan/ngay (**157 lan** ngay 20/10) ⇒ `kill.register_error()` ⇒ **kill-switch TRIP OAN** ('7 consecutive API errors', 09:06 20/10); `_flatten` sau do dong 16 vi the ma **KHONG dong duoc vi the nao** ⇒ so sach SACH trong khi san van giu du 16 vi the (vi the mo coi — chi con bao ve da arm truoc do)",
        "guard": "`exchange.close_position`: gap `-2022` ⇒ doc lai vi the THAT **cua DUNG PHIA** (`position_qty(..., direction=...)` — HEDGE co 2 dong LONG/SHORT cung symbol); qty=0 ⇒ `already_closed` (coi nhu DA DONG); con vi the ⇒ `_close_exact()` gui lai MARKET **KHONG `reduceOnly`** voi `qty = min(qty_san, qty_yeu_cau)`. DO THAT (demo, 20/10): `reduceOnly=True` MARKET bi tu choi VO DIEU KIEN (qty=1 tren vi the 31 hop dong VAN bi tu choi); `closePosition=true` cung khong dung duoc cho MARKET (`-4136 Target strategy invalid for orderType MARKET`); chi lenh khong reduceOnly + qty dung vi the moi FILLED. Sau khi dong: DOC LAI ⇒ bao `left_over`/`flipped`; khong doc duoc ⇒ `verify_failed`. Memo `_ro_market_rejected` (khong ton 1 request chac chan that bai moi lan dong)",
        "files": ["exchange.py", "bot.py", "position_sync.py", "tools/ops.py"],
        "tests": ["test_exchange_hedge.py::TestCloseDaDong2022",
                  "test_p0_safety.py::TestBotSafety::test_close_2022_coi_nhu_da_dong_va_van_don_lenh_treo",
                  "test_p0_safety.py::TestBotSafety::test_partial_gap_2022_thi_ghi_CLOSE_nhu_SL_va_khong_trip_kill_switch",
                  "test_p0_safety.py::TestBotSafety::test_close_dong_lai_bang_qty_that_thi_khong_bao_loi",
                  "test_p0_safety.py::TestBotSafety::test_close_vi_the_LAT_CHIEU_thi_bao_DONG_nhung_khong_crash",
                  "test_p0_safety.py::TestDonViTheMa::test_doc_qty_theo_DUNG_PHIA_cua_vi_the"],
    },
    {
        "code": "B-024", "kind": "im-lang", "seen": "20/10/2026",
        "title": "Vi the bui KHONG THE dong: lap lai nghi thuc that bai MOI VONG, mai mai",
        "symptom": "`ERROR DUST BANK/USDT:USDT qty=1: san TU CHOI dong (notional qua nho) -> GIU LAI vi the` moi ~4 phut (do that 20/10: vi the **1 hop dong = 0.026 USDT** trong khi san yeu cau toi thieu **5 USDT** ⇒ khong lenh MARKET/LIMIT nao dong duoc); moi vong con ghi 1 dong **CLOSE GIA** vao journal (lam sai WR/PF) + arm lai SL/TP (ton han ngach stop-order)",
        "guard": "`bot._dust_give_up()`: dem so lan that bai (`dust_fail`, `DUST_MAX_FAILS=3`) ⇒ ghi symbol vao `logs/dust_skip.json` + bo khoi so sach + bao **1 lan**; `position_sync.adopt` bo qua symbol trong file do (khong keo lai moi vong/restart). Muon theo doi lai: xoa symbol khoi file",
        "files": ["bot.py", "position_sync.py"],
        "tests": ["test_p0_safety.py::TestViTheBuiChet::test_that_bai_lap_lai_thi_bo_quan_ly_va_ghi_file",
                  "test_p0_safety.py::TestViTheBuiChet::test_dong_duoc_thi_khong_ghi_gi_va_xoa_bo_dem",
                  "test_p0_safety.py::TestViTheBuiChet::test_adopt_bo_qua_symbol_da_bo_quan_ly"],
    },
    {
        "code": "B-025", "kind": "im-lang", "seen": "21/10/2026",
        "title": "File trang thai ghi KHONG nguyen tu — mat dien giua luc ghi la file bi cat ngang",
        "symptom": "`.env` (chua KEY API), `logs/entries_pause.json`, `logs/state.json`, `logs/deadman.json`, artifact quyet dinh deu ghi bang `Path.write_text()` tran: mat dien/kill giua luc ghi ⇒ file hong. Voi `.env` thi bot **khong khoi dong duoc**; voi `state.json` thi supervisor/deadman doc ra `{}` ⇒ tuong bot chet ⇒ restart loop; artifact hong = mat vet quyet dinh",
        "guard": "`atomic.py`: ghi file tam CUNG THU MUC -> `flush` + `os.fsync` (xuong dia TRUOC khi doi ten) -> `os.replace` co retry `PermissionError` (Windows: AV/indexer giu handle). Loi ⇒ **file cu giu nguyen**, file tam duoc don. Ap cho `entries_gate`, `state_sync.go_live`, `run_forever` (nhip tim + lock), `tools/deadman`, `tools/ops_artifact`, `tools/ops_queue`",
        "files": ["atomic.py", "entries_gate.py", "state_sync.py", "run_forever.py",
                  "tools/deadman.py", "tools/ops_artifact.py", "tools/ops_queue.py"],
        "tests": ["test_atomic_write.py::TestWriteTextAtomic::test_loi_khi_replace_thi_giu_nguyen_file_cu",
                  "test_atomic_write.py::TestWriteTextAtomic::test_retry_khi_bi_khoa_tam_thoi",
                  "test_atomic_write.py::TestWriteTextAtomic::test_file_tam_nam_cung_thu_muc",
                  "test_atomic_write.py::TestWriteJsonAtomic::test_roundtrip_giu_chu_viet_va_indent"],
    },
    {
        "code": "B-026", "kind": "im-lang", "seen": "21/10/2026",
        "title": "`entries_pause.json` hong ⇒ bot TU MO LAI vao lenh (fail-open) trong khi nguoi van hanh tuong dang tam dung",
        "symptom": "`entries_gate.read()` tra `{}` cho MOI loi (ke ca JSON hong) ⇒ `paused()` = False. File bi cat ngang (B-025), sua tay, hoac o dia loi ⇒ **cong tam dung bien mat trong im lang**, bot vao lenh moi. Chinh docstring module ghi 'file hong => VAN tam dung' nhung code lam nguoc lai",
        "guard": "`entries_gate.read()` phan biet: khong co file ⇒ `{}` (khong tam dung); co file nhung JSON hong ⇒ **FAIL-SAFE**: tra ban ghi `paused=True`, `corrupt=True`, `until = mtime + CORRUPT_GRACE_H (6h)` ⇒ `paused()` bao dang tam dung; qua 6h tu goi `resume()` ghi lai file hop le (khong khoa vinh vien)",
        "files": ["entries_gate.py"],
        "tests": ["test_ops_safety.py::TestEntriesGate::test_file_hong_thi_tam_dung_an_toan",
                  "test_ops_safety.py::TestEntriesGate::test_file_hong_tu_het_han_sau_grace",
                  "test_ops_tools.py::TestEntriesGateExpiry::test_file_hong_thi_tam_dung_an_toan"],
    },
    {
        "code": "B-027", "kind": "im-lang", "seen": "21/10/2026",
        "title": "Daemon hoi dong cham tran ⇒ MAT NHIP TIM (im lang) + dem sai luot da hoi",
        "symptom": "Daemon chay 15 phut/lan o che do live: moi lan **khong co chu de** van bi tinh 1 luot ⇒ het tran 12 luot sau ~3 gio; `cycles_blocked`/`budget_blocked` **return TRUOC khi ghi** `logs/council_heartbeat.json` ⇒ `--status` bao 'KHONG CO NHIP' (do that 21/10: nhip cu **4,6 gio**) du daemon hoan toan khoe. Cham tran la chuyen binh thuong, nhung bi bao nhu da chet = dung lop loi 'im lang'",
        "guard": "`run_cycle` dem luot CHI khi THUC SU hoi hoi dong (`live and topics`); `_beat()` ghi nhip tim o **MOI duong thoat** (locked / cycles_blocked / budget_blocked / binh thuong) kem co `blocked` + `reason` de phan biet 'bi chan' voi 'da chet'",
        "files": ["tools/council_daemon.py"],
        "tests": ["test_council_daemon.py::TestNhipTimVaTran::test_khong_co_chu_de_thi_khong_tinh_chu_ky",
                  "test_council_daemon.py::TestNhipTimVaTran::test_cham_tran_van_ghi_nhip_tim",
                  "test_council_daemon.py::TestNhipTimVaTran::test_cham_tran_chi_phi_van_ghi_nhip_tim"],
    },
    {
        "code": "B-028", "kind": "im-lang", "seen": "22/10/2026",
        "title": "Van de tien trinh/an toan chi duoc IN ra (khong vao hang doi) + do phu bao ve KHONG AI KIEM",
        "symptom": "`watch_regress --check` phat hien kill-switch TRIPPED / supervisor chet / nhip tim cu nhung chi `print` roi `return 1`: khong co cau hoi nao vao `ops_queue` ⇒ nguoi van hanh khong bao gio duoc hoi (dung lop loi 'im lang'). Kem theo: khong co gi dinh ky kiem 'moi vi the co du 1 SL + 1 TP' ⇒ lenh bao ve TRUNG tich tu den khi cham tran stop-order (`-4045`) moi biet (do that 22/10 LIVE: BICO co **4** lenh bao ve = 2 cap TRUNG). Cong cu `orders_audit` bao 'KHONG co SL/TP' cho ca vi the BUI da ghi `dust_skip.json` ⇒ vua bao dong gia vua CHE MAT vi the TRAN that",
        "guard": "`watch_regress.notify()` day ca `problems` vao `ops_queue` theo LOAI van de (`problem_kind`: kill/naked/dupes/supervisor/child/heartbeat/council) ⇒ bao lai moi 1h khi van con loi (khong spam, khong tat); `refresh_orders()` + `--orders` (task `ATB-WatchRegress` moi 10 phut) ghi `logs/orders_snapshot.json` va bat vi the TRAN / cap lenh TRUNG; `orders_audit.load_dust()` tach BUI (khong the dat SL/TP) khoi TRAN va ket luan rieng cho TRAN; `ops.py` + `harness_audit --with-exchange` hien thi/canh bao TRUNG/TRAN",
        "files": ["tools/watch_regress.py", "tools/orders_audit.py", "tools/ops.py",
                  "tools/harness_audit.py"],
        "tests": ["test_watch_regress.py::TestBaoVeTrenSan::test_notify_day_van_de_tien_trinh_vao_hang_doi",
                  "test_watch_regress.py::TestBaoVeTrenSan::test_health_bat_vi_the_tran_va_lenh_bao_ve_trung",
                  "test_watch_regress.py::TestBaoVeTrenSan::test_problem_kind_on_dinh_khi_SO_thay_doi",
                  "test_watch_regress.py::TestBaoVeTrenSan::test_refresh_orders_tra_naked_va_dupes_va_ghi_snapshot",
                  "test_orders_audit.py::TestViTheBuiVaTran::test_vi_the_tran_thi_ket_luan_rieng",
                  "test_orders_audit.py::TestViTheBuiVaTran::test_bui_khong_bao_dong_gia"],
    },
    {
        "code": "B-029", "kind": "im-lang", "seen": "26/10/2026",
        "title": "Hang doi van hanh ghi theo cwd ⇒ Task Scheduler (cwd=System32) lam canh bao BIEN MAT trong thinh lang",
        "symptom": "`tools/ops_queue.py` dung duong dan TUONG DOI (`logs/ops_questions.json`) ⇒ phu thuoc cwd. Task `ATB-WatchRegress` khong dat `<WorkingDirectory>` ⇒ cwd = `C:\\Windows\\System32`; Windows CO SAN `System32\\logs` nhung **khong ghi duoc** (`PermissionError` — do that) ⇒ `_write_list` tra False TRONG THINH LANG. Do that 24/10 12:00: `logs/regress_watch.log` co dong `VAN DE naked @ LIVE: 1 vi the TRAN (khong SL/TP): 1000CAT/USDT:USDT` nhung hang doi TRONG ⇒ khong ai duoc hoi",
        "guard": "`ops_queue._instance_base()`: chi coi cwd la instance khi co `logs/` VA **dau hieu bot** (`turbo_demo.py`/`config.py`/`bot.py`), khong thi dung `ROOT`; `_write_list` tu `mkdir` thu muc dich + bao loi ra **stderr** (khong im lang); `watch_regress.notify()` dinh kem `open_path` theo TUNG instance (LIVE -> `atb-live/logs/ops_questions.json`) va ghi vet `KHONG GHI DUOC HANG DOI` vao `regress_watch.log` khi that bai",
        "files": ["tools/ops_queue.py", "tools/watch_regress.py"],
        "tests": ["test_ops_tools.py::TestOpsQueue::test_cwd_khac_thi_dung_thu_muc_repo",
                  "test_ops_tools.py::TestOpsQueue::test_ghi_loi_thi_bao_ra_stderr",
                  "test_watch_regress.py::TestBaoVeTrenSan::test_notify_dinh_kem_DUONG_DAN_hang_doi_cua_instance",
                  "test_watch_regress.py::TestBaoVeTrenSan::test_notify_ghi_vet_khi_KHONG_ghi_duoc_hang_doi"],
    },
    {
        "code": "B-030", "kind": "im-lang", "seen": "26/10/2026",
        "title": "Mo lenh THANH CONG bi dem la 'loi' ⇒ ops bao 'CAN XEM' gia (bao dong gia lam nguoi van hanh quen bao dong that)",
        "symptom": "`tools/ops.py` de `\"OPENED\"` trong `COUNT_PATTERNS` — do la STATUS cua lenh mo THANH CONG (`{'status': 'OPENED'}` trong dong tong ket vong) ⇒ moi lan mo lenh, `errors_win` co `OPENED: 1` ⇒ ops ket luan **'CAN XEM: TESTNET'** du he thong hoan toan khoe (do that 26/10 13:52, ngay sau khi doi hinh hoc: TESTNET round 2 co 1 lenh OPENED ⇒ bao dong gia). Cung lop loi voi `LIVE INTERLOCK OK` da sua truoc do",
        "guard": "Bo `\"OPENED\"` khoi `COUNT_PATTERNS`; tach `ops.count_errors(lines)` de test duoc; loi mo lenh THAT co mau rieng (`ORDER_FAILED`/`ERROR`/`REJECTED`) VAN duoc dem",
        "files": ["tools/ops.py"],
        "tests": ["test_ops_tools.py::TestDemLoiBaoDongGia::test_OPENED_khong_bi_dem_la_loi",
                  "test_ops_tools.py::TestDemLoiBaoDongGia::test_loi_that_van_bi_dem",
                  "test_ops_tools.py::TestDemLoiBaoDongGia::test_mau_OPENED_da_bi_bo_khoi_danh_sach"],
    },
    {
        "code": "B-031", "kind": "du-lieu", "seen": "26/10/2026",
        "title": "Truong `r` trong journal SAI (co ban ghi r=793 va r=+196 cho lenh LO) ⇒ moi thong ke dung `r` la RAC",
        "symptom": "Do that 26/10 tren `logs/journal.jsonl` TESTNET (3342 ban ghi CLOSE): max `r`=793.07, 319 ban ghi `r`>5, min `r`=-14.84, trung vi `r`=+0.076 (vo ly voi WR 43%). Vi du cu the: DASH entry 49.32 -> exit 48.84 (LENH LO) nhung ghi `r`=+196.36; BNB entry 727.33 -> exit 730.04 ghi `r`=793.07; 315 ban ghi FLATTEN co |r|>5. Nghia la **moi ket luan dua tren `r`/`avgR`/`PF` doc tu journal deu vo nghia** — ke ca \"do luong hinh hoc moi tot hay xau\": suyt nua thi `tools/review_due.py` da bao \"nen avgR=+1.521 PF=5.89\" (do la RAC). Nguon goc trong `trade_mgmt.r_multiple` (co chan `dist<=0` ⇒ 0.0) CHUA xac dinh — nghi `initial_sl` bi dat sat entry khi `position_sync.adopt` vi the; dang theo doi, KHONG ket luan khi chua do duoc. **ANH HUONG DO THAT (do 26/10)**: `STATE.md` bao **PF(R)=5.345** — chinh la PF tinh tu truong `r` (da kiem chung: pos/neg cua `r` = 5.345) — trong khi **PF(R) THAT** (937 lenh ghep duoc, R tinh tu gia) chi **1.013**, avgR=+0.004, WR=53% ⇒ bot dang **hoa von**, KHONG phai \"lai khung\"; cac cong dung `pf_r` doc tu journal (`state_sync.py` -> STATE.md, `live_ready.py` PF(R)>=1.2, `live_guard.py` PF>=1.2) vi vay **dang cham bang so RAC**",
        "guard": "`tools/review_due.pair_trades()` ghep OPEN->CLOSE theo (pair, direction) va tinh **R THAT tu gia**: `r = (exit-entry)/|entry-sl|` (± theo chieu); loai ban ghi ngoai dai hop ly `R_BAND=(-1.6, 5.0)` va DEM `n_dropped` de minh bach; `rr` cung tinh tu gia (khong tin truong `rr` san co)",
        "files": ["trade_mgmt.py", "bot.py", "monitor_report.py", "lessons.py",
                  "strategy.py", "tools/review_due.py"],
        "tests": ["test_review_due.py::TestPairTrades::test_rr_tinh_tu_gia_khong_tin_truong_rr",
                  "test_review_due.py::TestPairTrades::test_bo_R_ngoai_dai_hop_ly",
                  "test_review_due.py::TestRun::test_ban_ghi_rac_bi_loai_truoc_khi_tinh"],
        "guard2": ("Da va GOC (28/10): `trade_mgmt.risk_distance_ok/r_multiple/trade_result` tra `r_valid=False` + R=0 khi khoang cach 1R khong hop le; `bot.py` ghi `r_valid` vao MOI duong dong; `monitor_report._r_ok` + `lessons.R_BAND` + `strategy.R_BAND` LOAI R rac khoi pf_r/e_r/sum_r; dung lai `logs/strategy_stats.json` 2 instance (backup .bak-b031)"),
        "tests2": ["test_trade_mgmt.py::TestChanRRacB031::test_r_multiple_khong_no_khi_sl_sat_entry",
                   "test_trade_mgmt.py::TestChanRRacB031::test_manage_khong_kich_hoat_partial_khi_R_rac",
                   "test_monitor_report.py::TestLocRRacB031::test_r_ngoai_dai_bi_loai",
                   "test_lessons.py::TestRRacKhongCongVaoSumR::test_r_ngoai_dai_bi_bo_qua_nhung_giu_n"],
    },
    {
        "code": "B-032", "kind": "du-lieu", "seen": "28/10/2026",
        "title": "Nhan `won` cho learner SAI (lenh LAI bi danh dau THUA) ⇒ learner lech MOT CHIEU ve phia bi quan ⇒ BLOCKED_LEARN chan gan het setup",
        "symptom": "Do that 28/10 tren journal: TESTNET **220/1717 lenh co PnL>0 (13%) bi danh dau THUA** (FLATTEN=189, DUST=28, CLOSE=3) va **0 chieu nguoc lai**; LIVE 71/436 (16%). Nhan cu `won = reason in (TP,TRAIL) or (BE and partial) or (partial and pnl>0)` ⇒ moi lenh dong do FLATTEN/DUST/CLOSE du CO LAI van bi tinh la THUA ⇒ learner (logistic online, hoc tu `won`) hoc lech mot chieu ve phia bi quan ⇒ `edge` am ⇒ turbo_demo chan `BLOCKED_LEARN` (~349 luot trong 500 dong log TESTNET, ly do \"learner edge -0.80\") ⇒ bot dung yen DU DA go STRATEGY_BLOCK",
        "guard": "`learner.money_label(pnl)` = **su that TIEN** (`pnl > 0`); `turbo_demo` dung nhan nay khi goi `_learner.update`; `logs/learner.json` duoc DUNG LAI bang replay journal theo thu tu thoi gian voi nhan tien (backup `.bak-b032`) ⇒ TESTNET 913 lan hoc (63% WIN theo tien), LIVE 560 (67%)",
        "files": ["learner.py", "turbo_demo.py"],
        "tests": ["test_learner_label.py::TestNhanTheoTienB032::test_lenh_lai_do_FLATTEN_van_la_WIN",
                  "test_learner_label.py::TestNhanTheoTienB032::test_hoc_tu_nhan_tien_thi_khong_lech_mot_chieu"],
    },
    {
        "code": "B-033", "kind": "ai", "seen": "28/10/2026",
        "title": "Learner chan OAN vi KHONG kiem dinh calibration (SGD online lech) ⇒ bot dung yen du moi cong khac da mo",
        "symptom": "Do that 28/10 (200 lenh ghep cap gan nhat): TESTNET **WIN thuc te 58% nhung learner du doan p = 23%** (edge -0.53, `b` = -0.479) ⇒ chan 64% setup ⇒ ~349 luot `BLOCKED_LEARN`/500 dong log; LIVE 60% vs 48% (chan 13%). Learner MOI (chua hoc) cho edge +0.33 tren CUNG bo feats ⇒ loi nam o TRONG SO da hoc. `update()` la SGD logistic DUNG cong thuc nhung chay ONLINE tren chuoi KHONG DUNG ⇒ trong so cuoi bi chi phoi boi ~100 lenh gan nhat ⇒ lech calibration (model dung de chan tien that ma khong ai kiem dinh)",
        "guard": "`tools/learner_refit.py`: fit logistic chinh quy (L2) tren train 80% cu nhat + KIEM DINH holdout 20% moi nhat (log-loss vs base-rate); LUOI AN TOAN: khong thang base-rate ⇒ ghi learner TRUNG TINH (w=0, b=logit(base_rate)) ⇒ khong bao gio chan; bao cao mo ta DUNG model se ghi; backup .bak-refit. Ket qua that: TESTNET THANG (0.6885 < 0.6940) ⇒ chan 0%; LIVE khong thang ⇒ TRUNG TINH ⇒ chan 0%",
        "files": ["tools/learner_refit.py", "learner.py"],
        "tests": ["test_learner_refit.py::TestFitVaKiemDinh::test_khong_tin_hieu_thi_TRUNG_TINH_va_khong_chan",
                  "test_learner_refit.py::TestFitVaKiemDinh::test_co_tin_hieu_thi_KHONG_trung_tinh",
                  "test_learner_refit.py::TestFitVaKiemDinh::test_write_ghi_file_dung_dang_va_co_backup"],
    },
    {
        "code": "B-034", "kind": "du-lieu", "seen": "01/11/2026",
        "title": "`OnlineLearner.save()` ghi lai dung `w/b/n/ts` ⇒ XOA khoi `refit` (bang chung kiem dinh holdout) sau vai gio bot hoc online",
        "symptom": "Do that 01/11: sau `tools/learner_refit.py --write` (model DA KIEM DINH holdout), vai gio sau TESTNET co `n=736`, `w != 0` nhung **`refit: null`** — `save()` chi tu ghi `w/b/n/ts` nen dau vet 'model nay da duoc kiem dinh' bi xoa im lang. Hau qua: khong con cach biet model dang chay co phai model da kiem dinh ⇒ moi ket luan derived tu learner (BLOCKED_LEARN, `council_eval --ready`, `--authority`, selfops refit) mat goc. Duoc ghi nhan la lop loi ngay khi diem danh agent 01/11 nhung khong vao CLASSES ⇒ `drift_docs --check` bao ma loi trong tai lieu khong ton tai trong danh muc",
        "guard": "`OnlineLearner` doc/ghi ca khoi `refit`: `self._extra` giu lai cac khoa la (moi truong unknown trong `learner.json`), `save()` merge `_extra` khi ghi ⇒ hoc online KHONG xoa duoc khoa la; file moi hoan toan thi khong co khoa `refit` (khong gia bang chung)",
        "files": ["learner.py"],
        "tests": ["test_learner_persist.py::TestGiuKhoaLa::test_hoc_online_KHONG_xoa_khoi_refit",
                  "test_learner_persist.py::TestGiuKhoaLa::test_learner_moi_thi_khong_co_khoa_la"],
    },
    {
        "code": "B-036", "kind": "van-hanh", "seen": "01/11/2026",
        "title": "Hang doi cau hoi bi SPAM: 1 cau hoi Y NGUYEN duoc them lai moi gio (LIVE 90 dong OPEN, 88 dong trung)",
        "symptom": "`logs/ops_questions.json` cua LIVE co **90 cau OPEN** (01/11), trong do **88 dong Y NGUYEN**: 'LIVE: 1 cap lenh bao ve TRUNG -> gom lai (python tools/orders_audit.py --dedupe)' — 1 cau/gio trong 4,5 ngay (id 1..90). Hau qua: nguoi van hanh KHONG doc duoc hang doi; hoi dong bi hoi lai cung 1 cau (`council_outbox`: 'Co 1 cau hoi van hanh ton dong qua 24 gio'); `ops_queue --check` bao 'ton dong' lien tuc nen canh bao that bi lan voi nhieu",
        "guard": "`tools/ops_queue.add()` CHONG TRUNG: cau hoi Y NGUYEN dang OPEN ⇒ KHONG them dong moi, chi tang `n_repeat` + cap nhat `last_ts` (giu `ts` GOC nen quy tac 'ton dong > 24h' van dung); da tra loi ⇒ duoc hoi LAI; CLI `list` hien '(lap xN)'",
        "files": ["tools/ops_queue.py"],
        "tests": ["test_ops_tools.py::TestOpsQueue::test_cau_hoi_TRUNG_thi_khong_them_dong_moi",
                  "test_ops_tools.py::TestOpsQueue::test_cau_hoi_da_tra_loi_thi_duoc_hoi_LAI"],
    },
    {
        "code": "B-037", "kind": "van-hanh", "seen": "01/11/2026",
        "title": "BAO DONG GIA 'pid KHONG chay' khi `tasklist` loi (set() rong bi hieu la 0 pid)",
        "symptom": "Hang doi LIVE co 2 cau bao dong SAI sinh lech nhau 0,4 giay: 'supervisor pid 91852 KHONG chay' + 'tien trinh con pid 44840 KHONG chay' — trong khi `Get-CimInstance` cho thay CA HAI pid VAN SONG (pythonw.exe `run_forever.py` + `turbo_demo.py`). Nguyen nhan: `list_pids()` bat loi roi tra `set()` RONG, ma `health()` kiem 'pid co nam trong tap' ⇒ tap rong = 'khong pid nao dang chay' ⇒ bao dong cho MOI pid. Kem theo: `build_report` goi `len(pids)` ⇒ `len(None)` = TypeError neu doi sang None",
        "guard": "`list_pids()` loi ⇒ tra `None` = KHONG BIET (khong doan bua); `health(pids=None)` BO QUA phan kiem pid; `build_report` tra them `pids_known` va khong goi `len(None)`",
        "files": ["tools/watch_regress.py"],
        "tests": ["test_watch_regress.py::TestListPidsAnCuaSo::test_tasklist_loi_thi_tra_None_chu_khong_phai_set_rong",
                  "test_watch_regress.py::TestHealth::test_khong_biet_pid_thi_KHONG_bao_dong_gia",
                  "test_watch_regress.py::TestHealth::test_build_report_khi_khong_biet_pid_thi_khong_crash"],
    },
    {
        "code": "B-038", "kind": "ai", "seen": "01/11/2026",
        "title": "Test do NGAY thay vi do CODE: assert trang thai `.env` (copilot bi chan theo ngay) ⇒ tu dong do khi moc chan het han",
        "symptom": "Sang thang 11 (01/11) suite bao `FAIL: test_hau_to_cli_duoc_bo` — nhung CODE khong doi. Nguyen nhan: test assert `AG._provider_blocked('copilot', Settings())` la TRUTHY, tuc la dua vao `AGENT_COUNCIL_COPILOT_UNTIL` trong `.env`; moc chan cu (31/10) HET HAN dung luc sang thang ⇒ ham tra '' ⇒ test do. Hau qua: suite do theo LICH, khong theo ma — dung lop loi 'test do nhieu nen nguoi ta bo qua test'",
        "guard": "Test dung cfg GIA (`SimpleNamespace(agent_council_copilot_until=<ngay tuong lai>)`) + xoa trang thai session `_PROVIDER_BLOCKED` ⇒ do dung Y DINH (chuan hoa hau to `_cli`) va KHONG phu thuoc `.env`/ngay",
        "files": ["tests/test_agent_authority.py"],
        "tests": ["test_agent_authority.py::TestChuanHoaTenProvider::test_hau_to_cli_duoc_bo"],
    },
    {
        "code": "B-039", "kind": "van-hanh", "seen": "01/11/2026",
        "title": "Lenh bao ve TRUNG chi duoc BAO (hoi) chu khong TU GOM ⇒ hoi lap moi gio du tinh trang la ANH CHUP CU",
        "symptom": "Hang doi LIVE co cau 'LIVE: 1 cap lenh bao ve TRUNG -> gom lai' voi `n_repeat=4` (truoc khi va B-036 la 88 dong rieng); trong khi `orders_audit --target live --dedupe` xac nhan **giu 2, huy 0** ⇒ KHONG co gi de sua. Hau qua: nguoi van hanh bi hoi lien tuc ve 1 tinh trang khong con ton tai (quyet dinh 01/11: 'lenh neu trung bo qua lam cap giao dich khac')",
        "guard": "`watch_regress.auto_dedupe()` + `apply_auto_dedupe()`: watcher (task `ATB-WatchRegress` moi 10 phut) TU chay `orders_audit --target <t> --dedupe` khi thay cap TRUNG; thanh cong ⇒ BO van de khoi bao cao (khong hoi nua); THAT BAI ⇒ giu van de (khong im lang). Tat bang `--no-auto-dedupe`",
        "files": ["tools/watch_regress.py"],
        "tests": ["test_watch_regress.py::TestTuGomLenhTrung"],
    },
    {
        "code": "B-035", "kind": "ai", "seen": "06/11/2026",
        "title": "Ten model trong journal bi CHIA NHO (cung 1 model, nhieu ten) ⇒ bang diem EVAL vo nghia va de xuat bo model 'oan'",
        "symptom": "Do that tren journal TESTNET 06/11: `local/llama3.2:3b` **83 phieu** va `local/llama3.2-3b-local` **73 phieu** la CUNG mot model (tag ollama vs alias llamafile); **135 ban ghi `model` RONG** va mot so ban ghi `model='None'`. Hau qua: `model_leaderboard` chia alias thanh nhieu dong, moi dong qua it mau (`min_n=8`) ⇒ nhieu dong roi vao `thin`, `skip_lines` de xuat bo oan mot alias, va co the sinh phan tu rong",
        "guard": "`council_evals.normalize_model()` + `MODEL_CANON` (alias local khai bao) + `EMPTY_NAMES` (rong/None/'?' -> ''): gop alias local va bo qua ban ghi thieu model. Ap o ca noi doc (`_model_of`, `model_leaderboard`, `skip_lines`) lan noi ghi (`AgentLayer.log_decision` ghi ten chuan + giu ten goc). KHONG gop hai model khac nhau",
        "files": ["council_evals.py", "agents.py"],
        "tests": ["test_council_evals.py::TestChuanHoaTenModel::test_local_tag_ollama_va_alias_llamafile_la_MOT_model",
                  "test_council_evals.py::TestChuanHoaTenModel::test_ban_ghi_thieu_model_tra_RONG",
                  "test_council_evals.py::TestChuanHoaTenModel::test_hai_model_KHAC_nhau_khong_bi_gop",
                  "test_council_evals.py::TestChuanHoaTenModel::test_dong_skip_khong_con_phan_tu_rong",
                  "test_council_evals.py::TestChuanHoaTenModel::test_bang_diem_gop_hai_ten_cu_thanh_MOT_dong",
                  "test_council_evals.py::TestChuanHoaTenModel::test_ghi_journal_luu_ten_CHUAN_va_giu_ten_GOC"],
    },
    {
        "code": "B-040", "kind": "ai", "seen": "06/11/2026",
        "title": "Wrapper `.cmd` cua npm PHA dau nhay trong prompt ⇒ Copilot/Qwen CLI luon loi ⇒ cau dao TAT provider (hoi dong mat giong, tuong 'het quota')",
        "symptom": "Do that 06/11: goi dung provider cua bot (`agents.CopilotCliProvider`) tra `copilot CLI rc=255: 'VETO' is not recognized as an internal or external command, operable program or batch file` — chi 0,2s. Nguyen nhan: tren Windows `npm\\\\copilot.cmd` chuyen tiep tham so qua **cmd.exe**, ma cmd.exe pha dau nhay kep trong prompt JSON ⇒ chuoi `{\"action\":\"VETO\"}` bien thanh LENH SHELL. Moi cuoc goi that bai ⇒ 5 loi lien tiep ⇒ `AgentBudget` ghi `disabled_by['copilot']` ⇒ hoi dong mat 1 giong va nguoi van hanh tuong 'Copilot het quota' (dung lop loi B-023: loi bi hieu sai thanh nguyen nhan khac). Sau khi bypass: `node npm-loader.js -p ...` + `COPILOT_GITHUB_TOKEN` tu `.env` ⇒ tra `{\"action\":\"ALLOW\",\"confidence\":0.5}` trong **15,6s** (do that)",
        "guard": "`agents._npm_loader_cmd()`: neu bin resolve ra `.cmd`/`.bat` cua npm VA tim thay `node_modules/<pkg>/npm-loader.js` ⇒ doi sang `[node, npm-loader.js]` (argv truyen NGUYEN VEN, khong qua cmd.exe). Ap cho CA `CopilotCliProvider` va `QwenCliProvider`; khong tim thay loader ⇒ giu nguyen (khong lam hong cach cai khac/OS khac)",
        "files": ["agents.py"],
        "tests": ["test_agents.py::TestBypassWrapperNpm::test_wrapper_cmd_duoc_thay_bang_node_loader",
                  "test_agents.py::TestBypassWrapperNpm::test_qwen_cung_duoc_bypass",
                  "test_agents.py::TestBypassWrapperNpm::test_khong_tim_thay_loader_thi_giu_nguyen",
                  "test_agents.py::TestBypassWrapperNpm::test_khong_phai_cmd_thi_giu_nguyen",
                  "test_agents.py::TestBypassWrapperNpm::test_provider_copilot_dung_loader_khi_build_lenh"],
    },
    {
        "code": "B-041", "kind": "van-hanh", "seen": "06/11/2026",
        "title": "Agent AI bi TAT / het quota thang KHONG ai duoc bao — chi thay 'hoi dong im lang' ma khong biet vi sao",
        "symptom": "Do that 05–14/10: Copilot het quota thang (365 dong 'You have exceeded your monthly quota') ⇒ 5 loi lien tiep ⇒ cau dao TAT provider `copilot` ⇒ hoi dong mat 1 giong suot **9 ngay**. Khong co co che nao bao: `watch_regress` chi kiem nhip tim/tien trinh/vi the, khong doc `logs/agent_state.json` ⇒ nguoi van hanh chi thay 'hoi dong im lang' va phai tu doan (ton 2 phien dieu tra moi ra: quota + auto-disable + tran cuoc goi/ngay)",
        "guard": "`watch_regress.scan_instance()` doc `logs/agent_state.json` (`disabled`, `disabled_by`) + dem dong 'exceeded your monthly quota' trong 24h ⇒ `health()` bao thanh VAN DE (kem lenh go tay `python agents.py --reset-budget`), di qua dung duong canh bao cu (ops_queue + `regress_watch.log`)",
        "files": ["tools/watch_regress.py"],
        "tests": ["test_watch_regress.py::TestCanhBaoAgentHetQuota::test_provider_bi_cau_dao_tat_thi_bao",
                  "test_watch_regress.py::TestCanhBaoAgentHetQuota::test_tat_toan_cuc_thi_bao",
                  "test_watch_regress.py::TestCanhBaoAgentHetQuota::test_quota_trong_24h_thi_bao",
                  "test_watch_regress.py::TestCanhBaoAgentHetQuota::test_he_khoe_thi_khong_bao"],
    },
    {
        "code": "B-042", "kind": "im-lang", "seen": "06/11/2026",
        "title": "Cua so PowerShell MO COI (ngoai VS Code) treo ⇒ Windows bat popup 'The window is no longer responding' lien tuc",
        "symptom": "Nguoi van hanh bao popup 'Keep waiting / Reopen / Close' va cua so `powershell.exe` rong nam ngoai VS Code. `terminal_hygiene` chi xoa shell idle co parent `Code.exe`, khong dong toi cua so dang hien",
        "guard": "`terminal_hygiene.hide_stray_consoles()`: `EnumWindows` + `GetWindowThreadProcessId` + `tasklist` ⇒ an (`ShowWindow SW_HIDE`) cua so HIEN cua powershell/pwsh/cmd/conhost/OpenConsole/WindowsTerminal; chi an cua so console (khong cham VS Code/trinh duyet); co `--hide-consoles`, dry-run duoc, mac dinh TAT (opt-in) de khong an nham cua so nguoi dung dang dung",
        "files": ["tools/terminal_hygiene.py"],
        "tests": ["test_terminal_hygiene.py::TestAnCuaSoConsole::test_ham_khong_no_ra_va_tra_du_truong",
                  "test_terminal_hygiene.py::TestAnCuaSoConsole::test_run_once_bat_co_thi_an_cua_so",
                  "test_terminal_hygiene.py::TestAnCuaSoConsole::test_khong_bat_co_thi_KHONG_cham_cua_so"],
    },
    {
        "code": "B-043", "kind": "rui-ro", "seen": "06/11/2026",
        "title": "`MAX_POSITIONS>1` VO HIEU: da co 1 vi the thi CHAN MOI cap khac ⇒ bot chi vao lenh khi vi the cu cham TP/SL",
        "symptom": "Nguoi van hanh bao: 'chi treo 1 lenh, khong vao lenh cap khac, chi cho cap hien tai cham TP/SL'. Do that 06/11: `.env` ca 2 instance dat `MAX_POSITIONS=1` + `RISK_PER_TRADE_PCT=1.2` trong khi `MAX_TOTAL_RISK_PCT=1.6` (1 lenh da an 1.42% ⇒ lenh thu 2 vuot tran: `SKIP_RISK` x1669+); **LIVE `SKIP_MAX_POS` x2777** ('max positions 1 reached'). NANG HON: `PortfolioManager.can_open()` co luat cung `if self.positions and not allow_hedge_opposite: return False, 'single-best-setup'` — chan MOI cap khac **du co 4 slot**, nen tang `MAX_POSITIONS` mot minh KHONG sua duoc (phat hien khi doc code, khong phai doan)",
        "guard": "`can_open()`: 'single-best-setup' CHI con dung khi `max_positions <= 1`; nhieu slot ⇒ cho phep nhieu cap KHAC SYMBOL, tran tong risk van do `can_add_risk(MAX_TOTAL_RISK_PCT)` giu. `.env`: chia nho risk thay vi tang tong — TESTNET `MAX_POSITIONS=4` + `RISK_PER_TRADE=0.4` (4x0.4=1.6 = tran cu); LIVE `MAX_POSITIONS=3` + `RISK_PER_TRADE=0.6` + tran 3.0% (von 38 USDT: san bat notional toi thieu 5 USDT nen risk that 1 lenh ~0.65-1.2%)",
        "files": ["portfolio.py", "tests/test_bot.py"],
        "tests": ["test_bot.py::TestPortfolio::test_nhieu_slot_thi_cho_phep_cap_KHAC_symbol_B043",
                  "test_bot.py::TestPortfolio::test_1_slot_van_giu_single_best_setup",
                  "test_bot.py::TestPortfolio::test_trung_symbol_van_bi_chan",
                  "test_bot.py::TestPortfolio::test_che_do_hedge_van_chan_cung_chieu"],
    },
    {
        "code": "B-044", "kind": "van-hanh", "seen": "06/11/2026",
        "title": "San chan IP (`-1003` / `418 I'm a teapot`) nhung bot VAN quet moi vong ⇒ tu lam ban dai them",
        "symptom": "Do that LIVE 06/11: **367** dong `I'm a teapot` tu **16:33 den 23:20**; thong bao that: `{\"code\":-1003,\"msg\":\"Way too many requests; IP(222.253.53.82) banned until 1793987694544\"}` (bi chan toi ~00:55). Bot van gui hang tram request moi vong (40 cap x nhieu endpoint) ⇒ Binance tang thoi gian ban (2 phut -> 3 ngay) ⇒ cang chay cang lau hoi; kem theo `errors` cham tran 5 ⇒ kill-switch TRIP (LIVE dung trade han)",
        "guard": "`turbo_demo.parse_ban_until()` doc moc `banned until <ms>`; `set_api_ban()` ghi `logs/api_ban.json` (CHI TANG, atomic); vong lap thay moc ⇒ **bo qua vong quet** (`phase=api_ban`, ngu toi moc) va chi bao Telegram 1 lan. File hong ⇒ coi nhu KHONG bi chan (fail-open o day la dung: khong duoc lam bot dung mai)",
        "files": ["turbo_demo.py", "tests/test_api_ban.py"],
        "tests": ["test_api_ban.py::TestParseBanUntil::test_doc_moc_mili_giay",
                  "test_api_ban.py::TestParseBanUntil::test_doc_moc_giay",
                  "test_api_ban.py::TestParseBanUntil::test_khong_co_moc_thi_0",
                  "test_api_ban.py::TestApiBanFile::test_ghi_va_doc",
                  "test_api_ban.py::TestApiBanFile::test_khong_ghi_lui",
                  "test_api_ban.py::TestApiBanFile::test_moc_0_thi_khong_ghi",
                  "test_api_ban.py::TestApiBanFile::test_file_hong_thi_coi_nhu_KHONG_chan"],
    },
    {
        "code": "B-045", "kind": "du-lieu", "seen": "09/11/2026",
        "title": "Journal KHONG co ma ly do may doc duoc + khong co khoa noi PHIEU hoi dong voi LENH ⇒ moi bao cao \"vi sao bi chan\" va \"model nao dung\" deu la doan",
        "symptom": "Do that tren `logs/journal.jsonl` (7.071 dong): **0** truong `reason_code` (moi ly do la van ban tu do `reasons:[\"...\"]`/`reason=\"tran risk...\"`), va **0** khoa chung giua ban ghi `AGENT` (phieu) va `OPEN` (lenh) ⇒ `tools/council_eval.py` phai ghep theo (symbol, huong, cua so 1 gio) va chi ghep duoc **31/133** phieu (23%) — bang diem 7 model dua tren qua it mau de ket luan. Kem theo: `brier 0.341` (>0.25 = doan bua), hoi dong khai 83% trong khi chi thang 57%, va KHONG co co che nao chan dieu do (prompt chi la loi nhac)",
        "guard": "`reason_codes.py`: 40 ma / 7 nhom + `STATUS_CODES` (status that cua vong quet -> ma) + `code_for_status()` + `new_id()`; `turbo_demo.turbo_round()` gan ma cho MOI ket qua o MOT cho (cuoi vong) va ghi `decision_id` + `reason_code` vao ban ghi `OPEN`; `agent_vote_setup`/`agent_veto` truyen cung `decision_id` vao moi phieu `AGENT`; `agents.log_decision` tu suy ma tu van ban neu noi goi khong truyen; `council_evals.pair_cases` uu tien ghep theo `decision_id` (chinh xac) va bao `match_stats()` tach \"chinh xac\" khoi \"doan\"; `agents.cap_confidence` + `evidence_n` ha confidence xuong <=0.7 khi n<20 mau bang chung (env `AGENT_CALIB_CAP`/`AGENT_CALIB_N_FULL`/`AGENT_CALIB_MAX_CONF`)",
        "files": ["reason_codes.py", "turbo_demo.py", "agents.py", "council_evals.py",
                  "config.py", "tests/test_reason_codes_wiring.py"],
        "tests": ["test_reason_codes_wiring.py::TestStatusMap::test_moi_ma_trong_bang_deu_ton_tai",
                  "test_reason_codes_wiring.py::TestStatusMap::test_status_that_trong_turbo_round_deu_co_ma",
                  "test_reason_codes_wiring.py::TestStatusMap::test_2019_la_order_reject_khong_phai_thieu_du_lieu",
                  "test_reason_codes_wiring.py::TestPairByDecisionId::test_ghep_dung_nho_decision_id_ngoai_cua_so",
                  "test_reason_codes_wiring.py::TestPairByDecisionId::test_phieu_bi_chan_thi_KHONG_gan_bua_vao_lenh",
                  "test_reason_codes_wiring.py::TestCalibration::test_ha_tran_khi_mau_it",
                  "test_reason_codes_wiring.py::TestVoteLogsReasonCode::test_log_decision_tu_suy_ma_tu_van_ban",
                  "test_agents.py::TestCouncil::test_co_bang_chung_du_thi_khong_ha_tran",
                  "test_council_evals.py::TestNoiTheoId::test_lenh_chua_dong_van_NOI_duoc_theo_id",
                  "test_council_evals.py::TestNoiTheoId::test_lenh_da_dong_thi_ghep_CHINH_XAC",
                  "test_council_evals.py::TestNoiTheoId::test_phieu_co_id_nhung_lenh_dung_id_KHAC_thi_khong_ban_noi"],
    },
    {
        "code": "B-046", "kind": "du-lieu", "seen": "09/11/2026",
        "title": "\"Test xanh\" KHONG co nghia la \"hanh vi khong doi\": thieu bo ca CO DINH co dap an ⇒ sua code lam doi quyet dinh ma khong ai biet",
        "symptom": "Truoc 09/11 repo co `tests/` (test tung ham, khang dinh dieu MINH viet ra) va `council_eval` (do theo KET QUA that) nhung KHONG co bo ca co dinh de tra loi \"ban moi co lam MAT hanh vi cu khong\". Do that ngay khi lam harness: chinh harness co 2 loi (gop `must`/`must_not` ⇒ `must_not` bi DAO NGHIA; `extract_features` co 2 tham so bat buoc ⇒ ca \"trung tinh\" nem `TypeError`) ma **khong** test nao bat duoc, chi ca FAIL bat duoc. Them nua: 4 tinh huong tai lieu neu (tam dung vao lenh / chan IP / kill-switch / doi sang LIVE) hoan toan khong duoc do hanh vi",
        "guard": "`tools/golden_build.py` sinh `golden/cases.jsonl` (40 ca: normal 15 / edge 13 / failure 12) phu **13 cong**, ca goi THANG ham that (`extract_features`, `OnlineLearner.edge`, `classify_strategy`, `gate_check`, `gate_list`, `can_add_risk`, `can_open`, `entries_gate.paused`, `parse_ban_until`, `KillSwitch.check`, `decide_go_live`, `council_eval.readiness`) + doc `feats` that trong journal; `tools/golden_set.py` so `sha1(output)` voi `golden/baseline.json` ⇒ `--check` exit 1 ca khi ca van \"xanh\" nhung HANH VI DOI (DRIFT) — thu `tests/` khong lam duoc",
        "files": ["tools/golden_set.py", "tools/golden_build.py", "golden/cases.jsonl",
                  "golden/baseline.json", "tests/test_golden_set.py"],
        "tests": ["test_golden_set.py::TestRuleEngine::test_must_va_must_not",
                  "test_golden_set.py::TestRunner::test_doi_dap_an_thi_ca_FAIL",
                  "test_golden_set.py::TestRunner::test_component_la_KHONG_bo_qua",
                  "test_golden_set.py::TestBaseline::test_drift_khi_output_doi",
                  "test_golden_set.py::TestBoCa::test_phu_het_cac_cong",
                  "test_golden_set.py::TestJournalThat::test_bat_feats_thieu_key_va_ngoai_dai"],
    },
    {
        "code": "B-047", "kind": "du-lieu", "seen": "09/11/2026",
        "title": "Tai lieu lech code (so lieu, ten tool, ma ly do) va digest DRIFT tinh ca so lieu tam thoi ⇒ bao dong gia, drift that bi chim",
        "symptom": "Trong 1 ngay lam viec, tai lieu lech code **3 lan** (31->38 ma ly do, 26->45 ca golden, 43->45 lop bug catalog) — moi lan chi do NGUOI tinh co phat hien; **6 tool** trong `tools/` khong duoc tai lieu nao nhac ten. DONG THOI golden set bao DRIFT gia moi ngay: ca `jrn-feats-integrity` doc journal THAT nen digest gom `n_checked`/`n_open_rows` (so nay TANG theo du lieu) ⇒ `--check` exit 1 du hanh vi khong doi",
        "guard": "`tools/drift_docs.py`: so khop tung 'loi khai' trong tai lieu (regex) voi gia tri TINH TU CODE (`len(reason_codes.CODES)`, so ca/cong golden, so lop/test bug catalog), kiem moi `tools/*.py` phai duoc nhac ten, bat ma ly do go sai bang khoang cach sua <= 2 (mien tru bien moi truong doc tu `config.py`); muc `warn` (ma lop loi lich su) khong chan commit. `tools/golden_set.py`: digest DRIFT chi tinh tren `_contract_view()` = cac key DA KHAI trong `expect.output` ⇒ so lieu tam thoi tang khong con lam bao dong gia",
        "files": ["tools/drift_docs.py", "tools/golden_set.py", "tests/test_selfops.py",
                  "tests/test_golden_set.py"],
        "tests": ["test_selfops.py::TestDriftDocs::test_so_lieu_lech_bi_bao",
                  "test_selfops.py::TestDriftDocs::test_tai_lieu_doi_cau_chu_lam_mat_dau_vet_cung_la_LECH",
                  "test_selfops.py::TestDriftDocs::test_bien_moi_truong_khong_bi_bao_nham",
                  "test_selfops.py::TestDriftDocs::test_report_that_tren_repo_phai_sach",
                  "test_golden_set.py::TestDigestHopDong::test_contract_view_bo_key_khong_khai",
                  "test_golden_set.py::TestDigestHopDong::test_so_lieu_khong_khai_TRONG_digest_thi_khong_bao_drift"],
    },
    {
        "code": "B-048", "kind": "van-hanh", "seen": "09/11/2026",
        "title": "Hoi dong KHONG tu biet minh thieu gi va khong tu van hanh duoc ⇒ moi buoc phai cho nguoi, hoac (neu cho tu do) se tu dong vao state cua tai khoan THAT",
        "symptom": "Do that 09/11: `brier 0.3467` (>0.25), ghep phieu->lenh **0% chinh xac** (chua co `decision_id`), 11 model chua du mau, 1 model `value_r <= 0` — nhung khong co ban danh sach nao noi 'dang thieu gi'. Neu cho he thong tu xu ly khong gioi han thi buoc tiep theo la tu restart / tu go kill-switch tren LIVE (tai khoan that) — rui ro lon hon loi no dinh sua",
        "guard": "`tools/council_gaps.py`: moi thieu hut sinh TU SO LIEU (khong phai y kien), bat buoc co `metric`/`value`/`target`/`needs`/`action`/`auto`; xuat `COUNCIL_GAPS.md` (ke hoach tu hoc) + `logs/council_gaps.json`. `tools/selfops.py`: `plan()` THUAN TUY tu state + gaps; `run()` mac dinh DRY-RUN, moi viec ghi `logs/autonomy.jsonl` (ly do + bang chung + rc); CHAN CUNG: viec dung vao state (`restart`, `kill_reset`) khong tu chay tren LIVE tru khi `--allow-live-state`, va tren TESTNET chi tu go kill-switch khi da sang ngay UTC + khong con vi the; refit learner chi khi du mau va da >= 12 gio (moc lay tu nhat ky, vi refit ket luan 'trung tinh' thi khong ghi file)",
        "files": ["tools/council_gaps.py", "tools/selfops.py", "tests/test_selfops.py"],
        "tests": ["test_selfops.py::TestGaps::test_so_lieu_tot_thi_KHONG_bao_thieu_hut",
                  "test_selfops.py::TestGaps::test_moi_thieu_hut_phai_co_needs_va_action",
                  "test_selfops.py::TestSelfOps::test_live_state_bi_chan_khi_chua_cho_phep",
                  "test_selfops.py::TestSelfOps::test_chi_tu_go_kill_switch_khi_flat_va_sang_ngay_moi",
                  "test_selfops.py::TestSelfOps::test_dry_run_khong_chay_gi",
                  "test_selfops.py::TestSelfOps::test_refit_chi_khi_du_mau_va_da_lau"],
    },
    {
        "code": "B-049", "kind": "rui-ro", "seen": "09/11/2026",
        "title": "Tran TONG risk tinh tren mau so KHAC goc von voi tu so (equity san vs size_base) ⇒ tran 1,6% cho phep 12-13 vi the; MAX_POSITIONS lai bi bypass o DEMO nen khong con chot nao",
        "symptom": "Do that TESTNET 09/11: journal co **13 lenh OPEN trong 45 giay** (09:27:41 → 09:28:07), tren san con **20 vi the** (12 bot quan ly + 8 mo tay/dust) va moi entry sau do bi `SKIP_RISK`: \"tran risk danh muc: dang 1,59% + moi 0,13% > 1,60%\". Vi sao lot: `position_size()` tinh risk tren `bot.balance = min(BALANCE_USDT, equity)` = **1000** (moi lenh 4 USDT = 0,4%) nhung `can_add_risk()` duoc goi voi `bot.equity` THAT cua vi demo (**~3000**) ⇒ moi lenh chi con **0,13%** ⇒ tran 1,6% cho phep ~12 vi the thay vi 4. Chot thu hai (`max_positions_block`) **co y bo qua o DEMO** nen khong co gi chan lai",
        "guard": "`portfolio.risk_cap_base(balance, equity)` = `min(balance, equity)` — dung CUNG goc von voi tu so; `turbo_demo` truyen `_cap_base` vao CA HAI cho goi `can_add_risk` (truoc va sau khi nang qty len minNotional) va ghi `cap_base` vao ket qua `SKIP_RISK` de doc duoc bang so. Test chot **SO VI THE TOI DA** (khong chi chot gia tri ham): mo phong mo lien tiep ⇒ **4** vi the voi `risk_cap_base`, va **12** neu dung mau so cu (giu lai lam bang chung loi)",
        "files": ["portfolio.py", "turbo_demo.py", "tests/test_risk_cap_base.py"],
        "tests": ["test_risk_cap_base.py::TestRiskCapBase::test_SO_VI_THE_TOI_DA_la_4_khong_phai_12",
                  "test_risk_cap_base.py::TestRiskCapBase::test_mau_so_bang_size_base_khi_equity_lon_hon",
                  "test_risk_cap_base.py::TestRiskCapBase::test_equity_nho_hon_balance_thi_lay_equity",
                  "test_risk_cap_base.py::TestRiskCapBase::test_thieu_du_lieu_thi_khong_chia_cho_0",
                  "test_risk_cap_base.py::TestRiskCapBase::test_risk_moi_lenh_dung_bang_risk_pct_cua_size_base"],
    },
    {
        "code": "B-050", "kind": "du-lieu", "seen": "09/11/2026",
        "title": "So sach noi LAI trong khi vi LO: journal khong tach duoc lenh do BOT mo khoi lenh do NGUOI dat tay ⇒ kill-switch trip bi hieu sai la \"chien luoc thua\"",
        "symptom": "LIVE 09/11: vi that **27,90 USDT** (dinh 38,44), kill-switch trip \"daily loss 28,31%\", nhung doc journal thi **675 dong CLOSE co tong pnl +124,50** (duong) — neu tin journal se ket luan nguoc han. Doi chieu **fill that tren san** (7 ngay, 720 fill): **102 vong lenh**, chi **3** khop `OPEN` trong journal, **99 vong KHONG co OPEN** = nguoi dat tay, PnL **-4,61 USDT**; bot **0** vong trong cua so. Dong thoi 1 `CLOSE` bi thieu (1000CAT 05/11) va 1 vi the ETH **mo tay** nam ngoai `managed_state` (bot khong dat SL/TP)",
        "guard": "`reconcile.py` (da co tu P0) duoc dung nhu BUOC BAT BUOC khi so sanh tien: `plan_backfill()` giu **2 ngan rieng** — `closes` (khop OPEN trong journal = bot) va `unmatched_episodes` (khong co OPEN = tay); `--apply` chi ghi bu `CLOSE` thieu (backup `journal.jsonl.bak-*`), KHONG sua `risk_state`, KHONG gui lenh. Quy trinh ghi vao `OPERATIONS.md`: doi soat `reconcile.py` + `positions.py` TRUOC khi ket luan ve chien luoc hay go kill-switch; phan biet ro `journal.pnl` (lich su ghi chep) vs `equity` (su that duy nhat). (19/11) Va NGUON sinh CLOSE mo coi lon nhat: vi the duoc ADOPT sau restart KHONG co dong OPEN ⇒ `position_sync.adopt(journal_fn=...)` ghi OPEN `adopted=True` (do that LIVE: OPEN=627 / CLOSE=705)",
        "files": ["reconcile.py", "positions.py", "position_sync.py", "OPERATIONS.md",
                  "tests/test_reconcile.py", "tests/test_p0_safety.py"],
        "tests": ["test_reconcile.py::TestTachLenTayVaBot::test_hai_ngan_rieng_bot_va_tay",
                  "test_reconcile.py::TestTachLenTayVaBot::test_pnl_tung_ngan_khop_fill_that",
                  "test_reconcile.py::TestTachLenTayVaBot::test_khong_co_fill_thi_khong_suy_dien",
                  "test_p0_safety.py::TestAdoptGhiOpen::test_adopt_ghi_open_co_adopted",
                  "test_p0_safety.py::TestAdoptGhiOpen::test_khong_truyen_journal_fn_thi_khong_ghi_gi"],
    },
    {
        "code": "B-051", "kind": "cau-hinh", "seen": "09/11/2026",
        "title": "Ten model hoi dong KHONG co trong GOI cua tai khoan ⇒ hoi dong abstain 100% va bi pause, log chi ghi 'NO_OPINION' (loi cau hinh bi doc thanh loi mang)",
        "symptom": "LIVE 09/11 23:28: `agents: critic loi (loi provider: copilot CLI rc=1: Error: Model \"claude-haiku-4.5\" from --model flag is not available.) -> NO_OPINION` roi `COUNCIL: 2/2 model copilot deu abstain -> provider 'copilot' bi chan (pause)` ⇒ hoi dong CAM. Do lai bang `tools/provider_probe.py --copilot`: **15/15** ten model co trong tai lieu CLI deu `MODEL_GATED` (`claude-sonnet-5.5`, `gpt-6.1-sol`, `gemini-4-argon`, `grok-4.7`, …) — goi Copilot cua tai khoan nay **chi cho `--model auto`** (rc=0 sau 24 s)",
        "guard": "`agents.classify_provider_error(rc, text)` tra ma may doc duoc (`OK`/`MODEL_GATED`/`AUTH`/`QUOTA`/`RATE`/`ERR`); `tools/provider_probe.py --copilot` do tung model qua CLI, in ma phan loai va goi y. Dung roster da xac minh trong `.env`",
        "files": ["agents.py", "tools/provider_probe.py", ".env", "tests/test_provider_probe.py"],
        "tests": ["test_provider_probe.py::TestClassifyProviderError::test_model_bi_chan_theo_goi",
                  "test_provider_probe.py::TestClassifyProviderError::test_chua_dang_nhap",
                  "test_provider_probe.py::TestClassifyProviderError::test_het_quota_thang_va_rate_limit",
                  "test_provider_probe.py::TestClassifyProviderError::test_thanh_cong_va_loi_la",
                  "test_provider_probe.py::TestCopilotCmd::test_prompt_la_MOT_doi_so",
                  "test_provider_probe.py::TestCopilotCmd::test_khong_chen_model_neu_da_co",
                  "test_provider_probe.py::TestCopilotCmd::test_model_duoc_chen_sau_cung",
                  "test_provider_probe.py::TestProbeCopilot::test_rc0_la_OK",
                  "test_provider_probe.py::TestProbeCopilot::test_model_gated_duoc_bao_dung_ma",
                  "test_provider_probe.py::TestProbeCopilot::test_ngoai_le_khong_lam_chet_probe"],
    },
    {
        "code": "B-052", "kind": "cau-hinh", "seen": "12/11/2026",
        "title": "HTTP 402 Payment Required khong duoc phan loai rieng, lam provider tiep tuc loi ma khong ro nguyen nhan",
        "symptom": "Provider tra 402 Payment Required nhung bi ghi chung thanh loi khong ro; nguoi van hanh khong phan biet duoc loi thanh toan voi loi mang va quota",
        "guard": "`agents.classify_provider_error()` them **`PAYMENT`** (402/payment required/insufficient credit/billing/out of credits) — tach khoi `QUOTA` vi quota thang TU RESET con credit thi phai NAP; va them **`MODEL_FORMAT`**; nhan dien ca khi `rc == 0` (CLI in loi ra stdout roi thoat 0). `_BILLING_HINTS`/`_mark_provider_exhausted` da co san => chan 12 gio + log `loi THANH TOAN/HET CREDIT` (khong tu het, khong restart khi da nap). Chieu 'nang goi Copilot': `.env` them `AGENT_COUNCIL_MODELS_CANDIDATES` + `AGENT_COUNCIL_PROBE_TTL_DAYS`; `agents.read_probe_cache()` + `promote_copilot_candidates()` doc `logs/model_probe.json` (do `provider_probe.py --copilot` ghi, nguyen tu qua `.tmp`+`os.replace`) => nang goi xong chi chay `--candidates`, hoi dong TU them phieu, khong sua `.env`, khong restart. Chieu Qwen: `provider_probe.py --qwen` de do lai + ghi san 1 dong bat khi co provider id khong co '/'",
        "files": ["agents.py", "config.py", "tools/provider_probe.py", "tools/instance_env.py", ".env",
                  "CONTEXT.md", "tests/test_provider_probe.py"],
        "tests": ["test_provider_probe.py::TestPaymentVaModelFormat::test_402_het_credit_la_PAYMENT",
                  "test_provider_probe.py::TestPaymentVaModelFormat::test_cac_cach_noi_het_credit_khac",
                  "test_provider_probe.py::TestPaymentVaModelFormat::test_qwen_sai_dinh_dang_model",
                  "test_provider_probe.py::TestPaymentVaModelFormat::test_payment_khac_quota",
                  "test_provider_probe.py::TestProbeCacheVaCandidate::test_ghi_roi_doc_lai",
                  "test_provider_probe.py::TestProbeCacheVaCandidate::test_file_thieu_hong_qua_han_deu_fail_open",
                  "test_provider_probe.py::TestProbeCacheVaCandidate::test_chi_them_model_DA_DO_OK",
                  "test_provider_probe.py::TestProbeCacheVaCandidate::test_khong_co_candidate_thi_khong_lam_gi",
                  "test_provider_probe.py::TestProbeCacheVaCandidate::test_hoi_dong_tu_mo_rong_khi_cache_bao_OK",
                  "test_provider_probe.py::TestProbeCacheVaCandidate::test_qwen_cmd_ghep_dung"],
    },
    {
        "code": "B-053", "kind": "ai", "seen": "13/11/2026",
        "title": "He thong bao 'hoi dong 5 model' trong khi chi 1 model co phieu that: 3 kieu 'noi doi' (roster drift / model dormant / routine silent) khong co chi so nao phat hien",
        "symptom": "Model duoc khai bao nhung khong co phieu trong cua so theo doi, trong khi routine tu van hanh cung dung chay; log tong so model khong phan biet duoc roster drift, model dormancy va routine im lang",
        "guard": "`tools/selfops.py` them 3 chi so + 3 ma ly do rieng (vi cach sua KHAC nhau): **`roster_drift`** (`COUNCIL_SILENT`: khai bao N model vs so model co phieu THAT trong 24h; tach `attempts` — CO GOI ma `NO_OPINION` ⇒ loi provider/het credit, khac 'khong duoc goi'), **`model_dormant`** (`MODEL_DORMANT`: tung co phieu trong 7 ngay, 24h nay khong — khac ca roster drift lan 'treo tung lan'), **`routine_silent`** (`ROUTINE_SILENT`: khong co ban ghi `applied=true` moi trong 48h trong khi van co viec tu lam duoc). Ca 3 deu `auto=False` (khong tu doi cau hinh hoi dong / khong tu doi lich). Ham moi THUAN TUY va doc theo INSTANCE: `read_env`, `roster_from_env` (ap tien to provider, loc SKIP/IGNORE, bo `..._CANDIDATES`), `vote_stats` (chi dem `event=AGENT` + `action in ALLOW/VETO/NO_OPINION`), `_last_applied_ts`; `state(root=...)` nap ca 3",
        "files": ["tools/selfops.py", "reason_codes.py", "tests/test_selfops.py", "RESEARCH_1211.md"],
        "tests": ["test_selfops.py::TestCrewNoiDoi::test_roster_khai_5_ma_chi_1_phieu_thi_BAO",
                  "test_selfops.py::TestCrewNoiDoi::test_roster_du_phieu_thi_KHONG_bao",
                  "test_selfops.py::TestCrewNoiDoi::test_phan_biet_CHUA_GOI_va_GOI_ma_khong_ra_phieu",
                  "test_selfops.py::TestCrewNoiDoi::test_model_TUNG_co_phieu_nay_im_thi_bao_dormant",
                  "test_selfops.py::TestCrewNoiDoi::test_model_chua_bao_gio_co_phieu_thi_KHONG_goi_la_dormant",
                  "test_selfops.py::TestCrewNoiDoi::test_tu_van_hanh_khong_chay_thi_bao",
                  "test_selfops.py::TestCrewNoiDoi::test_tu_van_hanh_moi_chay_thi_KHONG_bao",
                  "test_selfops.py::TestCrewNoiDoi::test_vote_stats_tach_phieu_that_va_lan_goi",
                  "test_selfops.py::TestCrewNoiDoi::test_roster_from_env_ap_tien_to_va_loc_skip_ignore_candidate",
                  "test_selfops.py::TestCrewNoiDoi::test_state_doc_roster_va_phieu_tu_instance"],
    },
    {
        "code": "B-054", "kind": "rui-ro", "seen": "15/11/2026",
        "title": "`serve_glow.py` phuc vu CA thu muc repo qua HTTP: `GET /.env` tra ve nguyen file key that (do duoc: 200 / 29.804 byte)",
        "symptom": "Server tinh cua ban do glow dung `SimpleHTTPRequestHandler` ma khong qua `translate_path`, nen moi file trong repo deu tai duoc — ke ca `.env` (API key Binance futures, `BINANCE_LIVE_*`, `TELEGRAM_BOT_TOKEN`). Do 15/11: `HEAD http://127.0.0.1:8897/.env` => **200**, `Content-Length: 29804` (dung bang size `.env`), `Content-Type: application/octet-stream`. Nguy hiem gap boi vi co tham so `--host` (mo ra LAN) va khong co xac thuc nao; cong mac dinh 8765 lai trung voi bridge Copilot. Cung dot nay: token Telegram bi ghi vao `logs/telegram_bridge.log` moi khi loi mang, vi `urllib3` nem loi chua nguyen URL `/bot<TOKEN>/sendMessage`",
        "guard": "`serve_glow.denied()` + `Handler.translate_path()`: chan theo TEN (`.env*`, `id_rsa*`, `id_ed25519*`, `.git`, `.npmrc`, `.netrc`) va theo THU MUC (`logs/`, `__pycache__/`, `.venv/`, `node_modules/`) -> tra 404; `--host` khac loopback thi in canh bao rang POST khong co token. `notify.redact()` + `telegram_bridge.redact()` thay `/bot<so>:<chuoi>` bang `/bot<token>` truoc khi ghi log. Kiem lai bang may: `python tools\\security_audit.py --check` (F-01, F-04)",
        "files": ["serve_glow.py", "notify.py", "tools/telegram_bridge.py", "SECURITY_AUDIT.md",
                  "security/findings.json", "tools/security_audit.py"],
        "tests": ["test_serve_glow_guard.py::TestChanFileBiMat::test_chan_theo_ten",
                  "test_serve_glow_guard.py::TestChanFileBiMat::test_file_thuong_van_phuc_vu_duoc",
                  "test_serve_glow_guard.py::TestServerThat::test_env_tra_404",
                  "test_serve_glow_guard.py::TestServerThat::test_env_bak_tra_404",
                  "test_serve_glow_guard.py::TestServerThat::test_file_thuong_tra_200",
                  "test_notify_redact.py::TestBoTokenTrongLog::test_xoa_token_khoi_url_bot_api",
                  "test_notify_redact.py::TestBoTokenTrongLog::test_xoa_du_token_khong_truyen_vao",
                  "test_notify_redact.py::TestBoTokenTrongLog::test_telegram_bridge_cung_xoa",
                  "test_notify_redact.py::TestBoTokenTrongLog::test_send_loi_mang_thi_log_khong_co_token"],
    },
    {
        "code": "B-055", "kind": "rui-ro", "seen": "15/11/2026",
        "title": "telegram_bridge: danh sach `chat_id` cho phep RONG thi lai CHO QUA (fail-open) — ai nhan tin cho bot cung dieu khien duoc",
        "symptom": "Dieu kien cu chi chan khi danh sach CO phan tu, nen instance khong khai `TELEGRAM_CHAT_ID`/`TELEGRAM_ALLOW_CHAT_IDS` (ban clone, may moi) se xu ly lenh cua bat ky ai: `/status` chay `tools/ops.py` gui lai vi the + equity, `/ask` ghi vao hang doi; khi `TELEGRAM_ALLOW_WRITE=true` (ca 2 instance dang bat) thi `/restart <target>` va `/reset <target> confirm` chay duoc. Docstring cua `poll()` lai khang dinh 'chat_id la bi BO QUA' nen khong ai nghi — dung lop loi 'im lang + khang dinh sai' cua B-047/B-051",
        "guard": "Dao thanh **fail-closed**: `if not allow or cid not in allow` -> bo qua + ghi log 'danh sach cho phep: RONG' + khong tra loi nguoi la. Test chot gia lap dung tinh huong nguy hiem nhat: `allow_ids=[]`, `allow_write=True`, mot update tu chat la",
        "files": ["tools/telegram_bridge.py", "SECURITY_AUDIT.md", "security/findings.json"],
        "tests": ["test_telegram_bridge.py::TestPoll::test_danh_sach_cho_phep_RONG_thi_chan_HET"],
    },
    {
        "code": "B-056", "kind": "im-lang", "seen": "15/11/2026",
        "title": "Cung 1 loi san duoc phan loai o 3 noi theo 3 kieu regex khac nhau (-2022 / banned until / -1003)",
        "symptom": "`exchange.is_reduce_only_rejected` tu tim `-2022`, `turbo_demo.parse_ban_until` tu tim `banned until`, vong quet lai bat `-1003` bang chuoi con va tu gan ly do `-1003/418` ⇒ **mot loi co the duoc hieu theo 3 cach**, va khong co cho nao tra loi duoc cau hoi 'loi nay co thu lai duoc khong'. Da tung tra gia: ca golden `syn-api-ban-none` tung FAIL vi `-2019 Margin is insufficient` bi phan loai thanh 'thieu du lieu' (data) thay vi 'lenh bi tu choi' (execution)",
        "guard": "`exchange.classify_error(err)` = **bang phan loai DUY NHAT** (13 nhom: API_BAN/RATE_LIMIT/TIMESTAMP/AUTH/REDUCE_ONLY/INSUFFICIENT_MARGIN/MIN_NOTIONAL/PROTECTION_LIMIT/LEVERAGE/POSITION_SIDE/PRICE_FILTER/QTY_RULE/NETWORK + mac dinh ORDER_REJECT) tra `code`, `binance`, `retryable`, `ban_until`. `is_reduce_only_rejected()` va `turbo_demo.parse_ban_until()` nay chi la VO cua bang nay; vong quet dung `classify_error(...)[\"code\"]` lam ly do ghi `logs/api_ban.json`. Test khoa ca 3 chieu: ma loi -> code dung, 2 ham cu phai di qua bang, va loi khong phai chan IP thi `ban_until` = 0",
        "files": ["exchange.py", "turbo_demo.py", "tests/test_exchange_errors.py"],
        "tests": ["test_exchange_errors.py::TestPhanLoaiLoi::test_api_ban_doc_moc_ms",
                  "test_exchange_errors.py::TestPhanLoaiLoi::test_api_ban_418_khong_moc_thi_nghi_15_phut",
                  "test_exchange_errors.py::TestPhanLoaiLoi::test_loi_thuong_khong_bi_coi_la_bi_chan",
                  "test_exchange_errors.py::TestPhanLoaiLoi::test_reduce_only",
                  "test_exchange_errors.py::TestPhanLoaiLoi::test_notional_va_stop_orders",
                  "test_exchange_errors.py::TestPhanLoaiLoi::test_auth_va_timestamp",
                  "test_exchange_errors.py::TestPhanLoaiLoi::test_mang_thi_retryable",
                  "test_exchange_errors.py::TestPhanLoaiLoi::test_la_hoac_rong_khong_no",
                  "test_exchange_errors.py::TestPhanLoaiLoi::test_parse_ban_until_di_qua_bang_phan_loai"],
    },
    {
        "code": "B-057", "kind": "rui-ro", "seen": "15/11/2026",
        "title": "Cap vua SL van vao lai ngay: `COOLDOWN_SEC` chi la RAM + doi xung (thang cung nghi), `strategy.gate_check` chan theo NHOM chu khong theo CAP",
        "symptom": "Do tren journal: 1 cap co the SL roi vao lai trong cung gio neu tin hieu lap lai — khong co gi chan. `COOLDOWN_SEC` (mac dinh **0**) chi giu `_last_close` **trong RAM** nen restart la mat, va no chan CA lenh thang; `strategy.gate_check` chan theo nhom setup voi du lieu tich luy, khong biet 'cap nay vua thua'. Freqtrade co san 2 lop nay (`CooldownPeriod`, `StoplossGuard`) — repo thieu",
        "guard": "`entries_gate.in_cooldown(pair, cfg)` + `PAIR_COOLDOWN_MIN` (mac dinh **60** phut; 0 = tat): doc CLOSE **THUA** gan nhat cua dung cap tu `logs/journal.jsonl` ⇒ song qua restart, **khong** chan lenh thang, va khong dung toi cap khac. Cache theo (duong dan, mtime, size) vi ham duoc goi cho ~460 cap moi vong. `turbo_demo` goi ngay truoc cong cooldown cu va ghi `status=COOLDOWN` + ly do that ('cap vua THUA -1.00R ... con 57 phut')",
        "files": ["entries_gate.py", "config.py", "turbo_demo.py", "tests/test_pair_cooldown.py"],
        "tests": ["test_pair_cooldown.py::TestCooldownTheoCap::test_cap_vua_SL_khong_vao_lai_trong_60_phut",
                  "test_pair_cooldown.py::TestCooldownTheoCap::test_qua_60_phut_thi_vao_lai_duoc",
                  "test_pair_cooldown.py::TestCooldownTheoCap::test_lenh_THANG_khong_bi_chan",
                  "test_pair_cooldown.py::TestCooldownTheoCap::test_cap_KHAC_khong_bi_anh_huong",
                  "test_pair_cooldown.py::TestCooldownTheoCap::test_tat_bang_0_phut",
                  "test_pair_cooldown.py::TestCooldownTheoCap::test_lay_moc_THUA_gan_nhat_chu_khong_phai_lan_dau",
                  "test_pair_cooldown.py::TestCooldownTheoCap::test_journal_hong_khong_lam_bot_dung",
                  "test_pair_cooldown.py::TestCooldownTheoCap::test_doc_thoi_han_tu_cfg_hoac_env",
                  "test_pair_cooldown.py::TestCooldownTheoCap::test_cache_lam_moi_khi_journal_doi"],
    },
    {
        "code": "B-058", "kind": "im-lang", "seen": "17/11/2026",
        "title": "ECONNRESET tu gateway bi coi la loi CAU HINH (`ERR`) va chi retry 0,3s x2 ⇒ cau dao TAT provider, hoi dong 'im lang'",
        "symptom": "API connection reset lap lai; phan loai cu tra `ERR` thay vi `NETWORK`, va retry co dinh qua ngan lam circuit breaker disable provider ma khong ro nguyen nhan",
        "guard": "`_TRANSIENT_MARKS` them `econnreset/connection reset/connection aborted/econnrefused/epipe/socket hang up/network is unreachable/getaddrinfo`; `classify_provider_error` tra ma **NETWORK** (tach khoi ERR) va ghi vao docstring; `_backoff_sleep()` = **base*2^(n-1), tran 8s** (thay cho 0,3s co dinh); `AGENT_RETRY_ATTEMPTS` mac dinh **3**. Test chot ca 3 chieu: phan loai dung 8 bien the mang, backoff tang dan va co tran, loi vinh vien (401) KHONG duoc retry",
        "files": ["agents.py", "config.py", "tests/test_agents_network.py"],
        "tests": ["test_agents_network.py::TestPhanLoaiMang::test_econnreset_la_NETWORK",
                  "test_agents_network.py::TestPhanLoaiMang::test_cac_bien_the_mang",
                  "test_agents_network.py::TestPhanLoaiMang::test_khong_lam_loan_cac_ma_cu",
                  "test_agents_network.py::TestPhanLoaiMang::test_transient_bao_gom_econnreset",
                  "test_agents_network.py::TestBackoff::test_backoff_luy_thua_co_tran",
                  "test_agents_network.py::TestBackoff::test_retry_cho_lau_dan_va_thanh_cong",
                  "test_agents_network.py::TestBackoff::test_loi_vinh_vien_khong_retry"],
    },
    {
        "code": "B-059", "kind": "van-hanh", "seen": "17/11/2026",
        "title": "Cong cu CHI DOC (`orders_audit`) van goi API khi dang bi san chan IP ⇒ tu keo dai ban 16:33 -> 17:50 (77 phut)",
        "symptom": "Do that LIVE 17/11: 16:33 het ban, bot quet lai va cham `-1003` ⇒ ghi `logs/api_ban.json` = 17:50. Dung luc do chay `python tools/orders_audit.py --target live` de 'kiem ke cho yen tam' ⇒ request di ra du dang bi chan ⇒ Binance **cong them gio**. Day la cung mot lop loi B-044 nhung o phia CONG CU: bot da biet nghi, con nguoi/tool van goi ⇒ ban cang dai, va nguoi van hanh tuong 'mang hong'",
        "guard": "`orders_audit.ban_until(base)` doc `logs/api_ban.json` **truoc** khi tao client; `_ban > now` ⇒ in 'con N phut (toi HH:MM:SS) -> KHONG goi API' va `exit 3`, khong gui request nao. File hong/khong co ⇒ 0 (fail-open, khong chan bot). Test chot: doc dung moc ms->giay, file hong khong no, va khi dang bi chan thi `build_client` **khong duoc goi**",
        "files": ["tools/orders_audit.py", "tests/test_orders_audit.py"],
        "tests": ["test_orders_audit.py::TestChanApiBan::test_doc_moc_ban",
                  "test_orders_audit.py::TestChanApiBan::test_file_hong_hoac_khong_co_thi_fail_open",
                  "test_orders_audit.py::TestChanApiBan::test_dang_bi_chan_thi_khong_goi_san"],
    },
    {
        "code": "B-060", "kind": "im-lang", "seen": "19/11/2026",
        "title": "`strategy` cua lenh chi song trong RAM ⇒ sau RESTART moi CLOSE ghi 'NONE', `strategy_stats.json` dung im ⇒ cong chan chien luoc lo bi MU",
        "symptom": "Do that 19/11: `logs/strategy_stats.json` cua LIVE co `NONE` (n=455, ts moi) nhung `D_RANGE_REVERSAL` (ts 11/11), `B_BREAKOUT_RETEST` (ts 11/11), `A_TREND_PULLBACK` dung im gan 8 ngay — trong khi `perf_report --split strategy` (doc thang `strategy` o ban ghi OPEN) van thay D_RANGE_REVERSAL **-81 USDT** va B_BREAKOUT_RETEST **+186 USDT**. Nguyen nhan: `_pending_feats[sym]['strategy']` chi la dict trong RAM; restart (hoac vi the duoc adopt lai) ⇒ `pend=None`, `exr` khong co strategy ⇒ `strat='NONE'` ⇒ `bump()` cong sai o nhom NONE ⇒ `strategy.gate_check` (auto) khong bao gio thay chien luoc dang lo. Cung luc do 2 chien luoc lo nhat van duoc phep vao lenh tren TIEN THAT",
        "guard": "`ManagedTrade.strategy` + `managed_state.FIELDS` (`strategy`) ⇒ strategy song qua restart; `turbo_demo` gan `_mng.strategy = strat` ngay khi mo (ca 2 duong: vao lenh thuong va 'landed sau loi mang'); luc close: `pend -> managed -> last_exits -> NONE`; `bot._record_exit` ghi `strategy` vao `last_exits` + dong CLOSE journal (3 duong: thuong/DUST/FLATTEN) ⇒ `perf_report` khong phai doan FIFO. Kem theo: `.env` ca 2 instance dat `STRATEGY_BLOCK=A_TREND_PULLBACK,D_RANGE_REVERSAL` (bang chung am o CA HAI instance) — chan CUNG, khong phu thuoc so lieu tich luy",
        "files": ["trade_mgmt.py", "managed_state.py", "turbo_demo.py", "bot.py", "tools/perf_report.py", "tests/test_p0_safety.py", "tests/test_perf_report.py"],
        "tests": ["test_p0_safety.py::TestChienLuocSongQuaRestart::test_managed_state_luu_va_doc_lai_strategy",
                  "test_p0_safety.py::TestChienLuocSongQuaRestart::test_state_cu_khong_co_truong_strategy_van_doc_duoc",
                  "test_p0_safety.py::TestChienLuocSongQuaRestart::test_close_ghi_strategy_vao_journal_va_last_exits",
                  "test_perf_report.py::TestJournalThat::test_tach_theo_chien_luoc",
                  "test_perf_report.py::TestJournalThat::test_doc_va_ghep_context_tu_OPEN"],
    },
    {
        "code": "B-061", "kind": "rui-ro", "seen": "19/11/2026",
        "title": "Vi the LIVE mo khong co SL/TP tren san va KHONG co duong dat lai: `arm_protection.py` chi chay DEMO",
        "symptom": "Do that 19/11 10:00: LIVE **3 vi the (BTC/SOL/XRP) / 0 lenh bao ve** (`orders_snapshot.json`: `protect_orders=0`, `naked=[BTC,SOL,XRP]`) trong luc dang bi san chan IP ⇒ bot khong goi duoc API ⇒ `_rearm_missing()` khong chay duoc; cong cu duy nhat de dat lai SL/TP (`arm_protection.py`) lai co dinh `enable_demo_trading(True)` + `Settings()` ⇒ **khong the dung cho LIVE**. Chi con 'monitor phan mem' bao ve — bot chet la vi the tran",
        "guard": "`arm_protection.py --target live`: doc key tu `atb-live/.env` (khong ghi de `os.environ` cua instance kia), client KHONG bat demo, `managed_state` cua dung instance; **chan 2 lop**: `--arm` tren LIVE phai co `--yes-live` (dat lenh THAT), va dang bi chan IP (`logs/api_ban.json`) thi `exit 3` **khong goi API** (B-044/B-059). Test chot: thieu `--yes-live` -> 2, thieu key -> 2, dang bi chan -> 3 va `_client_keys` khong duoc goi, file ban hong -> 0 (fail-open)",
        "files": ["arm_protection.py", "tests/test_arm_protection.py"],
        "tests": ["test_arm_protection.py::TestArmProtectionLive::test_live_arm_can_yes_live",
                  "test_arm_protection.py::TestArmProtectionLive::test_live_thieu_key_thi_tu_choi",
                  "test_arm_protection.py::TestArmProtectionLive::test_dang_bi_chan_thi_khong_goi_api",
                  "test_arm_protection.py::TestArmProtectionLive::test_ban_left_doc_ms_va_file_hong"],
    },
    {
        "code": "B-062", "kind": "rui-ro", "seen": "19/11/2026",
        "title": "Ban IP het han la quet tiep 40 cap ⇒ cham `-1003` NGAY va bi cong them 40 phut: khong ai doc tai trong IP",
        "symptom": "Do that 19/11: `logs/api_ban.json` = 11:18:36; vong quet ke tiep cua LIVE (40 cap x nhieu endpoint, `SCAN_WORKERS=8`) cham `-1003` va Binance doi moc thanh **11:59** (+40 phut). Lap lai nhieu lan trong ngay ⇒ LIVE gan nhu khong bao gio quet duoc, va vi the **khong the tu dat lai SL/TP** cho vi the dang mo. Nguyen nhan: code chi biet 'dang bi chan thi nghi', khong biet 'sap cham tran' — header `X-MBX-USED-WEIGHT-1M` co san trong MOI response nhung khong duoc doc",
        "guard": "`exchange.weight_used(headers)` doc `X-MBX-USED-WEIGHT-1M` (chu thuong/hoa, rac -> 0) + `exchange.throttle_seconds(used, limit=2400, pct=0.75)` tra so giay can nghi; `fetch_ohlcv` (duong nang nhat, moi cap moi vong) doc header cua chinh lan goi vua roi va `time.sleep` cho het phut khi >= 75% tran. Cua so vua reset (<=1s) thi khong nghi. Test chot: doc header, nguong 75%, thieu du lieu (0/limit=0) thi khong lam gi",
        "files": ["exchange.py", "tests/test_exchange_errors.py"],
        "tests": ["test_exchange_errors.py::TestTaiTrongIp::test_doc_header_weight",
                  "test_exchange_errors.py::TestTaiTrongIp::test_nguong_nghi_75_phan_tram",
                  "test_exchange_errors.py::TestTaiTrongIp::test_thieu_du_lieu_thi_khong_lam_gi"],
    },
    {
        "code": "B-063", "kind": "van-hanh", "seen": "19/11/2026",
        "title": "Cong cu cham `-1003` chi IN ra loi, khong GHI `api_ban.json` ⇒ lan sau van goi tiep va ban dai them",
        "symptom": "Do that 19/11 11:19: `arm_protection.py --target live` (chi doc) cham `-1003` bao 'banned until 1795064337331' (11:59) nhung `logs/api_ban.json` van ghi 11:18:36 ⇒ guard `ban_until()` (B-059) tuong 'het ban' ⇒ cong cu/nguoi van goi tiep ⇒ Binance cong gio tiep. Chi `turbo_demo` biet ghi file nay",
        "guard": "`exchange.save_api_ban(base, until)` (ghi nguyen tu, **chi tang** moc) + `exchange.note_error_ban(base, err)` (di qua `classify_error`, chi ghi khi `code=API_BAN`); `tools/orders_audit.py` va `arm_protection.py` goi o MOI duong loi API (fetch_positions / create_order) — dat lenh ma cham ban thi **dung ngay** (`return 1`), khong goi tiep. Test chot: loi ban -> file co moc ms->giay, moc cu hon khong ghi de; loi thuong -> KHONG tao file",
        "files": ["exchange.py", "tools/orders_audit.py", "arm_protection.py", "tests/test_exchange_errors.py"],
        "tests": ["test_exchange_errors.py::TestGhiMocBanTuCongCu::test_loi_ban_thi_ghi_va_chi_tang",
                  "test_exchange_errors.py::TestGhiMocBanTuCongCu::test_loi_thuong_khong_tao_file"],
    },
    {
        "code": "B-064", "kind": "im-lang", "seen": "19/11/2026",
        "title": "Che do tai khoan doi (hedge <-> one-way) nhung cache `_hedge` giu VINH VIEN ⇒ moi lenh vao va moi lenh SL/TP deu `-4061`, vi the LIVE khong co bao ve",
        "symptom": "Do that 19/11 12:35 (LIVE): **22 lenh `-4061 Order's position side does not match user's setting` trong 1 vong** (1000000MOG, APT, ARB, CFX, CKB, ENA, FIL, GRASS...), `orders_snapshot`: 3 vi the / **0 lenh bao ve**. `hedge_mode()` chi hoi san DUNG 1 LAN dau roi cache mai ⇒ tai khoan bi doi sang one-way (hoac nguoc lai) la bot gui `positionSide` sai vinh vien, ke ca lenh SL/TP ⇒ khong bao gio tu arm lai duoc",
        "guard": "`hedge_mode(ttl=300)` cache co HAN (het 300s la hoi lai) + `_invalidate_hedge()`; `market_entry` va `stop_tp_orders` bat `-4061` ⇒ xoa cache, tinh lai `_pos_side()` va **thu lai dung 1 lan**; nhanh fallback ben trong (`closePosition` <-> `reduceOnly`) **khong duoc nuot `-4061`** (truoc day nuot ⇒ khong bao gio retry). Test chot: vao lenh 4061 -> goi 2 lan va lan 2 KHONG co `positionSide`; SL/TP 4061 -> arm lai duoc; cache con han thi khong hoi lai, het TTL thi hoi lai",
        "files": ["exchange.py", "tests/test_exchange_errors.py"],
        "tests": ["test_exchange_errors.py::TestDoiCheDoTaiKhoan::test_vao_lenh_gap_4061_thi_doi_che_do_va_thu_lai",
                  "test_exchange_errors.py::TestDoiCheDoTaiKhoan::test_arm_sltp_gap_4061_thi_doi_che_do_va_thu_lai",
                  "test_exchange_errors.py::TestDoiCheDoTaiKhoan::test_cache_co_ttl"],
    },
    {
        "code": "B-065", "kind": "van-hanh", "seen": "19/11/2026",
        "title": "`arm_protection` dat SL/TP sai che do (thieu `positionSide` khi HEDGE) va dem lenh bang `fetch_open_orders()` ⇒ 0 lenh dat duoc ROI dat TRUNG",
        "symptom": "Do that 19/11 12:56 LIVE: 4/4 lenh arm that bai `-4061` (tai khoan `dualSidePosition=True` nhung tool gui `reduceOnly`); sua xong thi 13:02 `VI THE: 3 | LENH TREO: 0` du XRP/SOL **da co 2 lenh** (Binance de lenh dieu kien o Algo Order API, `fetch_open_orders()` khong thay) ⇒ dat them 1 SL + 1 TP nua ⇒ **2 cap trung** (phai `--dedupe` huy 4 lenh)",
        "guard": "Tool hoi `fapiPrivateGetPositionSideDual()`: HEDGE ⇒ `positionSide` (KHONG `reduceOnly`), ONE-WAY ⇒ `reduceOnly`; dem lenh bang `orders_audit.algo_orders()` (gop Algo API) nen khong dat trung. Them `--default-sl-pct` / `--default-tp-pct` de bao ve vi the MO TAY khong co trong `managed_state` (do that: BTC 0.001 ~90 USDT nam tran, da dat SL 6%)",
        "files": ["arm_protection.py", "tests/test_arm_protection.py"],
        "tests": ["test_arm_protection.py::TestArmProtectionLive::test_live_arm_can_yes_live",
                  "test_arm_protection.py::TestArmProtectionLive::test_dang_bi_chan_thi_khong_goi_api"],
    },
    {
        "code": "B-066", "kind": "van-hanh", "seen": "19/11/2026",
        "title": "`live_ready.py` cham diem LIVE bang journal TESTNET ⇒ ket luan NGUOC nhau (TESTNET 'CHUA HOAN THANH' vs LIVE 'HOAN THANH')",
        "symptom": "Do that 19/11: chay `python live_ready.py` (khong co tham so instance) bao `PF($) 30 ngay [lenh BOT] = 0,426 < 1,1` va 'CHUA HOAN THANH' — trong khi doc dung journal LIVE (`perf_report --instance live --bot-only`) cung ky la **PF($) 1,172, PF(R) 1,166, n_bot=616**. Nguyen nhan: `live_ready.py` hard-code `--journal logs/journal.jsonl` (TESTNET) ⇒ tu van 'LIVE da san sang?' bang so cua tai khoan demo, va **lap lai o moi lan kiem tra**",
        "guard": "`live_ready.journal_for(instance)` (cung quy uoc `tools/perf_report.journal_for`) + `--instance {testnet,live}` (mac dinh testnet, giu hanh vi cu) + `--journal` de ghi de. Test chot: testnet -> `logs/journal.jsonl`, live -> duong dan co `atb-live`, va `main(--instance live)` goi `check(journal_path=...)` dung file",
        "files": ["live_ready.py", "tests/test_live_ready.py"],
        "tests": ["test_live_ready.py::TestDocDungSoCuaInstance::test_testnet_la_journal_goc",
                  "test_live_ready.py::TestDocDungSoCuaInstance::test_live_doc_journal_cua_atb_live",
                  "test_live_ready.py::TestDocDungSoCuaInstance::test_tham_so_instance_chon_dung_file"],
    },
    {
        "code": "B-067", "kind": "rui-ro", "seen": "19/11/2026",
        "title": "Nhom `strategy=NONE` + `setup_type=BOS_UP/BOS_DOWN` (pha vung KHONG retest) lo tien o CA HAI instance ma van duoc vao lenh",
        "symptom": "Do that (journal, chi lenh BOT): LIVE `NONE`+`BOS_UP` n=46 PF 0.67 **-26,61 USDT**, `BOS_DOWN` n=37 PF 0.53 **-27,43**; TESTNET n=78/74 PF 0.91/0.67 (-74 USDT). Tuc la: da pha vung nhung `classify_strategy` khong tra `B_BREAKOUT_RETEST` (thieu retest/vol-confirm) ⇒ score la ly do DUY NHAT de vao ⇒ duoi gia. `NONE` chiem 440/618 lenh LIVE (71%) nen chi rieng nhom nay keo PF($) xuong ~0,12",
        "guard": "`strategy.is_chase_entry(strat, bos, retest, vol_confirm)` (thuan, test duoc) + cong tac `CHASE_GATE` (mac dinh BAT); `turbo_demo` tra `SKIP_CHASE` voi `reason_code=BREAKOUT_CHASE` TRUOC khi vao lenh. Do lai tren journal: LIVE PF($) **1,172 -> 1,289** (+192,15 USDT thay vi +138,11), TESTNET **1,014 -> 1,049** (+109,47 thay vi +35,29)",
        "files": ["strategy.py", "config.py", "turbo_demo.py", "reason_codes.py",
                  "tests/test_exchange_errors.py"],
        "tests": ["test_exchange_errors.py::TestChaseGate::test_bos_ma_khong_retest_la_duoi_gia",
                  "test_exchange_errors.py::TestChaseGate::test_co_setup_ro_thi_khong_chan",
                  "test_exchange_errors.py::TestChaseGate::test_co_xac_nhan_thi_khong_chan",
                  "test_exchange_errors.py::TestChaseGate::test_bos_none_thi_khong_chan",
                  "test_exchange_errors.py::TestChaseGate::test_cong_tac_trong_config"],
    },
    {
        "code": "B-068", "kind": "rui-ro", "seen": "19/11/2026",
        "title": "Chu ky ban IP lap lai: 2 instance cung 1 IP quet 40 cap moi vong, va quet NGAY sau restart / ngay sau khi ban het han",
        "symptom": "Do that 19/11 (LIVE): `api_ban.json` 11:18:36 -> bi cong len 11:59 (mot request doc), roi 20:30 (vong quet 40 cap ngay sau restart luc 18:31); trong ngay LIVE gan nhu khong quet duoc vong nao ⇒ **khong tu dat lai duoc SL/TP** (2-3 vi the nam tran). Tai trong 1 phut/IP cua Binance la 2400 weight; 40 cap x (OHLCV + ctx) x 2 instance + hoi dong + cong cu cung IP ⇒ cham tran, va moi request trong luc bi chan lai **cong gio**",
        "guard": "`scan_plan.pick_scan_batch(symbols, batch, round_idx, must_include)` chia cap thanh TUNG DOT quay vong (vi the dang mo luon duoc quet) + `scan_plan.warmup_seconds()` do tre vong quet dau tien sau restart / sau khi ban het han. `.env`: LIVE `SCAN_BATCH=12`, `SCAN_WORKERS=4`; TESTNET `SCAN_BATCH=20`, `SCAN_WORKERS=6`; ca hai `SCAN_WARMUP_SEC=120` (0 = tat). Uoc tai: ~150-200 weight/phut thay vi ~600-900 ⇒ con du dia cho hoi dong + cong cu. Test chot: batch 0/lon ⇒ lay het, quay vong phu het danh sach sau n vong, must_include khong bi cat, khong trung lap, batch rac -> lay het; warmup: vong dau = N, sau ban = N/2, con lai = 0",
        "files": ["scan_plan.py", "turbo_demo.py", "config.py", "tests/test_scan_plan.py"],
        "tests": ["test_scan_plan.py::TestChiaDotQuet::test_batch_0_hoac_lon_hon_thi_lay_het",
                  "test_scan_plan.py::TestChiaDotQuet::test_moi_vong_dung_so_luong_va_quay_vong",
                  "test_scan_plan.py::TestChiaDotQuet::test_vi_the_dang_mo_luon_duoc_quet",
                  "test_scan_plan.py::TestChiaDotQuet::test_khong_trung_lap_trong_1_ket_qua",
                  "test_scan_plan.py::TestChiaDotQuet::test_batch_rac_thi_lay_het",
                  "test_scan_plan.py::TestDoTreKhoiDong::test_vong_dau_va_ngay_sau_ban",
                  "test_scan_plan.py::TestDoTreKhoiDong::test_cau_hinh_0_hoac_rac_thi_khong_cho"],
    },
    {
        "code": "B-069", "kind": "rui-ro", "seen": "20/11/2026",
        "title": "`arm_protection.py --arm` dat SL/TP VO DIEU KIEN ⇒ dat TRUNG tren LIVE (7 vi the x 2 chan = 14 lenh)",
        "symptom": "20/11 12:5x: che do doc in dung `LENH TREO: 15` (moi vi the 2 lenh) nhung `--arm --yes-live` van dat them 14 lenh ⇒ 6 vi the con lai bi **4 lenh bao ve/vi the** (STOP_MARKET=14, TAKE_PROFIT_MARKET=13), 3 lenh MO COI (BTC/ETH da dong), phai chay `orders_audit --dedupe` (huy 15) + `--cancel-orphans` (huy 2) de gom lai. Nguy co that: SL/TP trung ⇒ dong vi the som hon du kien, kho dem lai PnL, va moi lan arm lai them 1 lop lenh",
        "guard": "`arm_protection.missing_legs(existing, sl, tp)` (ham THUAN) tinh chan CON THIEU theo LOAI lenh (`STOP_MARKET`/`STOP`/`STOP_LOSS`/`TRAILING_STOP_MARKET` = da co SL; `TAKE_PROFIT_MARKET`/`TAKE_PROFIT`/`TAKE_PROFIT_LIMIT` = da co TP; lenh `LIMIT`/khong type KHONG tinh la bao ve; gia <= 0 ⇒ bo qua chan do). `--arm` chi dat chan con thieu, vi the du bao ve in `-> KHONG dat them`. Da chay lai tren LIVE sau khi va: 0 lenh dat them",
        "files": ["arm_protection.py", "tests/test_arm_protection.py"],
        "tests": ["test_arm_protection.py::TestMissingLegs::test_chua_co_lenh_nao_thi_dat_ca_hai",
                  "test_arm_protection.py::TestMissingLegs::test_da_co_sl_thi_chi_dat_tp",
                  "test_arm_protection.py::TestMissingLegs::test_da_co_tp_thi_chi_dat_sl",
                  "test_arm_protection.py::TestMissingLegs::test_du_ca_hai_thi_khong_dat_them",
                  "test_arm_protection.py::TestMissingLegs::test_bien_the_ten_loai_va_chu_thuong",
                  "test_arm_protection.py::TestMissingLegs::test_lenh_khac_loai_khong_duoc_tinh_la_bao_ve",
                  "test_arm_protection.py::TestMissingLegs::test_gia_0_thi_bo_qua_chan_do"],
    },
    {
        "code": "B-070", "kind": "rui-ro", "seen": "21/11/2026",
        "title": "`close_dust.py --apply` khong dong duoc vi the bui SAT NGUONG: lenh NANG < minNotional ⇒ `-4164`",
        "symptom": "Do that TESTNET 21/11: NEAR SHORT qty=1.0 (=2.87 USDT), can them 3.13 USDT de len 6 ⇒ Binance tra `-4164 Order's notional must be no smaller than 5` va vi the bui **khong bao gio dong duoc** (van nam do, khong co SL/TP vi duoi minNotional). 3 vi the khac (0.00-0.01 USDT) dong duoc binh thuong — loi chi lo ra khi bui nam trong khoang ~minNotional/2",
        "guard": "`close_dust.add_order_usdt(need, min_notional)` = `max(need, min_notional)`: san kiem tra notional cua **chinh lenh nang**, khong chi cua vi the sau khi nang. Sau khi lam tron theo step, `close_one` con kiem lai `qty*price >= minNotional`; neu thieu thi nang them 1 buoc (x1.5, toi da 3 lan); van thieu ⇒ **khong dat lenh** va bao ro `step qua lon, phai dong tay` (truoc day dat lenh va an `-4164`)",
        "files": ["tools/close_dust.py", "tests/test_close_dust.py"],
        "tests": ["test_close_dust.py::TestChonBui::test_lenh_nang_phai_dat_min_notional",
                  "test_close_dust.py::TestDongMotViThe::test_bui_sat_nguong_van_dong_duoc",
                  "test_close_dust.py::TestDongMotViThe::test_apply_nang_roi_dong_toan_bo",
                  "test_close_dust.py::TestDongMotViThe::test_step_qua_lon_thi_bao_ro_chu_khong_dat_lenh"],
    },
    {
        "code": "B-071", "kind": "rui-ro", "seen": "22/11/2026",
        "title": "Doc bao ve SL/TP loi (API/Algo) bi coi la \"khong co bao ve\" ⇒ bot dat TRUNG cap SL/TP thu 2",
        "symptom": "Do that LIVE 22/11 23:37: ETH/USDT co **4 lenh bao ve** (2 SL + 2 TP, tong 12 lenh cho 5 vi the) trong khi `arm_protection.py` da va (B-069) va bot dung `cancel_first=True`. Nguyen nhan: `algo_orders()` nuot loi doc Algo API rồi tra `[]`, `fetch_protection()` vi the tra `{sl: None, tp: None}`, `_rearm_missing()` ket luan \"thieu bao ve\" va dat lai voi `cancel_first=False` ⇒ moi lan doc loi la them 1 cap (cham tran stop-order, va SL/TP cu van nam do co the kich hoat sai)",
        "guard": "`algo_orders(symbol, raise_on_error=False)` bao loi khi nguoi goi can biet · `fetch_protection()` them khoa **`unknown`** = \"KHONG DOC DUOC\" (fetch_open_orders loi hoac algo loi) va chi dat `unknown=True` khi THIEU thong tin (thay du SL+TP thi khong can) · `turbo_demo._rearm_missing()` gap `unknown` ⇒ **khong huy, khong dat them**, log WARNING va thu lai vong sau. Don trang thai: `orders_audit --target live --dedupe` (12→10 lenh, `KET LUAN: gon`)",
        "files": ["exchange.py", "turbo_demo.py", "tests/test_orders_audit.py", "tests/test_p0_safety.py"],
        "tests": ["test_orders_audit.py::TestExchangeAlgo::test_algo_loi_thi_bao_unknown",
                  "test_orders_audit.py::TestExchangeAlgo::test_algo_loi_nhung_thay_du_sl_tp_thi_khong_unknown",
                  "test_orders_audit.py::TestExchangeAlgo::test_open_orders_loi_thi_bao_unknown",
                  "test_orders_audit.py::TestExchangeAlgo::test_algo_orders_raise_on_error",
                  "test_orders_audit.py::TestExchangeAlgo::test_dry_run_khong_goi_san",
                  "test_p0_safety.py::TestRearmBaoVe::test_doc_bao_ve_loi_thi_khong_arm_lai"],
    },
    {
        "code": "B-072", "kind": "rui-ro", "seen": "23/11/2026",
        "title": "Vị thế \"NỬA BẢO VỆ\" (còn 1 chặn SL hoặc TP) không bao giờ được đặt chặn còn thiếu",
        "symptom": "Đo thật LIVE 23/11 10:55: `arm_protection.py --target live` → SOL/USDT có **1 lệnh** (4 vị thế khác 2), `orders_audit`: `STOP_MARKET=4, TAKE_PROFIT_MARKET=5` ⇒ SOL thiếu 1 chặn. `_rearm_missing()` chỉ xử lý khi **thiếu cả hai** (`if prot['sl'] and prot['tp']` ngược lại `continue`) nên chặn thiếu nằm lại VĨNH VIỄN; `stop_tp_orders()` cũng luôn đặt **cả hai**, nên không có cách nào chỉ vá 1 chặn mà không huỷ chặn tốt (huỷ rồi đặt thất bại = vị thế trần)",
        "guard": "`exchange.stop_tp_orders(..., legs=(\"tp\",))` — chỉ đặt chặn được yêu cầu (`_arm_protection` bỏ qua chặn không có trong `legs`; mặc định vẫn cả 2) · `turbo_demo._rearm_missing()` tính `half = (\"tp\",) if có SL else ((\"sl\",) if có TP else None)` ⇒ đặt **đúng chặn thiếu** với `cid_prefix=\"fix\"`, `cancel_first=False` (không huỷ chặn còn lại) · `arm_protection.py` chế độ đọc in `<-- THIEU SL/TP` + tổng kết \"N vị thế chỉ còn MỘT chặn\" thay vì chỉ đếm số lệnh",
        "files": ["exchange.py", "turbo_demo.py", "arm_protection.py", "tests/test_p0_safety.py",
                  "tests/test_orders_audit.py"],
        "tests": ["test_p0_safety.py::TestRearmBaoVe::test_con_mot_chan_thi_dat_dung_chan_thieu",
                  "test_p0_safety.py::TestRearmBaoVe::test_con_tp_thi_chi_dat_sl",
                  "test_p0_safety.py::TestRearmBaoVe::test_thieu_ca_hai_thi_dat_ca_hai",
                  "test_orders_audit.py::TestExchangeAlgo::test_stop_tp_orders_legs_chi_dat_chan_duoc_yeu_cau",
                  "test_orders_audit.py::TestExchangeAlgo::test_stop_tp_orders_khong_co_legs_thi_dat_ca_hai"],
    },
    {
        "code": "B-073", "kind": "rui-ro", "seen": "26/11/2026",
        "title": "ADOPT ghi `OPEN` lặp cho CÙNG một vị thế ⇒ journal đầy `OPEN` \"mồ côi\" (sai mọi bộ đếm)",
        "symptom": "Đo thật LIVE 26/11 09:25: `journal.jsonl` có **721 OPEN / 747 CLOSE** nhưng `positions.py` báo 8 (rồi 59) `OPEN` chưa CLOSE, `live_ready.py`/`live_guard.py` cảnh báo mỗi lần chạy. Nguyên nhân: `position_sync.adopt()` chạy lại **mỗi lần restart** và **mỗi `ADOPT_EVERY_ROUNDS`**, mỗi lần lại `journal_fn(event=OPEN, adopted=True)` cho cùng vị thế (B-050) ⇒ ETH 0.016 @1708.79 có **7 bản ghi** 24-25/11, XRP 7.3 @0.9362 có 6, SOL 0.09 @71.82 có 5. Hệ quả: `n`/`PF`/`WR` bị pha loãng, cổng `live_ready` giữ cảnh báo vĩnh viễn, `positions.py` báo sai số vị thế \"mồ côi\"",
        "guard": "`journal.pending_keys(path)` (key = cặp + hướng + khối lượng + giá vào, khớp với `CLOSE`) · `position_sync.adopt(..., unclosed_fn=...)`: vị thế **đã có OPEN chưa CLOSE** ⇒ KHÔNG ghi lại, đếm vào `rep['journal_skip']` (lỗi đọc journal ⇒ ghi như cũ, không chặn nhầm) · `turbo_demo._open_keys()` cache theo `(path, mtime)` nên mỗi vòng adopt chỉ đọc journal 1 lần · dọn lịch sử: `tools/journal_fix.py --apply` thêm `void: true` (có backup, **không xoá**) và `monitor_report.load_journal` bỏ qua bản ghi `void` ⇒ mọi báo cáo tự sạch",
        "files": ["journal.py", "monitor_report.py", "position_sync.py", "turbo_demo.py",
                  "tools/journal_fix.py", "tests/test_journal_void.py"],
        "tests": ["test_journal_void.py::TestFindDuplicateOpens::test_hai_open_cung_gia_va_mot_close_bi_coi_la_trung",
                  "test_journal_void.py::TestFindDuplicateOpens::test_hai_vi_the_that_khac_gia_khong_bi_danh_dau",
                  "test_journal_void.py::TestFindDuplicateOpens::test_vi_the_con_mo_chi_giu_ban_ghi_cu",
                  "test_journal_void.py::TestFindDuplicateOpens::test_hai_ban_ghi_sat_nhau_duoi_30s_khong_bi_coi_la_trung",
                  "test_journal_void.py::TestVoidRecords::test_void_ghi_co_void_va_load_journal_bo_qua",
                  "test_journal_void.py::TestVoidRecords::test_dry_run_khong_sua_file",
                  "test_journal_void.py::TestPendingKeys::test_pending_chi_gom_vi_the_chua_dong",
                  "test_journal_void.py::TestPendingKeys::test_ban_ghi_void_khong_duoc_tinh",
                  "test_journal_void.py::TestAdoptKhongGhiLap::test_khi_da_co_open_thi_khong_ghi_them",
                  "test_journal_void.py::TestAdoptKhongGhiLap::test_chua_co_open_thi_van_ghi"],
    },
    {
        "code": "B-074", "kind": "rui-ro", "seen": "26/11/2026",
        "title": "`reconcile` bỏ sót fill cũ ⇒ OPEN không bao giờ có CLOSE (dừng ở cửa sổ 7 ngày rỗng, đòi `entry` lệch ≤ 0,3%)",
        "symptom": "Đo thật LIVE 26/11: `reconcile.py --days 30 --apply` báo `can ghi bu=0` trong khi `positions.py` vẫn còn 1000BONK (19/10), MOG/1000CAT (20/11), AAVE (20-23/11) không có CLOSE. Hai nguyên nhân: (1) `fetch_fills()` `break` ngay khi một cửa sổ 7 ngày trả rỗng ⇒ mọi fill cũ hơn bị bỏ, `fill doc duoc` chỉ 48; (2) `pair_episodes_to_opens()` đòi giá vào lệch ≤ 0,3% nên vị thế ADOPT giữa đời bị coi là lệnh tay (AAVE journal `entry=97.02` vs fill thật `96.48` = 0,56%)",
        "guard": "`fetch_fills()` quét **đủ** mọi cửa sổ 7 ngày trong `--days` (không dừng khi rỗng; chỉ dừng khi lỗi API) · `reconcile.main` mặc định chỉ hỏi fill cho **cặp còn OPEN chưa CLOSE** (`--all-symbols` để quét hết) ⇒ ít weight, không `-1003` · `_loose_pair()` bước 2: cặp + hướng + qty (±2%) + thời gian (±10 phút) + giá vào lệch ≤ 3% và **đúng MỘT** ứng viên ⇒ ghi bù với `recon_src=\"exchange_loose\"` (vẫn lấy `entry`/`sl`/`tp` từ journal, giá thoát từ fill)",
        "files": ["reconcile.py", "tools/journal_fix.py", "tests/test_reconcile_loose.py"],
        "tests": ["test_reconcile_loose.py::TestLoosePair::test_entry_lech_nhe_van_ghep_duoc_va_ghi_dau_loose",
                  "test_reconcile_loose.py::TestLoosePair::test_khop_chinh_xac_van_ghi_dau_exchange",
                  "test_reconcile_loose.py::TestLoosePair::test_nhieu_open_ung_vien_thi_khong_ghep_bua",
                  "test_reconcile_loose.py::TestLoosePair::test_gia_vao_lech_qua_3_phantram_thi_khong_ghep",
                  "test_reconcile_loose.py::TestLoosePair::test_khac_huong_thi_khong_ghep",
                  "test_reconcile_loose.py::TestFetchFillsKhongDungSom::test_cua_so_rong_van_quet_tiep",
                  "test_reconcile_loose.py::TestFetchFillsKhongDungSom::test_loi_api_thi_dung_vong_cua_cap_do"],
    },
    {
        "code": "B-075", "kind": "du-lieu", "seen": "27/11/2026",
        "title": "Gia vao cua lenh quan ly = gia KE HOACH (khong phai gia KHOP) ⇒ moi moc R/BE/partial va cot `r` sai theo",
        "symptom": "Do that LIVE 27/11: `managed_state.json` giu MOG `entry=0.07926` trong khi `fetchPositions` bao `0.07963` (0,47%). Nguon: duong mo lenh tao `ManagedTrade` bang `lv[\"entry\"]` (gia dong cua nen tin hieu) chu KHONG phai gia khop trung binh cua lenh market. `ManagedTrade.risk_per_unit = |entry - initial_sl|` va `r_multiple()` deu lay `entry` nay ⇒ 1R lech cung ti le, partial/BE/trail kich hoat sai moc, cot `r` trong journal lech ⇒ PF/R theo chien luoc bi bop meo",
        "guard": "`position_sync.fill_entry(order)` lay gia khop THAT (`average` -> `avgPrice` -> `price`) · duong mo lenh (`turbo_demo`, `bot.Bot.open`) dung gia do cho `Position`/`ManagedTrade`/`journal OPEN` (san khong tra ⇒ giu gia ke hoach) · `position_sync.sync_entry(mt, entry)` dong bo lai `mt.entry` khi state lech > `ENTRY_RESYNC_PCT` (0,2%), GIU `initial_sl`/`init_qty`, dem vao `rep['entry_fix']` va ghi log (khong sua state trong im lang)",
        "files": ["position_sync.py", "turbo_demo.py", "bot.py", "tests/test_entry_resync.py"],
        "tests": ["test_entry_resync.py::TestFillEntry::test_lay_average_truoc",
                  "test_entry_resync.py::TestFillEntry::test_thieu_average_thi_lay_avgprice",
                  "test_entry_resync.py::TestFillEntry::test_thieu_het_thi_lay_price",
                  "test_entry_resync.py::TestFillEntry::test_response_rong_tra_0",
                  "test_entry_resync.py::TestSyncEntry::test_lech_lon_thi_dong_bo_va_giu_initial_sl",
                  "test_entry_resync.py::TestSyncEntry::test_lech_duoi_nguong_thi_khong_sua",
                  "test_entry_resync.py::TestSyncEntry::test_gia_khong_doc_duoc_thi_bo_qua",
                  "test_entry_resync.py::TestSyncEntry::test_entry_cu_bang_0_thi_gan_moi",
                  "test_entry_resync.py::TestAdoptDongBoEntry::test_state_lech_thi_dong_bo_theo_san",
                  "test_entry_resync.py::TestAdoptDongBoEntry::test_state_khop_thi_khong_dong_bo",
                  "test_entry_resync.py::TestAdoptDongBoEntry::test_chien_luoc_van_song_qua_adopt"],
    },
    {
        "code": "B-076", "kind": "im-lang", "seen": "27/11/2026",
        "title": "Chan OPEN lap cua ADOPT KHONG CHAY: `_open_keys` khong ton tai (`NameError` bi nuot) + so khop TUYET DOI (ca qty)",
        "symptom": "Doc `turbo_demo.adopt_now`: `unclosed_fn=lambda **kw: journal.rec_key(**kw) in _open_keys(cfg)`. `_open_keys` KHONG duoc dinh nghia o bat ky dau (`grep`) va module `journal` con khong duoc import ⇒ moi lan goi deu `NameError`, bi `position_sync.adopt` nuot (`except Exception: dup = False`) ⇒ B-073 **khong co tac dung tren ban that**. Them nua, `rec_key` so khop tuyet doi ca `qty`: vi the da partial (qty giam) hoac gia journal la gia ke hoach (B-075) thi khong bao gio khop ⇒ lai ghi OPEN lan 2",
        "guard": "`turbo_demo._pending_rows(cfg)` (cache theo `(path, mtime)`, tu lam moi khi bot ghi them) + `journal.pending_positions()` (chi cap + huong + gia vao, BO qty) + `journal.matches_pending(rows, ...)` (gia vao lech <= `ADOPT_ENTRY_TOL_PCT` 0,5%; gia khong doc duoc ⇒ coi la khop) · `import journal` o cap module · test `TestTurboDemoWiring` goi THAT `_pending_rows()` nen ham bi xoa/doi ten se do ngay",
        "files": ["journal.py", "turbo_demo.py", "tests/test_entry_resync.py"],
        "tests": ["test_entry_resync.py::TestPendingPositions::test_chi_gom_open_chua_close",
                  "test_entry_resync.py::TestPendingPositions::test_ban_ghi_void_khong_tinh",
                  "test_entry_resync.py::TestMatchesPending::test_gia_ke_hoach_lech_nhe_van_khop",
                  "test_entry_resync.py::TestMatchesPending::test_qty_da_giam_sau_partial_van_khop",
                  "test_entry_resync.py::TestMatchesPending::test_lech_qua_nguong_thi_khong_khop",
                  "test_entry_resync.py::TestMatchesPending::test_khac_huong_thi_khong_khop",
                  "test_entry_resync.py::TestMatchesPending::test_khac_cap_thi_khong_khop",
                  "test_entry_resync.py::TestMatchesPending::test_gia_vao_khong_ro_thi_coi_la_khop",
                  "test_entry_resync.py::TestMatchesPending::test_rong_thi_khong_khop",
                  "test_entry_resync.py::TestTurboDemoWiring::test_pending_rows_ton_tai_va_goi_duoc",
                  "test_entry_resync.py::TestTurboDemoWiring::test_pending_rows_doc_theo_cwd_va_cache_tu_lam_moi"],
    },
    {
        "code": "B-077", "kind": "du-lieu", "seen": "27/11/2026",
        "title": "`match_pairs` ghep CLOSE voi OPEN KHAC HUONG tren cung cap ⇒ bao sai \"OPEN chua co CLOSE\"",
        "symptom": "Do that LIVE 27/11 11:12: `live_guard` canh bao **22 OPEN chua co CLOSE** trong khi `positions.py`/`journal_fix` bao **3** (dung so vi the dang mo). Nguyen nhan: khoa ghep chi la CAP (`pending[pair]`), nen mot lenh CLOSE SHORT lay nham ban ghi OPEN LONG cua cung cap (va nguoc lai) ⇒ OPEN that su da dong bi coi la con mo, con CLOSE bi ghep voi OPEN lech huong ⇒ canh bao sai moi lan chay `live_guard`/`monitor_report`",
        "guard": "`monitor_report._match_key(rec)` = (cap, huong) khi ghep; journal CU khong ghi `direction` (mot phia) van co duong lui: OPEN khong huong ghep theo cap, CLOSE khong huong cuu theo cap (FIFO theo `ts`); `match_pairs` van giu invariant `open.ts <= close.ts`",
        "files": ["monitor_report.py", "tests/test_monitor_report.py"],
        "tests": ["test_monitor_report.py::TestMatchPairsTheoHuong::test_close_short_khong_lay_open_long",
                  "test_monitor_report.py::TestMatchPairsTheoHuong::test_cung_huong_van_ghep_fifo",
                  "test_monitor_report.py::TestMatchPairsTheoHuong::test_ban_ghi_cu_khong_co_huong_van_ghep",
                  "test_monitor_report.py::TestMatchPairsTheoHuong::test_close_cu_thieu_huong_van_ghep_open_co_huong"],
    },
    {
        "code": "B-078", "kind": "du-lieu", "seen": "27/11/2026",
        "title": "`journal.pending_*` dem THO `so OPEN - so CLOSE` theo cap+huong ⇒ vi the DANG MO bi coi la da dong, ADOPT ghi `OPEN` lap",
        "symptom": "Journal LIVE 27/11 co 3 ban ghi `OPEN` luc 11:12 (ETH `1705.46` / XRP `0.9621` / SOL `70.11`) trung voi vi the VAN DANG MO. Chay lai `journal.pending_positions` tren journal truoc 11:12: 71 dong nhung KHONG co dong nao cua 3 vi the do — ca 3 deu `LONG`/`SHORT` ma lich su cap do co nhieu CLOSE hon OPEN (CLOSE ghi bu cua `reconcile`, dong tay, OPEN bi void o B-073) ⇒ bo dem ra so AM ⇒ `matches_pending` tra False ⇒ `position_sync.adopt` ghi `OPEN` lan nua moi lan restart",
        "guard": "`journal._unclosed_opens(opens, closes)` ghep TUNG CAP BAN GHI: moi CLOSE chi 'an' mot OPEN cung cap + huong + gia vao lech <= `ADOPT_ENTRY_TOL_PCT` (0,5%), `open.ts <= close.ts` va lech <= `CLOSE_MAX_LAG_SEC` (30 ngay); CLOSE thua bi bo qua nen khong keo vi the that xuong · `pending_keys()` va `pending_positions()` deu di qua ham nay",
        "files": ["journal.py", "tests/test_entry_resync.py"],
        "tests": ["test_entry_resync.py::TestPendingKhongDemTho::test_close_thua_khong_keo_open_that_xuong",
                  "test_entry_resync.py::TestPendingKhongDemTho::test_close_cung_gia_vao_moi_khep_open",
                  "test_entry_resync.py::TestPendingKhongDemTho::test_close_truoc_open_khong_khep",
                  "test_entry_resync.py::TestPendingKhongDemTho::test_pending_keys_cung_khong_dem_tho",
                  "test_entry_resync.py::TestPendingKhongDemTho::test_open_cu_qua_lau_khong_ghep_close_moi"],
    },
    {
        "code": "B-079", "kind": "du-lieu", "seen": "07/12/2026",
        "title": "`learner_refit` đưa lệnh bị kill-switch ép đóng (`FLATTEN`) vào tập train ⇒ dạy learner \"cách bot chết\", không học setup nào tốt",
        "symptom": "Đo thật TESTNET 07/12/2026 trên `logs/journal.jsonl`: `FLATTEN` = **2352/3597** bản ghi CLOSE (WR 45%, tổng **−1077 USDT**) — tức phần lớn mẫu là vị thế bị cắt cưỡng ép, không phải kết quả của setup. Nhãn learner theo TIỀN (`pnl>0`, B-032) nên các lệnh cắt giữa đường mang pnl âm dương ngẫu nhiên vào fit. Hệ quả đo được: fit trên 1064 lệnh ghép cho log-loss holdout **0.7569 vs base-rate 0.7295** (thua), `--tune` walk-forward cũng thua (0.7309) và bị đẩy tới `best_k=1` ở LIVE ⇒ mọi kết luận \"learner không có edge\" bị nhiễm mẫu rác",
        "guard": "`learner_refit.EXCLUDE_EXIT_REASONS = frozenset({\"FLATTEN\"})` — `load_pairs(journal, exclude_reasons=..., stats=...)` bỏ CLOSE có `reason` nằm trong danh sách (vẫn **tiêu thụ** bản ghi OPEN để không lệch ghép cặp), `refit_one` trả thêm `n_excluded` + `excluded_reasons`, `print_report` in số bị loại, CLI `--exclude-reasons` (rỗng = tái lập dữ liệu cũ để so với số liệu 28/10 trong CONTEXT/REPO_IDEAS). Đo lại sau lọc: mẫu thật còn **767** (loại 299), base rate train 73% vs holdout 50%, vẫn thua (0.8307 vs 0.8149) ⇒ **lọc làm phép đo trung thực, không tạo ra edge**",
        "files": ["tools/learner_refit.py", "tests/test_learner_refit.py"],
        "tests": ["test_learner_refit.py::TestLoaiExitBiEpBuoc::test_mac_dinh_loai_FLATTEN_va_dem_du_cong_bang",
                  "test_learner_refit.py::TestLoaiExitBiEpBuoc::test_FLATTEN_che_tin_hieu_va_loai_ra_thi_hoc_lai_duoc",
                  "test_learner_refit.py::TestLoaiExitBiEpBuoc::test_refit_one_bao_cao_n_excluded",
                  "test_learner_refit.py::TestLoaiExitBiEpBuoc::test_exclude_reasons_rong_tai_lap_duoc_du_lieu_cu"],
    },
    {
        "code": "B-080", "kind": "du-lieu", "seen": "07/12/2026",
        "title": "B-034 vá một nửa: khối `refit` sống qua học online nhưng nói về model **tại lúc refit**, không phải model **đang chạy** ⇒ bằng chứng holdout giả",
        "symptom": "Đo thật LIVE 07/12/2026 `../atb-live/logs/learner.json`: `refit.neutral=true` (nghĩa là `w` phải = 0, không chặn ai) nhưng thực tế **16/20 trọng số ≠ 0**, `b=0.6328`, `n=458`, lần học cuối **30/11 01:17**. B-034 (01/11) chỉ làm `save()` giữ khoá lạ, nên khối `refit` nằm lại im lặng trong khi SGD đã dựng lại một model KHÁC ⇒ mọi kết luận derived (BLOCKED_LEARN, cổng `council_eval --ready`, `selfops` refit, `--authority`) đều dựa trên bằng chứng sai; TESTNET cùng bệnh: `neutral=false, logloss 0.717 vs 0.7184` thắng 0.0014 nhưng `w≠0` do học lại",
        "guard": "`learner_refit` ghi thêm mốc vào khối `refit`: **`w_norm`** (chuẩn L2 của trọng số vừa kiểm định), **`n_at_refit`**, `excluded_reasons`, `ts` · `learner.OnlineLearner.refit_drift()` (hàm THUẬN, chỉ đọc) trả `{known, neutral_claim, w_norm_now, w_norm_refit, n_since, drifted, warn}`: không có `refit` ⇒ báo \"chưa kiểm định\"; có mốc ⇒ báo drifted khi `‖w‖ ≥ max(LEARNER_DRIFT_WARN_ABS=0.15, ratio × mốc)` (model trung tính dùng floor tuyệt đối vì mốc = 0); file cũ thiếu `w_norm` ⇒ vẫn bắt được qua mâu thuẫn `neutral=true` + `‖w‖>0` · `status.py` mục 4 in `CANH BAO (B-080)`",
        "files": ["learner.py", "tools/learner_refit.py", "status.py", "tests/test_learner_persist.py",
                  "tests/test_learner_refit.py"],
        "tests": ["test_learner_persist.py::TestPhatHienTrongSoTroi::test_khong_co_refit_thi_bao_chua_kiem_dinh",
                  "test_learner_persist.py::TestPhatHienTrongSoTroi::test_trung_tinh_that_khong_bao",
                  "test_learner_persist.py::TestPhatHienTrongSoTroi::test_bao_khi_SGD_dung_lai_model_sau_refit_trung_tinh",
                  "test_learner_persist.py::TestPhatHienTrongSoTroi::test_file_cu_khong_co_moc_w_norm_van_bat_duoc_bang_neutral",
                  "test_learner_persist.py::TestPhatHienTrongSoTroi::test_model_thang_doi_chut_it_khong_bao",
                  "test_learner_persist.py::TestPhatHienTrongSoTroi::test_hoc_online_khong_lam_mat_moc_w_norm",
                  "test_learner_persist.py::TestPhatHienTrongSoTroi::test_khong_no_khi_du_lieu_rac",
                  "test_learner_refit.py::TestLoaiExitBiEpBuoc::test_write_luu_moc_w_norm_va_n_at_refit"],
    },
    {
        "code": "B-081", "kind": "van-hanh", "seen": "07/12/2026",
        "title": "`learner_refit --write` backup vào CÙNG tên `.bak-refit` ⇒ lần write sau đè lần trước, mất luôn đường lui và mất bằng chứng để đo phản chứng",
        "symptom": "Chạy `--write` hai lần trong cùng buổi 07/12/2026 trên TESTNET: `logs/learner.json.bak-refit` đang là bản **trước refit** (`b=0.4182`, `n=799`, chính là bộ trọng số drift đã sinh **1897 `BLOCKED_LEARN`** / 45 `OPENED`) bị ghi đè thành bản đã trung tính (`b=0.592542`, `n=851`, `w=0`) ⇒ (a) tài liệu coi `.bak-refit` là \"đường lui\" (`AGENTS.md`, `REPO_IDEAS.md:958`) nhưng nó không còn là trạng thái ban đầu; (b) **không đo được phản chứng** \"nhóm lệnh bị cổng chặn có phải lệnh lỗ không\" vì trọng số lúc chặn đã mất. LIVE tái hiện cùng lỗi từ 28/10: `../atb-live/logs/learner.json.bak-refit` mang dấu **28/10 13:29** (tức bản SAU lượt refit đầu), không phải trước refit",
        "guard": "`learner_refit.backup_learner(lp, keep=BACKUP_KEEP_DEFAULT=5)`: backup **có timestamp** `learner.json.bak-refit-<YYMMDD-HHMMSS>` (trùng giây thì thêm hậu tố `+N`, không bao giờ đè); `.bak-refit` chỉ tạo **nếu chưa tồn tại** để giữ đúng đường lui đầu tiên và tương thích tài liệu cũ; dọn chỉ các bản timestamp già hơn `keep` (`--keep-backups 0` = giữ hết), không đụng `.bak-refit`/`.bak-b032`; `refit_one` trả `rep[\"backup\"]={timed, legacy_created, pruned, keep}` và `print_report` in đường dẫn backup thật",
        "files": ["tools/learner_refit.py", "tests/test_learner_refit.py"],
        "tests": ["test_learner_refit.py::TestBackupKhongBiGhiDe::test_hai_lan_write_giu_du_cac_moc",
                  "test_learner_refit.py::TestBackupKhongBiGhiDe::test_legacy_bak_refit_khong_bi_ghi_de",
                  "test_learner_refit.py::TestBackupKhongBiGhiDe::test_keep_backups_don_dung_so_ban",
                  "test_learner_refit.py::TestBackupKhongBiGhiDe::test_khong_co_learner_cu_thi_khong_co_backup"],
    },
    {
        "code": "B-082", "kind": "im-lang", "seen": "07/12/2026",
        "title": "Lỗi xác thực HTTP (401/403) của hội đồng bị VỨT thân phản hồi ⇒ journal chỉ có `ERR`, không có mã AUTH, người vận hành không biết phải sửa gì",
        "symptom": "Đo 07/12/2026: seat `qwencloud/qwen3.8-27b` trả **401 Unauthorized** sau ~0.7s từ `https://ap-southeast-1.maas.qwencloudapi.com/compatible-mode/v1/chat/completions` (mạng OK, credential bị từ chối) nhưng phiếu chỉ hiện 'hòa'. Kiểm chứng lại 09/12 bằng chính hàm thuần túy: `classify_provider_error(1, '401 Client Error: Unauthorized for url: …')` = **ERR** (cả với rc=401), `reason_codes.normalize('', note)` = **''** (không có mã nào; `reason_codes.py` grep `AUTH|401` = 0 kết quả). `note` bị cắt 120 ký tự trong khi URL dài 103 ký tự ⇒ chuỗi thực tế dừng ở `…/compatible-mode/v1/ch`, **thân phản hồi của gateway bị vứt** tại `raise_for_status()`. Hệ quả: hội đồng khai 5 model nhưng chỉ 4 phiếu, không dòng log nào nói 'lỗi xác thực'",
        "guard": "`agents._raise_http(r)`: giữ NGUYÊN loại `requests.exceptions.HTTPError` + `response` (để `_is_transient_error` vẫn đúng: 429/5xx retry, 401/403 không retry) nhưng message thành `HTTP <code>: <thân phản hồi ≤200 ký tự>` — mã + lý do nằm TRƯỚC nên sống sót qua ngưỡng cắt 120 của `note`; đối tượng giả lập/Proxy ném lỗi không phải HTTPError hoặc thân rỗng → giữ nguyên lỗi cũ. `classify_provider_error` nhận `AUTH` cho cả dạng cũ (`401 Client Error`) lẫn dạng mới (`HTTP 401:`) và thân gateway (`Invalid API-key provided`). `reason_codes.PROVIDER_AUTH` (nhóm `tool`) + hint đặt TRƯỚC `invalid → DATA_INVALID` để journal/eval đếm được bằng máy. KHÔNG đổi hành vi trading: phiếu vẫn fail-open NO_OPINION",
        "files": ["agents.py", "reason_codes.py", "tests/test_council_auth_breaker.py"],
        "tests": ["test_council_auth_breaker.py::TestLoi401KhongBiVut::test_401_giu_ma_va_than_phan_hoi",
                  "test_council_auth_breaker.py::TestLoi401KhongBiVut::test_ly_do_song_sot_qua_nguong_cat_120",
                  "test_council_auth_breaker.py::TestLoi401KhongBiVut::test_provider_that_bai_401_mang_theo_ly_do",
                  "test_council_auth_breaker.py::TestLoi401KhongBiVut::test_phan_loai_AUTH_ca_dang_cu_lan_dang_moi",
                  "test_council_auth_breaker.py::TestLoi401KhongBiVut::test_journal_co_ma_PROVIDER_AUTH",
                  "test_council_auth_breaker.py::TestLoi401KhongBiVut::test_401_khong_retry_429_va_5xx_van_retry"],
    },
    {
        "code": "B-083", "kind": "du-lieu", "seen": "07/12/2026",
        "title": "2 instance `AgentBudget` cùng ghi 1 file state, `save()` ghi NGUYÊN dict ⇒ xóa `disabled_by` / lùi `errors_by` của nhau, cầu dao không bao giờ đếm đủ ngưỡng",
        "symptom": "Đo 07/12/2026 trên `logs/agent_state.json`: `errors=0`, `disabled=''` trong khi `errors_by.qwencloud=1` ⇒ tưởng cầu dao hỏng. Đọc code 09/12 mới rõ: `disabled=''` là **thiết kế** (`note()` chỉ đặt `disabled` toàn cục khi `provider==''`), nhưng `multi_model_council` tạo **2 instance** cùng trỏ `state_path` (`budget` vòng 1 + `hard_budget` vòng ngân sách) và vòng 2 dùng lại `budget` cũ; `save()` ghi nguyên dict nên snapshot cũ **xóa dấu tắt/lùi bộ đếm** của instance kia. Cộng thêm read-modify-write không khóa giữa các luồng của `_run_round` ⇒ mất increment. Mutation check 09/12: hoàn tác `_sync` thì 4 test chết (ghi đè `disabled_by`, lùi `errors_by`, mất increment khi 8 luồng × 5 lỗi, `can_spend` không thấy cầu dao của instance khác). **Lỗ hổng còn sót sau bản vá đầu (Challenger 09/12, đã đo thật)**: `save()` nuốt `OSError` (vd file bị lock trên Windows) trong khi file cũ VẪN hợp lệ → `_sync()` nạp bản cũ khác rỗng rồi ghi đè bộ đếm RAM: 3 lỗi + 1 lần ghi hỏng làm `errors_by` kẹt ở 2, provider KHÔNG bị tắt dù `max_errors=3` — fail-open trên chính thiết bị an toàn",
        "guard": "`agents._STATE_LOCK = threading.RLock()` (khóa CHUNG mọi instance) + `AgentBudget._sync()` = **đọc lại state từ file dưới khóa rồi mới mutate**; `note`/`disable`/`enable` nằm trọn trong khóa (read-modify-write nguyên tử), `can_spend`/`snapshot` gọi `_sync` nên thấy dấu tắt của instance khác; `_roll` cũng dưới khóa. `self.path = str(path)` — trước đây `path` là `Path` thì `self.path + '.tmp'` = TypeError bị `save()` nuốt im lặng ⇒ state không xuống file (lộ ra khi bắt đầu đọc lại file; đã có test thật truyền `Path`). `_sync` FAIL-SAFE: `_load()` trả `{}` (file hỏng/mất) thì GIỮ bộ đếm trong bộ nhớ, không biến 'mất file' thành 'chưa có lỗi nào'. **Vá thêm theo phản biện Challenger 09/12**: `save()` đặt cờ `_dirty` khi ghi thất bại; `_sync` lúc `_dirty` phải gọi `_merge(disk)` (đếm lấy MAX, `disabled_by` lấy UNION, `disabled` giữ phía đang tắt) thay vì gán đè — vì file CŨ vẫn hợp lệ nên nhánh `if fresh` sẽ xóa mất bộ đếm vừa tăng trong RAM. Sang ngày mới vẫn reset, `enable()` vẫn xóa cả cầu dao toàn cục lẫn theo provider (test regress giữ nguyên hành vi cũ)",
        "files": ["agents.py", "tests/test_council_auth_breaker.py"],
        "tests": ["test_council_auth_breaker.py::TestCauDaoKhongGhiDeNhau::test_instance_cu_khong_xoa_disabled_by",
                  "test_council_auth_breaker.py::TestCauDaoKhongGhiDeNhau::test_errors_by_khong_bi_lui",
                  "test_council_auth_breaker.py::TestCauDaoKhongGhiDeNhau::test_song_song_khong_mat_increment",
                  "test_council_auth_breaker.py::TestCauDaoKhongGhiDeNhau::test_can_spend_thay_cau_dao_cua_instance_khac",
                  "test_council_auth_breaker.py::TestCauDaoKhongGhiDeNhau::test_path_la_Path_van_ghi_duoc_file",
                  "test_council_auth_breaker.py::TestCauDaoKhongGhiDeNhau::test_file_hong_khong_xoa_dem_loi",
                  "test_council_auth_breaker.py::TestCauDaoKhongGhiDeNhau::test_save_that_bai_khong_mat_dem_loi",
                  "test_council_auth_breaker.py::TestCauDaoKhongGhiDeNhau::test_merge_giu_dau_tat_cua_instance_khac"],
    },
    {
        "code": "B-084", "kind": "ai", "seen": "07/12/2026",
        "title": "Provider **1 seat** không bao giờ bị pause/log vì guard `len(models) < 2` ⇒ seat chết nằm mãi trong roster, hội đồng khai N model nhưng chỉ M phiếu",
        "symptom": "`qwencloud` chỉ có đúng 1 model (`AGENT_COUNCIL_QWENCLOUD=qwen3.8-27b`, đo 09/12). `_mark_provider_exhausted` bỏ qua mọi nhóm `< 2` model ⇒ seat 401 không bị pause, không có dòng log nào, vẫn được hỏi mỗi vòng và thoái hóa thành 'hòa' — đúng lớp 'hội đồng nói dối' đã hệ thống hóa ở B-053 nhưng chưa chặn được trường hợp 1 seat. Guard `< 2` vốn hợp lý (1 model 'không có ý kiến' thật không phải provider chết) nên KHÔNG được bỏ hẳn",
        "guard": "`agents._seat_call_failed(decisions, models)`: chỉ coi là lỗi gọi khi `note` chứa dấu hiệu THẬT do máy ghi (`loi provider:` của `AgentLayer.vote`, `loi luong:` của `_run_round`), không suy đoán từ văn bản tự do của model. Guard thành `if len(models) < 2 and not _seat_call_failed(...): continue` ⇒ 1 seat chết vì lỗi gọi bị pause + log (và `_provider_blocked` lọc khỏi roster), còn 1 model abstain thật vẫn được bỏ qua như cũ; nhóm ≥2 model giữ nguyên hành vi",
        "files": ["agents.py", "tests/test_council_auth_breaker.py"],
        "tests": ["test_council_auth_breaker.py::TestProviderMotSeatKhongBiBoRoi::test_mot_seat_loi_401_bi_chan",
                  "test_council_auth_breaker.py::TestProviderMotSeatKhongBiBoRoi::test_mot_seat_abstain_that_thi_khong_bi_chan",
                  "test_council_auth_breaker.py::TestProviderMotSeatKhongBiBoRoi::test_loi_luong_cung_bi_chan",
                  "test_council_auth_breaker.py::TestProviderMotSeatKhongBiBoRoi::test_nhieu_seat_van_nhu_cu"],
    },
    {
        "code": "B-085", "kind": "du-lieu", "seen": "23/12/2026",
        "title": "Phí tính trên LÃI/LỖ thay vì trên NOTIONAL ⇒ phí ≈ 0, mọi PF/E(R)/backtest đẹp hơn thật",
        "symptom": "`trade_result` nhân `rem *= (1 - 0.001)`. Đo LIVE 23/12: |gross − pnl| / notional trung vị **0,001%** (phí thật 0,10%). Lệnh thua còn được làm lỗ nhỏ đi. Lệnh bot LIVE từ mốc tách (n=208): PF($) journal **1,44** → trừ phí đúng **1,01**. Cùng công thức nằm ở phần chốt sớm (`manage`), `reconcile.build_close` và do đó cả `backtest.py`",
        "guard": "`trade_mgmt.leg_fee(entry, qty)` = 0,1% × notional, dùng ở cả 3 nơi · CLOSE ghi thêm trường `fee` · bản ghi CŨ (thiếu `fee`) được `monitor_report.net_close` trừ phí lúc ĐỌC, file journal không bị sửa",
        "files": ["trade_mgmt.py", "reconcile.py", "bot.py", "monitor_report.py", "tests/test_fee_and_halt.py"],
        "tests": ["test_fee_and_halt.py::TestPhiTrenNotional::test_phi_bang_0_1_phan_tram_notional_ca_lai_lan_lo",
                  "test_fee_and_halt.py::TestPhiTrenNotional::test_hoa_von_theo_gia_la_LO_phi",
                  "test_fee_and_halt.py::TestPhiTrenNotional::test_chot_mot_phan_khong_tinh_phi_hai_lan",
                  "test_fee_and_halt.py::TestBaoCaoTrungThuc::test_ban_ghi_cu_duoc_tru_phi_va_ban_moi_thi_khong"],
    },
    {
        "code": "B-086", "kind": "rui-ro", "seen": "23/12/2026",
        "title": "Kill-switch trip NGAY TRONG `_monitor()` không được lưu ⇒ supervisor bật lại sau 15s và bot trade tiếp",
        "symptom": "TESTNET 23/12: 05:23:51 trip `5 consecutive losses` → 05:23:55 thoát → 05:27:25 mở 4 lệnh mới; `risk_state.json` vẫn `tripped=false, trip_ts=0`. P0-2 (01/10) chỉ vá nhánh `mng['tripped']`, còn nhánh `mng['fatal']` `break` mà không lưu; test cũ chỉ kiểm `save_state` nên không thấy. Code LIVE giống hệt",
        "guard": "`turbo_demo.halt_on_fatal()` lưu `risk_state` + `managed_state` TRƯỚC khi flatten và lưu lại trong `finally` ⇒ flatten ném lỗi vẫn giữ trip; vòng lặp chính chỉ thoát qua hàm này",
        "files": ["turbo_demo.py", "tests/test_fee_and_halt.py"],
        "tests": ["test_fee_and_halt.py::TestTripSongQuaRestart::test_trip_trong_monitor_duoc_luu",
                  "test_fee_and_halt.py::TestTripSongQuaRestart::test_flatten_nem_loi_van_da_luu",
                  "test_fee_and_halt.py::TestTripSongQuaRestart::test_da_luu_TRUOC_khi_flatten",
                  "test_fee_and_halt.py::TestTripSongQuaRestart::test_vong_lap_chinh_dung_ham_nay"],
    },
    {
        "code": "B-087", "kind": "du-lieu", "seen": "23/12/2026",
        "title": "Báo cáo LIVE lẫn lệnh demo chép lúc tách instance, và lệnh LÃI bị ghi `won=false`",
        "symptom": "Đo 23/12: **442/827** CLOSE của `atb-live/logs/journal.jsonl` trùng y nguyên journal TESTNET (trước 11/10), mang **+122,11** trong **+126,34 USDT** ⇒ `live_ready`/`live_guard` LIVE xanh giả. `won` gán theo LÝ DO thoát ⇒ **86** (LIVE) + **266** (TESTNET) lệnh lãi bị tính là thua",
        "guard": "`monitor_report.load_journal` bỏ bản ghi trước `.split_ts` cạnh journal và đặt `won` theo tiền sau phí; `perf_report` dùng cùng luật; `reconcile`/`journal_fix` đọc `raw=True`. CHỈ lớp báo cáo: `won` cấp cho kill-switch không đổi",
        "files": ["monitor_report.py", "tools/perf_report.py", "reconcile.py", "tools/journal_fix.py", "tests/test_fee_and_halt.py"],
        "tests": ["test_fee_and_halt.py::TestBaoCaoTrungThuc::test_bo_lenh_demo_truoc_moc_tach",
                  "test_fee_and_halt.py::TestBaoCaoTrungThuc::test_lenh_lai_dong_bang_SL_tinh_la_THANG",
                  "test_fee_and_halt.py::TestBaoCaoTrungThuc::test_perf_report_dung_cung_luat",
                  "test_fee_and_halt.py::TestBaoCaoTrungThuc::test_raw_doc_dung_nguyen_van_cho_cong_cu_sua_journal"],
    },
    {
        "code": "B-088", "kind": "van-hanh", "seen": "23/12/2026",
        "title": "`state_sync` kế thừa env của supervisor ⇒ STATE.md của LIVE ghi \"TESTNET (demo)\"",
        "symptom": "`atb-live/STATE.md` 23/12 ghi `TESTNET (demo)`, `LIVE_CONFIRM=False`, risk 0,4% trong khi `.env` LIVE là `BINANCE_TESTNET=false`, risk 0,5%. `spawn_sync_if_due` gọi `Popen` không truyền `env`; `load_dotenv()` không ghi đè biến đã có",
        "guard": "`spawn_sync_if_due` truyền `env=child_env()` (đọc lại `.env` của chính instance, giống tiến trình bot)",
        "files": ["run_forever.py", "tests/test_run_forever_env.py"],
        "tests": ["test_run_forever_env.py::TestSyncKhiConDaThoat::test_state_sync_nhan_env_cua_chinh_instance"],
    },
    {
        "code": "B-089", "kind": "rui-ro", "seen": "23/12/2026",
        "title": "Né cặp của nguồn khác chỉ kiểm MỘT lần đầu vòng và chỉ thấy vị thế, không thấy lệnh chờ",
        "symptom": "Tài khoản LIVE có nguồn khác giao dịch song song (clientOrderId không có tiền tố `glow`). `_external_open` đọc đầu vòng rồi mới fetch/chấm điểm (tới `ROUND_TIMEOUT_SEC`) ⇒ nguồn kia vào lệnh giữa chừng vẫn trùng cặp; lệnh LIMIT chờ của họ không được tính, trong khi `cancel_symbol_orders` hủy MỌI lệnh treo của cặp",
        "guard": "`exchange.foreign_activity(symbol)` kiểm vị thế + lệnh thường + lệnh điều kiện ngay trước `market_entry`; trùng hoặc không đọc được ⇒ `SKIP_OPEN`/`DUP_SYMBOL` và xét cặp kế tiếp. Người vận hành chốt 23/12: để yên nguồn khác, trùng thì vào cặp khác",
        "files": ["exchange.py", "turbo_demo.py", "tests/test_foreign_activity.py"],
        "tests": ["test_foreign_activity.py::TestForeignActivity::test_vi_the_cua_nguon_khac",
                  "test_foreign_activity.py::TestForeignActivity::test_lenh_cho_cua_nguon_khac",
                  "test_foreign_activity.py::TestForeignActivity::test_lenh_cua_bot_thi_khong_tinh",
                  "test_foreign_activity.py::TestForeignActivity::test_khong_doc_duoc_thi_khong_vao",
                  "test_foreign_activity.py::TestVongQuet::test_trung_cap_thi_vao_cap_khac"],
    },
    {
        "code": "B-090", "kind": "du-lieu", "seen": "23/12/2026",
        "title": "Restart ghi OPEN lần 2 (`ADOPT`) khi giá khớp trượt quá 0,5% so với giá kế hoạch",
        "symptom": "TESTNET 23/12 18:12: ADA kế hoạch 0.1322 / sàn 0.1334 (0,91%), ALT 0.0039 / 0.00393 (0,77%) ⇒ `matches_pending` không nhận ra, journal có 2 OPEN cho 1 vị thế (OPEN chưa CLOSE 51 → 53). `sync_entry` còn ghi đè giá kế hoạch trong state nên restart lần sau cũng không so lại được",
        "guard": "So thêm SL GỐC (`initial_sl`, không đổi qua restart/partial): trùng SL gốc ⇒ cùng lệnh. KHÔNG nới `ADOPT_ENTRY_TOL_PCT` (dễ nhận nhầm lệnh khác)",
        "files": ["journal.py", "position_sync.py", "turbo_demo.py", "tests/test_adopt_slippage.py"],
        "tests": ["test_adopt_slippage.py::TestAdoptGiaTruot::test_restart_lan_dau_khong_ghi_lap",
                  "test_adopt_slippage.py::TestAdoptGiaTruot::test_restart_lan_hai_khi_state_da_dong_bo_gia_san",
                  "test_adopt_slippage.py::TestAdoptGiaTruot::test_da_chot_mot_phan_van_khong_ghi_lap",
                  "test_adopt_slippage.py::TestAdoptGiaTruot::test_vi_the_khac_thi_van_ghi",
                  "test_adopt_slippage.py::TestAdoptGiaTruot::test_noi_day_that_co_dung_sl"],
    },
    {
        "code": "B-091", "kind": "rui-ro", "seen": "23/12/2026",
        "title": "Mỗi lệnh thua bị `kill.register_close` đếm 2 lần ⇒ ngưỡng 5 thua liên tiếp trip sớm ở lệnh thứ 3",
        "symptom": "`bot._record_exit()` gọi `self.kill.register_close(...)` khi đóng `EXIT_SL`/`EXIT_TP`/`PARTIAL -2022`, sau đó `turbo_demo.manage_open_positions()` lại gọi `bot.kill.register_close(...)` lần nữa cho cùng lệnh đóng (thêm nữa lệnh thứ 5 gọi `_flatten` trước khi ghi CLOSE).",
        "guard": "`bot._record_exit()` đóng + ghi `CLOSE` trước rồi mới gọi `register_close` và đánh dấu `last_exits[sym]['kill_counted']=True`; `turbo_demo.manage_open_positions()` chỉ gọi `register_close` khi chưa có cờ `kill_counted` (giữ nguyên đếm 1 lần cho `SENT`/`DUST`).",
        "files": ["bot.py", "turbo_demo.py", "tests/test_register_close_dedup.py"],
        "tests": ["test_register_close_dedup.py::TestKhongDemTrungThua::test_mot_lenh_sl_chi_tang_consec_losses_mot_lan",
                  "test_register_close_dedup.py::TestKhongDemTrungThua::test_lenh_sent_hoac_dust_van_duoc_dem_mot_lan",
                  "test_register_close_dedup.py::TestKhongDemTrungThua::test_lenh_thu_nam_ghi_dung_reason_sl_truoc_khi_flatten"],
    },
    {
        "code": "B-092", "kind": "rui-ro", "seen": "23/12/2026",
        "title": "Lệnh thua do SÀN tự khớp SL không được đếm vào chuỗi thua, vị thế biến mất khỏi sổ trong im lặng",
        "symptom": "SL treo trên sàn khớp rồi giá bật lại ⇒ `_monitor` (so giá hiện tại với SL) không thấy; vòng ADOPT định kỳ xoá vị thế khỏi sổ, không ghi `CLOSE`, không đếm; `reconcile` chỉ ghi bù ở lần khởi động sau và cũng không đếm. Đo TESTNET 30 ngày: 9/26 lệnh thua ≥ 0,5 USDT không được đếm (RIVER 23/12 03:44: −4,18 USDT); PENGU sàn đóng 04:32 mà 04:55 bot mới biết",
        "guard": "`position_sync.settle_vanished()` chạy đầu mỗi vòng, TRƯỚC `_monitor`: đủ 3 bằng chứng (hết trong `fetch_positions`, `position_qty` = 0, fill đóng đủ khối lượng) mới ghi `CLOSE` theo giá + giờ khớp thật và đếm 1 lần; thiếu một thì giữ nguyên, vòng sau thử lại. Đóng lúc bot tắt hoặc lọt vào ADOPT: `recover_stale()` ghi bù ngay, `count_recovered()` đếm lệnh trong ngày UTC đúng thứ tự thời gian; sau `--reset` không đếm lại lệnh cũ",
        "files": ["position_sync.py", "turbo_demo.py", "bot.py", "reconcile.py", "tests/test_exchange_exits.py"],
        "tests": ["test_exchange_exits.py::TestSanTuDong::test_river_that_sl_khop_hai_dot_roi_gia_bat_lai",
                  "test_exchange_exits.py::TestSanTuDong::test_nam_lenh_thua_lien_tiep_do_san_dong_thi_trip_va_dong_het",
                  "test_exchange_exits.py::TestSanTuDong::test_hai_lenh_cung_vong_ma_lenh_dau_lam_trip",
                  "test_exchange_exits.py::TestSanTuDong::test_san_loi_hoac_chua_chac_thi_giu_nguyen",
                  "test_exchange_exits.py::TestSanTuDong::test_chua_du_fill_thi_cho_roi_dem_mot_lan",
                  "test_exchange_exits.py::TestSanTuDong::test_khong_lay_nham_fill_cua_lenh_cu",
                  "test_exchange_exits.py::TestGhiBuCoDem::test_dung_thu_tu_voi_lenh_da_ghi",
                  "test_exchange_exits.py::TestCaVongLapChinh::test_san_dong_luc_bot_tat_van_duoc_dem_mot_lan",
                  "test_exchange_exits.py::TestCaVongLapChinh::test_san_dong_giua_luc_quet_ngay_truoc_vong_adopt",
                  "test_exchange_exits.py::TestCaVongLapChinh::test_vua_reset_thi_khong_dem_lai_lenh_cu",
                  "test_exchange_exits.py::TestCaVongLapChinh::test_reset_khi_dang_chi_theo_doi_thi_khong_dem_lenh_cu"],
    },
    {
        "code": "B-093", "kind": "rui-ro", "seen": "23/12/2026",
        "title": "`risk.py --reset` lúc bot đang MONITOR-ONLY không xoá bộ đếm trong RAM ⇒ trip lại ngay sau khi gỡ",
        "symptom": "Người vận hành xoá `risk_state.json` khi bot đang ở `monitor_only_loop`: `load_state` gặp file không tồn tại thì không đổi gì, nên `consec_losses`/`errors`, mốc DD cũ (`start_equity`) vẫn nằm trong RAM; bot quay lại trade rồi trip lại gần như ngay (LIVE 43 USDT đã gặp: reset xong vẫn `tripped`). Sau khi gỡ giữa chừng, `_counted_at`/`_late` cũ còn lại ⇒ lệnh thua trước lúc reset bị đếm lại",
        "guard": "`KillSwitch.clear_after_reset(equity)` xoá `tripped/reason/trip_ts/consec_losses/errors/bot_daily_pnl` và re-baseline `start_equity`/`peak_balance` theo equity vừa đọc từ sàn; `monitor_only_loop` gọi nó khi FILE BỊ XOÁ (sửa tay `tripped=false` thì chỉ `load_state` + giữ bộ đếm); `main()` đặt lại `_counted_at=time.time()` và `_late=[]` khi gỡ giữa chừng (giống lúc khởi động)",
        "files": ["risk.py", "turbo_demo.py", "tests/test_risk_boundaries_b093.py"],
        "tests": ["test_risk_boundaries_b093.py::TestClearAfterReset::test_xoa_sach_bo_dem_va_re_baseline",
                  "test_risk_boundaries_b093.py::TestClearAfterReset::test_sau_reset_5_lenh_nho_moi_moi_trip_lai",
                  "test_risk_boundaries_b093.py::TestClearAfterReset::test_sua_tay_tripped_false_giu_bo_dem",
                  "test_risk_boundaries_b093.py::TestMonitorOnlyReset::test_file_bi_xoa_xoa_sach_bo_dem_va_re_baseline",
                  "test_risk_boundaries_b093.py::TestMonitorOnlyReset::test_sua_tay_tripped_false_giu_bo_dem",
                  "test_risk_boundaries_b093.py::TestMonitorOnlyReset::test_state_van_tripped_thi_khong_go"],
    },
    {
        "code": "B-094", "kind": "rui-ro", "seen": "23/12/2026",
        "title": "Ngưỡng \"lỗ không đáng kể\" cố định 0,5 USDT = 1,2% vốn 43 USDT ⇒ chuỗi 5 lệnh thua không bao giờ đếm",
        "symptom": "`MIN_LOSS_USDT=0.5` coi mọi lệnh lỗ < 0,5 USDT là trung tính. Với LIVE ~43 USDT, lệnh thua điển hình −0,21 USDT (0,5% vốn) không bao giờ tăng `consec_losses` ⇒ kill-switch 5 thua liên tiếp vô hiệu; `SENT` còn ghi cứng pnl=0,0 nên lỗ thật biến mất khỏi sổ",
        "guard": "`risk.effective_min_loss(equity)` = min(`MIN_LOSS_USDT`, max(0,02 USDT, 0,2% equity)): ~0,086 USDT ở 43 USDT, giữ 0,5 USDT từ 250 USDT trở lên, sàn 2 cent để DUST (−0,0011) vẫn trung tính; `register_close`, `settle_vanished` và `count_recovered` đều dùng nó (equity thật, không phải `BALANCE_USDT`); lệnh đóng `SENT` ghi PnL/R/phí thật",
        "files": ["risk.py", "position_sync.py", "turbo_demo.py", "bot.py", "tests/test_risk_boundaries_b093.py"],
        "tests": ["test_risk_boundaries_b093.py::TestEffectiveMinLoss::test_gia_tri_theo_equity",
                  "test_risk_boundaries_b093.py::TestEffectiveMinLoss::test_nam_lenh_thua_021_o_43_usdt_thi_trip",
                  "test_risk_boundaries_b093.py::TestEffectiveMinLoss::test_dust_la_trung_tinh_o_43_usdt",
                  "test_risk_boundaries_b093.py::TestEffectiveMinLoss::test_giu_nguong_05_o_1000_usdt",
                  "test_risk_boundaries_b093.py::TestB094DongBoSan::test_settle_vanished_lo_021_duoc_dem",
                  "test_risk_boundaries_b093.py::TestB094DongBoSan::test_count_recovered_nam_lenh_021_thi_trip",
                  "test_risk_boundaries_b093.py::TestBotWiring::test_sent_ghi_pnl_that_khong_phai_0"],
    },
    {
        "code": "B-095", "kind": "rui-ro", "seen": "23/12/2026",
        "title": "DD ngày tính theo biến động VÍ (nạp/rút/lệnh tay) thay vì lãi/lỗ của BOT ⇒ trip oan hoặc không trip khi bot lỗ thật",
        "symptom": "`daily_dd_pct = (start_equity - equity)/start_equity` lẫn mọi thứ ngoài bot: rút tiền hoặc lệnh tay làm trip oan; nạp thêm tiền che mất lỗ thật của bot (ví tăng ⇒ DD âm ⇒ không bao giờ chạm 2%)",
        "guard": "`KillSwitch.bot_only_dd` (bật từ `KILL_BOT_ONLY_DD`, mặc định true ở `TradingBot`; `KillSwitch()` trần vẫn False để golden/baseline giữ nguyên): DD = −(`bot_daily_pnl` + PnL đang mở của bot)/`base_equity`; `register_close`/`count_recovered` cộng mọi PnL đóng thật đúng 1 lần, `bot.open_bot_pnl()` cộng phần đã chốt (partial) + chưa thực hiện theo giá `_monitor` mới nhất; `bot_daily_pnl` lưu trong `risk_state.json`, chỉ khôi phục khi cùng ngày UTC, xoá khi sang ngày/đổi chế độ/auto-reset/`clear_after_reset`",
        "files": ["risk.py", "bot.py", "config.py", "turbo_demo.py", "tests/test_risk_boundaries_b093.py"],
        "tests": ["test_risk_boundaries_b093.py::TestBotOnlyDD::test_mac_dinh_ban_cu_giu_nguyen",
                  "test_risk_boundaries_b093.py::TestBotOnlyDD::test_bot_only_bo_qua_lo_ben_ngoai",
                  "test_risk_boundaries_b093.py::TestBotOnlyDD::test_trip_khi_bot_lo_dong_du_nguong",
                  "test_risk_boundaries_b093.py::TestBotOnlyDD::test_trip_khi_lo_dang_mo_cong_lo_da_dong",
                  "test_risk_boundaries_b093.py::TestBotOnlyDD::test_nap_tien_lam_vi_tang_van_trip_khi_bot_lo",
                  "test_risk_boundaries_b093.py::TestBotOnlyDD::test_sang_ngay_utc_xoa_pnl_bot",
                  "test_risk_boundaries_b093.py::TestPersist::test_cung_ngay_thi_khoi_phuc",
                  "test_risk_boundaries_b093.py::TestPersist::test_file_ngay_hom_qua_khong_mang_pnl_sang",
                  "test_risk_boundaries_b093.py::TestBotWiring::test_open_bot_pnl",
                  "test_risk_boundaries_b093.py::TestBotWiring::test_step_trip_khi_lo_dang_mo_vuot_tran"],
    },
    {
        "code": "B-096", "kind": "im-lang", "seen": "24/12/2026",
        "title": "Một nguồn tin treo ăn hết ngân sách chung ⇒ mỗi lần đọc được một tập nguồn khác nhau, bộ lọc tin tức đổi hướng chặn liên tục",
        "symptom": "`fetch_rss` đọc LẦN LƯỢT 15 nguồn trong một ngân sách chung 15s; news.un.org lúc nhanh lúc treo ~15s nên 9 nguồn phía sau (Al Jazeera, Google News…) lúc được đọc lúc không. Trong 1158 lệnh OPEN: đọc được 3 nguồn thì điểm giữa −0,02, 5–6 nguồn thì −0,10..−0,13 (ngưỡng chặn ±0,08). Đêm 23–24/12 bộ lọc đổi hướng chặn 21 lần trong 8 giờ (LONG 362 lượt, SHORT 147 lượt), có lúc cách nhau 3 phút. Thêm vào đó 7 nguồn trả 403/404 hoặc không trả lời, GDELT sai cú pháp truy vấn nên chưa từng trả tin nào mà mỗi lần vẫn chờ tới 12s ngay trong `_monitor`; đọc hỏng thì đọc lại cho TỪNG vị thế. Không dòng log nào nói bot đọc được mấy nguồn",
        "guard": "`sentiment.fetch_rss()` đọc SONG SONG, cả lần đọc không quá `SENTIMENT_BUDGET_SEC` (8s), nguồn treo chỉ mất phần của nó; nguồn vừa lỗi dùng tạm tin cũ tối đa 6 giờ, được hỏi lại ngay vòng sau, vẫn lỗi thì nghỉ 10, 20… 60 phút; mất mạng thì giữ điểm cũ và chỉ thử 1 lần mỗi chu kỳ; bỏ nguồn chết + GDELT; mỗi lần đọc ghi `TIN TUC: diem … X/Y nguon … | hong: …`, `WARNING` khi danh sách hỏng đổi; `SentimentResult.ts` cho `freshness`",
        "files": ["sentiment.py", "tests/test_sentiment_feeds.py"],
        "tests": ["test_sentiment_feeds.py::TestDocSongSong::test_mot_nguon_treo_khong_lam_mat_nguon_phia_sau",
                  "test_sentiment_feeds.py::TestDocSongSong::test_cac_nguon_duoc_doc_cung_luc",
                  "test_sentiment_feeds.py::TestDocSongSong::test_ngan_sach_0_van_doc_nhung_khong_vo_han",
                  "test_sentiment_feeds.py::TestNguonTrucTrac::test_nguon_vua_loi_van_dung_tin_da_doc",
                  "test_sentiment_feeds.py::TestNguonTrucTrac::test_nguon_loi_nghi_lau_dan_roi_tu_quay_lai",
                  "test_sentiment_feeds.py::TestNguonTrucTrac::test_nguon_loi_dung_luc_khoi_dong_duoc_thu_lai_vong_sau",
                  "test_sentiment_feeds.py::TestNguonTrucTrac::test_mat_mang_khong_doc_lai_cho_tung_vi_the",
                  "test_sentiment_feeds.py::TestThayDuoc::test_log_ghi_diem_so_nguon_va_nguon_hong",
                  "test_sentiment_feeds.py::TestDanhSachNguon::test_khong_con_cho_gdelt_trong_vong_lap"],
    },
    {
        "code": "B-097", "kind": "du-lieu", "seen": "24/12/2026",
        "title": "Từ khoá tin khẩn cấp khớp theo chuỗi con: \"war\" khớp cả \"Warsh\" ⇒ tin về FED bị chấm như tin chiến tranh",
        "symptom": "`score_text` tìm \"war\" ở bất kỳ đâu trong chữ: Warsh (chủ tịch FED), rewards, toward, warned, warrants, award… đều bị ép xuống ≤ −0,3 và cộng vào số tin khẩn cấp (≥ 20 là chặn LONG). Đo 24/12: 29/94 tin \"khẩn cấp\" là gán nhầm",
        "guard": "`sentiment._URGENT` khớp theo ranh giới TỪ (vẫn nhận warships, wartime, terrorist, rate hikes…); đo lại trên 494 tin thật: bỏ đúng 29 nhãn sai, không mất tin chiến tranh nào",
        "files": ["sentiment.py", "tests/test_sentiment_feeds.py"],
        "tests": ["test_sentiment_feeds.py::TestTinKhanCap::test_chu_chua_war_khong_phai_tin_chien_tranh",
                  "test_sentiment_feeds.py::TestTinKhanCap::test_tin_chien_tranh_that_van_bi_ep_xuong"],
    },
    {
        "code": "B-098", "kind": "du-lieu", "seen": "24/12/2026",
        "title": "Cửa sự kiện kinh tế khớp \"fed\" theo chuỗi con ⇒ thông báo hành chính của Fed chặn lệnh mới dù không có sự kiện nào",
        "symptom": "`news_features` tìm \"fed\" trong 10 tiêu đề ĐẦU, mà 15/20 tin của federalreserve.gov khớp chuỗi này (\"Federal Reserve Board…\"); hễ CoinDesk (nguồn đầu danh sách) hỏng thì 2 tin của Fed lọt vào nhóm này và `econ_event` luôn bật ⇒ `BLOCKED_SENT: econ_event active without vol_confirm`. Restart 24/12 09:19 trúng lúc CoinDesk báo 429: 3 vòng liền chặn 34 lượt, tự hết khi đọc lại được CoinDesk",
        "guard": "`learner._ECON_EVENT` khớp theo ranh giới TỪ; \"Federal Reserve\" không kèm Board/Bank vẫn tính như \"Fed\" vì báo chí viết vậy khi đưa tin lãi suất. Đo trên 390 tin thật: bỏ 10 nhãn (9 thông báo hành chính, 1 bài tra cứu lịch sử lãi suất), không mất tin sự kiện nào",
        "files": ["learner.py", "tests/test_sentiment_feeds.py"],
        "tests": ["test_sentiment_feeds.py::TestCuaSuKienKinhTe::test_tin_khong_phai_su_kien_thi_khong_bat_cua",
                  "test_sentiment_feeds.py::TestCuaSuKienKinhTe::test_su_kien_that_van_bat_cua",
                  "test_sentiment_feeds.py::TestCuaSuKienKinhTe::test_nguon_dau_danh_sach_hong_khong_tu_bat_cua"],
    },
    {
        "code": "B-099", "kind": "du-lieu", "seen": "24/12/2026",
        "title": "Phân tích trên nến sàn DEMO và mỗi chỉ báo là một cửa đặt ngưỡng tay ⇒ vào lệnh không hơn hoà vốn",
        "symptom": "Khối lượng sàn demo không liên quan thị trường thật (24/12: ALT demo 0,115 lần trung bình, thật 8,651), râu nến lệch tới 3,7% ⇒ volume, VWAP, VWMA, mẫu nến là nhiễu. Mô phỏng luật cũ trên nến thật 2024–2026: +0,019R [−0,010; +0,055] mỗi lệnh, không hơn hoà vốn rõ ràng",
        "guard": "`exchange.signal_klines` đọc nến 15m của sàn thật (lệnh vẫn khớp ở demo, SL/TP tính theo giá demo, lệch quá `SIGNAL_MAX_DEV_PCT` thì bỏ qua cặp); `entry_model` cho 46 đại lượng cùng chấm điểm, trọng số học bằng `tools/scorecard_train.py` (từ chối ghi nếu ngoài mẫu không hơn rõ ràng); `ENTRY_SCORECARD=enforce` ⇒ không đồng ý hoặc thiếu dữ liệu thì `SKIP_SCORECARD`",
        "files": ["entry_model.py", "exchange.py", "turbo_demo.py", "tools/scorecard_train.py", "scorecard/entry_scorecard.json", "tests/test_signal_source.py", "tests/test_entry_model.py"],
        "tests": ["test_signal_source.py::TestNenSanThat::test_doc_san_that_va_bo_nen_dang_chay",
                  "test_signal_source.py::TestNenSanThat::test_lan_sau_chi_xin_phan_con_thieu",
                  "test_signal_source.py::TestNenSanThat::test_nghi_lau_qua_thi_lay_lai_tu_dau",
                  "test_signal_source.py::TestNenSanThat::test_loi_thi_nghi_120_giay_va_giu_nen_cu",
                  "test_signal_source.py::TestVongQuet::test_bang_diem_dong_y_thi_vao_va_ghi_nhat_ky",
                  "test_signal_source.py::TestVongQuet::test_bang_diem_khong_dong_y_thi_khong_vao",
                  "test_signal_source.py::TestVongQuet::test_shadow_chi_ghi_khong_chan",
                  "test_signal_source.py::TestVongQuet::test_thieu_du_lieu_thi_chan_chu_khong_cho_qua",
                  "test_signal_source.py::TestVongQuet::test_moi_khoi_dong_lay_them_cap_ngoai_dot_quet",
                  "test_signal_source.py::TestVongQuet::test_sl_tp_tinh_tu_gia_san_demo",
                  "test_signal_source.py::TestVongQuet::test_gia_demo_lech_qua_thi_bo_qua_cap_do",
                  "test_signal_source.py::TestVongQuet::test_go_sai_che_do_thi_bao_loi_chu_khong_im_lang_tat",
                  "test_entry_model.py::TestCungMotChiBao::test_trung_voi_ham_cua_bot",
                  "test_entry_model.py::TestCungMotChiBao::test_khong_nhin_tuong_lai",
                  "test_entry_model.py::TestBangDiem::test_bang_di_kem_dat_kiem_dinh_ngoai_mau",
                  "test_entry_model.py::TestBangDiem::test_bang_hong_thi_bao_loi",
                  "test_entry_model.py::TestBangDiem::test_hai_chieu_doi_xung",
                  "test_entry_model.py::TestBangDiem::test_cham_giong_luc_hoc",
                  "test_entry_model.py::TestBangDiem::test_quyet_dinh",
                  "test_entry_model.py::TestHocBang::test_ket_qua_lenh_mo_phong",
                  "test_entry_model.py::TestHocBang::test_ket_qua_nhieu_thi_tu_choi_ghi",
                  "test_entry_model.py::TestHocBang::test_khong_dat_kiem_dinh_thi_khong_ghi_de"],
    },
    {
        "code": "B-100", "kind": "im-lang", "seen": "24/12/2026",
        "title": "Regime BTC luôn bằng 0 và chốt biến động BTC của kill-switch không chạy, không có cảnh báo nào",
        "symptom": "Vòng quét xin đúng 60 nến 1h của BTC, sàn bỏ nến đang chạy còn 59, `technical_score` cần 60 nên ném lỗi và bị nuốt im lặng. Cả 67 lệnh mở từ 17/11 tới 24/12 đều ghi `btc_regime` = 0, và `bot._btc_atr_pct` không được cập nhật",
        "guard": "`turbo_demo.btc_frames` luôn có hơn 60 nến 1h ĐÃ ĐÓNG (gộp từ nến 15m sàn thật, dự phòng xin 120); lỗi thì ghi `WARNING BTC regime khong tinh duoc`",
        "files": ["turbo_demo.py", "tests/test_signal_source.py"],
        "tests": ["test_signal_source.py::TestVongQuet::test_regime_btc_va_chot_bien_dong_song_lai"],
    },
    {
        "code": "B-101", "kind": "du-lieu", "seen": "24/12/2026",
        "title": "`score100` chấm ngược cho lệnh SHORT: thuận xu hướng thì bị trừ điểm",
        "symptom": "Regime, khung 1h, cấu trúc, mẫu nến và funding được cộng theo chiều LONG cho mọi lệnh. Nhật ký: lệnh thuận cả khung 1h lẫn BTC thì LONG trung bình +31,5 điểm (n=226) còn SHORT −35,7 (n=417). `backtest.py` vốn nhân đúng chiều nên hai bên lệch nhau",
        "guard": "Vòng quét nhân các thành phần có hướng với chiều lệnh trước khi gọi `signal_score_100`, giống `backtest.py`",
        "files": ["turbo_demo.py", "tests/test_signal_source.py"],
        "tests": ["test_signal_source.py::TestVongQuet::test_score100_cong_diem_cho_short_thuan_xu_huong",
                  "test_signal_source.py::TestVongQuet::test_score100_funding_cao_co_loi_cho_short",
                  "test_signal_source.py::TestVongQuet::test_score100_cau_truc_va_mau_nen_giam_co_loi_cho_short"],
    },
    {
        "code": "B-102", "kind": "im-lang", "seen": "24/12/2026",
        "title": "Quét thanh khoản không bao giờ bật, và nếu bật thì cộng ngược dấu khi điểm đang âm",
        "symptom": "`liquidity_sweep` so nến quét với đỉnh/đáy 20 nến có chứa chính nến đó nên điều kiện không thể đúng; `technical_score` lấy dấu theo điểm hiện tại nên quét đỉnh làm SHORT yếu đi",
        "guard": "Đỉnh/đáy lấy từ 20 nến TRƯỚC nến quét; quét đáy luôn +0,08, quét đỉnh luôn −0,08",
        "files": ["indicators.py", "tests/test_signal_source.py"],
        "tests": ["test_signal_source.py::TestChiBaoTinhDung::test_quet_thanh_khoan_bat_duoc",
                  "test_signal_source.py::TestChiBaoTinhDung::test_quet_dinh_tru_diem_quet_day_cong_diem"],
    },
    {
        "code": "B-103", "kind": "rui-ro", "seen": "24/12/2026",
        "title": "Làm tròn 6 số lẻ làm sai ATR của coin giá rất nhỏ ⇒ sai SL/TP và khối lượng",
        "symptom": "BOME giá ~0,00043 nên ATR chỉ còn 1–2 chữ số có nghĩa: sai tới 13,5%, 9 cặp sai hơn 2%",
        "guard": "`indicators._sig` giữ 10 chữ số có nghĩa cho atr, ema50, ema200, macd_hist, vwap",
        "files": ["indicators.py", "tests/test_signal_source.py"],
        "tests": ["test_signal_source.py::TestChiBaoTinhDung::test_coin_gia_rat_nho_khong_bi_lam_tron_sai"],
    },
    {
        "code": "B-104", "kind": "im-lang", "seen": "24/12/2026",
        "title": "Bộ dò nến thiếu luôn báo đủ \"1/1\" từ khi lên pandas 3",
        "symptom": "pandas 3 giữ cột `ts` theo mili giây, code chia như nano giây nên 260 nến dồn về một mốc ⇒ cả 67 bản ghi có `data_gaps` đều là `expected: 1, missing: 0`",
        "guard": "Đổi mốc thời gian qua `indicators.to_epoch_ms` (không phụ thuộc đơn vị của pandas)",
        "files": ["turbo_demo.py", "tests/test_signal_source.py"],
        "tests": ["test_signal_source.py::TestVongQuet::test_nen_thieu_o_giua_bi_phat_hien"],
    },
    {
        "code": "B-105", "kind": "du-lieu", "seen": "24/12/2026",
        "title": "Từ khoá rủi ro vĩ mô/crypto của learner khớp chuỗi con: \"strategy\" có \"rate\", \"Secretary\" có \"sec\"",
        "symptom": "Đo 24/12 trên 72 tiêu đề thật: 15 tiêu đề bị gán sai `macro_risk`/`crypto_risk` ⇒ `news_risk` trừ điểm `score100` vì những tin không liên quan",
        "guard": "`learner._MACRO_RE` / `_CRYPTO_RE` khớp theo ranh giới TỪ (cùng cách với B-097, B-098)",
        "files": ["learner.py", "tests/test_signal_source.py"],
        "tests": ["test_signal_source.py::TestChiBaoTinhDung::test_tu_khoa_tin_tuc_khop_theo_tu"],
    },
    {
        "code": "B-106", "kind": "du-lieu", "seen": "24/12/2026",
        "title": "Nhật ký ghi giá vào lệnh KẾ HOẠCH thay cho giá khớp thật ⇒ kết quả đẹp hơn thực tế",
        "symptom": "Sàn demo trả lệnh market với `average` rỗng nên `OPEN` giữ giá tính trước khi đặt. Đo 24/12: 19/21 lệnh gần nhất ghi giá kế hoạch, giá khớp thật xấu hơn trung bình 0,483% (0,092R); 14 lệnh đã đóng: nhật ký −20,78 USDT, sàn −24,36 USDT chưa trừ phí",
        "guard": "`position_sync.entry_fill` hỏi lại ĐÚNG lệnh vừa gửi (tối đa 3 lần, không bao giờ gửi lệnh, không ném lỗi); không đọc được thì giữ giá kế hoạch và ghi `WARNING GIA KHOP`. Giá khớp thật lệch vài phần nghìn làm lệnh thứ tư (4 × 0,4% = đúng trần 1,6%) luôn bị chặn ⇒ `portfolio.fit_to_cap` thu nhỏ lệnh mới tối đa 10% cho vừa trần, thiếu hơn thì vẫn chặn; trần không đổi",
        "files": ["position_sync.py", "portfolio.py", "turbo_demo.py", "bot.py", "tests/test_entry_resync.py", "tests/test_risk_cap_base.py", "tests/test_signal_source.py"],
        "tests": ["test_entry_resync.py::TestEntryFill::test_hoi_lai_dung_lenh_vua_gui",
                  "test_entry_resync.py::TestEntryFill::test_san_cham_hoac_loi_thi_thu_lai_toi_da_3_lan",
                  "test_entry_resync.py::TestEntryFill::test_moi_khop_mot_phan_thi_doi_khop_het",
                  "test_entry_resync.py::TestEntryFill::test_chay_thu_hoac_khong_co_id_thi_giu_gia_ke_hoach",
                  "test_signal_source.py::TestVongQuet::test_nhat_ky_va_vi_the_ghi_gia_khop_that",
                  "test_signal_source.py::TestVongQuet::test_khong_doc_duoc_gia_khop_thi_giu_gia_ke_hoach_va_canh_bao",
                  "test_signal_source.py::TestVongQuet::test_lenh_thu_tu_co_lai_cho_vua_tran_tong_rui_ro",
                  "test_risk_cap_base.py::TestCoLenhChoVuaTran::test_khop_lech_nho_thi_co_vua_khit_va_khong_vuot_tran",
                  "test_risk_cap_base.py::TestCoLenhChoVuaTran::test_thieu_qua_10_phan_tram_thi_chan_nhu_cu"],
    },
    {
        "code": "B-107", "kind": "van-hanh", "seen": "24/12/2026",
        "title": "Chạy bộ test là ghi đè trạng thái THẬT của bot",
        "symptom": "8 file test ghi thẳng vào `logs/` và `COUNCIL_GAPS.md`. Mỗi lần chạy bộ test trong thư mục bot: sổ \"đã gửi\" của cầu nối Telegram và sổ \"đã báo\" của `watch_regress` bị xoá (cảnh báo cũ gửi lại, câu hỏi cũ không bao giờ tự đóng), nhật ký có thêm phiếu hội đồng giả",
        "guard": "Mọi test ghi vào thư mục tạm; `ops_queue.answer` ghi vết cạnh hàng đợi đang trả lời thay vì theo cwd; `tests/test_zz_khong_ghi_that.py` đặt bẫy (audit hook) và báo lỗi kèm tên test nếu có gì ghi vào thư mục bot",
        "files": ["tools/ops_queue.py", "tests/test_zz_khong_ghi_that.py"],
        "tests": ["test_zz_khong_ghi_that.py::TestKhongGhiThat::test_bay_bat_duoc_moi_kieu_ghi_va_bo_qua_viec_doc",
                  "test_zz_khong_ghi_that.py::TestKhongGhiThat::test_khong_test_nao_ghi_vao_thu_muc_bot"],
    },
    {
        "code": "B-108", "kind": "van-hanh", "seen": "24/12/2026",
        "title": "Hàng đợi câu hỏi đầy cảnh báo cũ: 167 mục trên LIVE, 132 mục là cùng một cảnh báo nhịp tim",
        "symptom": "Chữ ký chống trùng chỉ che thời lượng nên số đếm, pid, phần trăm đổi là thành câu mới, và nó tin `sig` cũ đã lưu. Cảnh báo chỉ tự đóng khi sổ `notified` còn dòng của nó, mà bộ test từng xoá sổ này (B-107). Hai vấn đề cùng loại \"khac\" (provider bị tắt, hết quota) che nhau trong 1 giờ",
        "guard": "`hermes_guards.incident_signature` che cả con số đứng riêng (không đụng `H-20261026-007`, `14/69`, `1000CAT`); `ops_queue.add` tính lại chữ ký từ câu hỏi và gộp câu trùng vào câu cũ nhất (`merged_ids`, trả lời bằng số cũ vẫn được); `watch_regress.notify` đóng theo chính hàng đợi, chưa đọc được lệnh/pid thì giữ câu hỏi; câu gõ tay giữ nguyên con số; không cấp lại số của câu vừa đóng vì Telegram sẽ tưởng đã gửi",
        "files": ["hermes_guards.py", "tools/ops_queue.py", "tools/watch_regress.py", "tests/test_hermes_upgrades.py", "tests/test_watch_regress.py"],
        "tests": ["test_hermes_upgrades.py::TestSafetyAndCronSC::test_sc04_chi_khac_con_so_thi_la_mot_canh_bao",
                  "test_hermes_upgrades.py::TestSafetyAndCronSC::test_sc04_hang_doi_cu_duoc_gop_va_id_khong_bi_cap_lai",
                  "test_hermes_upgrades.py::TestSafetyAndCronSC::test_sc04_cau_go_tay_giu_nguyen_con_so",
                  "test_watch_regress.py::TestCanhBaoAgentHetQuota::test_notify_tu_don_canh_bao_cu_khi_orders_checked_va_sach",
                  "test_watch_regress.py::TestCanhBaoAgentHetQuota::test_lan_quet_sach_va_so_rong_van_don_hang_doi",
                  "test_watch_regress.py::TestCanhBaoAgentHetQuota::test_hai_van_de_loai_khac_khong_che_nhau"],
    },
    {
        "code": "B-109", "kind": "im-lang", "seen": "24/12/2026",
        "title": "Hội đồng AI chạy nền 0 phiếu suốt 17 ngày mà nhịp tim vẫn \"ok\"",
        "symptom": "Đo thật 24/12: từ 08/12 mọi lần hỏi của `ATB-Council` (TESTNET) ra `n=0`, `rule=quorum`. `logs/council_config.json` kê riêng 3 model Copilot và `default_council` lấy 2 model đầu mà không hỏi `_provider_blocked`, trong khi Copilot hết quota tháng và `.env` đã chuyển sang Gemini. Bộ canh chỉ xem tuổi nhịp tim. Phiếu Gemini theo lệnh bị ghi `provider=copilot`",
        "guard": "`council_daemon.default_council` bỏ model của provider đang bị chặn rồi bù bằng `agents._council_models(cfg)`; `watch_regress.council_dry` + `MAX_COUNCIL_DRY`: 3 lần hỏi liên tiếp không đủ phiếu thì báo `hoi dong NEN im lang`; `agents.provider_of` là nơi duy nhất đổi tên model ra provider cho nhật ký",
        "files": ["agents.py", "turbo_demo.py", "tools/council_daemon.py", "tools/watch_regress.py", "tests/test_council_daemon.py", "tests/test_watch_regress.py", "tests/test_agents.py"],
        "tests": ["test_council_daemon.py::TestBoMayHoiDong::test_provider_bi_chan_thi_dung_hoi_dong_dang_song",
                  "test_council_daemon.py::TestBoMayHoiDong::test_giu_model_con_song_roi_moi_bu_cho_du",
                  "test_council_daemon.py::TestBoMayHoiDong::test_provider_khong_bi_chan_thi_giu_dung_danh_sach_khai",
                  "test_watch_regress.py::TestHoiDongNen::test_con_nhip_nhung_khong_du_phieu_thi_bao",
                  "test_agents.py::TestNhanProviderTheoTienTo::test_nhan_dung_theo_tien_to"],
    },
    {
        "code": "B-110", "kind": "du-lieu", "seen": "24/12/2026",
        "title": "Rà soát thay đổi tính cả lệnh mở từ trước khi đổi",
        "symptom": "`review_due.review_one` lọc theo giờ ĐÓNG nên lệnh mở trước mốc đổi, đóng sau, bị tính là kết quả của thay đổi mới. Gặp thật 24/12: ADA, ALGO, ALT mở 23/12, trước bảng điểm, sẽ là những lệnh đầu tiên trong báo cáo 28/12",
        "guard": "`pair_trades` giữ giờ mở (`opened`); cửa sổ mới chỉ nhận lệnh có `opened` từ mốc đổi trở đi, cửa sổ nền giữ nguyên",
        "files": ["tools/review_due.py", "tests/test_review_due.py"],
        "tests": ["test_review_due.py::TestRun::test_lenh_mo_truoc_khi_doi_khong_tinh_la_moi"],
    },
    {
        "code": "B-111", "kind": "im-lang", "seen": "24/12/2026",
        "title": "Hội đồng nền thiếu phiếu nhưng không chỗ nào ghi vì sao model im lặng",
        "symptom": "Vòng 20:29 ngày 24/12 (vòng thật đầu tiên sau B-109) được 1/2 và 0/2 phiếu. Cảnh báo bảo xem `logs/council_outbox.json` nhưng file đó chỉ có phiếu trả về; phải gọi tay từng model mới biết tài khoản Antigravity hết hạn mức (429)",
        "guard": "`multi_model_council` trả thêm `abstain_why` (tên model → lỗi, đã che khóa); `council_daemon.run_cycle` lưu nó vào outbox và `last_results`",
        "files": ["agents.py", "tools/council_daemon.py", "tests/test_agents.py", "tests/test_council_daemon.py"],
        "tests": ["test_council_daemon.py::TestRunCycle::test_ghi_ly_do_khi_model_im_lang",
                  "test_agents.py::TestMultiModelCouncil::test_chay_het_cac_model_va_bo_qua_model_treo"],
    },
    {
        "code": "B-112", "kind": "du-lieu", "seen": "24/12/2026",
        "title": "Bộ đo lệch hỏi người vận hành dựa trên lệnh không phải của bot và trên vài chục mẫu",
        "symptom": "Câu #40 của LIVE báo `rr` thực 2,5 khác khai báo 2,0: 23/25 bản ghi `OPEN` trong cửa sổ là vị thế nhận lại (`adopted`) hoặc đã hủy (`void`), hai lệnh bot tự mở đúng 2,00. Câu #25 của TESTNET báo PSI 10,38 trên 46 mẫu nền / 11 mẫu gần đây: ở cỡ mẫu đó hai mẫu cùng phân phối cũng ra PSI trung vị 4,7, báo động 100% số lần",
        "guard": "`drift_probe.probe_instance` bỏ bản ghi `adopted`/`void`; PSI chỉ tính khi mỗi bên có từ `PSI_MIN_N` = 100 mẫu, ít hơn thì dòng vết ghi `chua du mau`",
        "files": ["tools/drift_probe.py", "tests/test_drift_probe.py"],
        "tests": ["test_drift_probe.py::TestRun::test_khong_tinh_vi_the_nhan_lai_va_ban_ghi_huy",
                  "test_drift_probe.py::TestPSI::test_psi_vai_chuc_mau_thi_khong_ket_luan"],
    },
    {
        "code": "B-113", "kind": "rui-ro", "seen": "24/12/2026",
        "title": "Lệnh CÓ LÃI bị ghi là thua, và ở ví nhỏ bị cộng vào chuỗi 5 lệnh thua của kill-switch",
        "symptom": "`trade_result` gán `won` theo LÝ DO đóng (chỉ TP/TRAIL/BE là thắng) ⇒ **266/3611** `CLOSE` của TESTNET có lãi mà `won=false` (205 FLATTEN, 55 DUST, 5 CLOSE, 1 SL). `register_close` xét `abs(pnl)` ⇒ từ khi `B-094` hạ ngưỡng theo vốn, 3 lệnh DUST lãi 0,17-0,24 USDT ở ví 43 USDT cho chuỗi thua = 3. `entries_gate` coi `won=false` là thua ⇒ 7 lượt từ 26/11 bắt cặp vừa có lãi chờ 60 phút (CAKE +0,38R)",
        "guard": "`trade_result` đặt `won` = `pnl > 0` sau phí (đúng cho mọi nơi ghi). `risk.streak_effect(pnl, ngưỡng)` là luật duy nhất của chuỗi thua, `register_close` và `count_recovered` cùng dùng: lãi từ ngưỡng trở lên xoá chuỗi, lãi hay lỗ nhỏ hơn ngưỡng không đổi chuỗi, lỗ từ ngưỡng trở lên mới đếm. Nơi đọc thẳng file nhật ký (`entries_gate`, `council_evals`, `dashboard_server`) dùng `journal.close_sign`: xét tiền trước vì bản ghi cũ giữ nguyên nhãn sai",
        "files": ["trade_mgmt.py", "risk.py", "journal.py", "bot.py", "position_sync.py", "turbo_demo.py", "entries_gate.py",
                  "council_evals.py", "dashboard_server.py", "tests/test_won_by_money.py"],
        "tests": ["test_won_by_money.py::TestNhanTheoTien::test_dong_co_lai_thi_thang_du_ly_do_la_gi",
                  "test_won_by_money.py::TestNhanTheoTien::test_ghi_bu_tu_san_co_lai_la_thang",
                  "test_won_by_money.py::TestChuoiThua::test_nam_lenh_dust_lai_o_43_usdt_khong_trip",
                  "test_won_by_money.py::TestChuoiThua::test_lai_vai_xu_khong_xoa_chuoi_thua_that",
                  "test_won_by_money.py::TestCaDuongDong::test_dust_co_lai_ghi_thang_va_khong_vao_chuoi_thua",
                  "test_won_by_money.py::TestCaDuongDong::test_kill_switch_dong_het_ghi_dung_lenh_lai_lenh_lo",
                  "test_won_by_money.py::TestCaDuongDong::test_ghi_bu_doc_ban_ghi_cu_theo_tien",
                  "test_won_by_money.py::TestNoiDocNhatKyCu::test_cap_vua_dong_co_lai_khong_phai_cho_60_phut",
                  "test_won_by_money.py::TestNoiDocNhatKyCu::test_bang_diem_hoi_dong_xet_theo_tien",
                  "test_won_by_money.py::TestNoiDocNhatKyCu::test_bang_dieu_khien_xet_theo_tien"],
    },
    {
        "code": "B-114", "kind": "rui-ro", "seen": "26/12/2026",
        "title": "SL/TP của TESTNET chạy theo cú giật giá chỉ có trên testnet",
        "symptom": "26/12 16:51 và 17:03 giá khớp testnet của ADA tụt về 0,1145 và 0,1141 trong một phút, giá mark và sàn thật vẫn 0,1264-0,1270 ⇒ SL 0,1168 chạy oan, sàn từ chối lệnh đóng (`rejectReason`: bộ lọc PERCENT_PRICE), vị thế không có SL trên sàn 2-3 phút; log chỉ có `RE-ARM: dat lai chan thieu (SL)`. Đo 22-27/12 trên 150 cặp: 188 nến 15m có giá khớp lệch giá mark hơn 5%, 0/188 có trên sàn thật",
        "guard": "`PROTECT_TRIGGER=auto` (`exchange.protect_price_type`): TESTNET đặt SL/TP với `workingType=MARK_PRICE`, LIVE giữ `CONTRACT_PRICE`. Monitor của bot xét cùng loại giá (`bot._guard_price`), không đọc được giá mark thì dùng giá khớp chứ không bỏ canh. Giá khớp có thể còn cách SL/TP vài phần nghìn khi giá mark chạm, nên nhãn `SL`/`TP` dùng ngưỡng 0,5% (`EXIT_TOUCH_MARK_PCT`). `arm_protection.py` theo cùng luật",
        "files": ["exchange.py", "bot.py", "position_sync.py", "config.py", "turbo_demo.py", "arm_protection.py", "tests/test_protect_trigger.py"],
        "tests": ["test_protect_trigger.py::TestChonLoaiGia::test_auto_testnet_theo_mark_live_theo_gia_khop",
                  "test_protect_trigger.py::TestLenhTrenSan::test_testnet_dat_ca_sl_va_tp_theo_mark",
                  "test_protect_trigger.py::TestLenhTrenSan::test_live_van_theo_gia_khop",
                  "test_protect_trigger.py::TestLenhTrenSan::test_lan_dat_du_phong_cung_theo_mark",
                  "test_protect_trigger.py::TestMonitorCuaBot::test_gia_khop_giat_xuong_thi_khong_cat_lo_oan",
                  "test_protect_trigger.py::TestMonitorCuaBot::test_gia_mark_cham_sl_thi_van_dong",
                  "test_protect_trigger.py::TestMonitorCuaBot::test_khong_doc_duoc_gia_mark_thi_xet_theo_gia_khop",
                  "test_protect_trigger.py::TestMonitorCuaBot::test_live_chi_nhin_gia_khop",
                  "test_protect_trigger.py::TestNhanLyDoDong::test_khop_cach_sl_tp_03_phan_tram_van_la_sl_tp",
                  "test_protect_trigger.py::TestNoiDay::test_khoi_dong_lai_thi_lenh_cu_duoc_thay_bang_lenh_theo_mark",
                  "test_protect_trigger.py::TestCongCuDatLai::test_testnet_theo_mark_live_theo_gia_khop"],
    },
    {
        "code": "B-115", "kind": "cau-hinh", "seen": "28/12/2026",
        "title": "`KILL_AUTO_RESET_HOURS` đặt bao nhiêu giờ cũng không gỡ được kill-switch",
        "symptom": "Kill-switch ngắt thì bot vào MONITOR-ONLY và ở đó mãi tới khi có người gỡ tay, dù `.env` đặt số giờ. `auto_reset` (có từ 22/10) chỉ được gọi trong `kill.check`, mà `monitor_only_loop` không gọi `check`; `auto_reset_count` trong `risk_state.json` của cả hai bot vẫn là 0",
        "guard": "`monitor_only_loop` tự gọi `auto_reset`, mốc lại theo vốn thật, lưu `risk_state.json` ngay và báo Telegram. Chỉ TESTNET: `bot.py` coi số giờ của LIVE luôn là 0. TESTNET vừa tự gỡ trong 24 giờ thì chốt 2 của `auto_resume_live_when_ready` vẫn coi là chưa sạch",
        "files": ["turbo_demo.py", "bot.py", "config.py", "tools/auto_live_ops.py", "tests/test_p0_safety.py", "tests/test_auto_live_ops.py"],
        "tests": ["test_p0_safety.py::TestMonitorOnly::test_testnet_tu_go_khi_qua_han",
                  "test_p0_safety.py::TestMonitorOnly::test_testnet_chua_het_han_thi_van_ngung",
                  "test_p0_safety.py::TestMonitorOnly::test_live_khong_bao_gio_tu_go_theo_gio",
                  "test_exchange_exits.py::TestCaVongLapChinh::test_bi_ngat_thi_mot_gio_sau_tu_go_va_giao_dich_lai",
                  "test_auto_live_ops.py::TestAutoResumeLiveWhenReady::test_testnet_vua_tu_go_thi_chua_mo_live"],
    },
    {
        "code": "B-116", "kind": "rui-ro", "seen": "28/12/2026",
        "title": "LIVE bị ngắt vì lỗ trong ngày lại được tự gỡ sau 30 phút, lặp nhiều lần trong ngày",
        "symptom": "`auto_resume_live_when_ready` chỉ chặn mở lại cùng một `trip_ts`. Lần ngắt mới có `trip_ts` mới nên qua chốt 1, và mỗi lần gỡ `clear_after_reset` mốc lại vốn đầu ngày ⇒ `MAX_DAILY_LOSS_PCT` hết tác dụng vào những ngày đủ 7 chốt. Thử trong thư mục tạm: 4 lần ngắt cách nhau 30 phút đều được gỡ. Chưa xảy ra thật (tới 28/12 09:27 cả 18 lần chạy đều dừng ở chốt 2)",
        "guard": "Chốt 1 chỉ cho mở khi ngày UTC của `trip_ts` nằm trước ngày UTC hiện tại; không đọc được `trip_ts` thì không mở",
        "files": ["tools/auto_live_ops.py", "tests/test_auto_live_ops.py"],
        "tests": ["test_auto_live_ops.py::TestAutoResumeLiveWhenReady::test_ngat_lai_trong_ngay_thi_doi_sang_ngay_moi",
                  "test_auto_live_ops.py::TestAutoResumeLiveWhenReady::test_khong_ro_luc_ngat_thi_khong_tu_mo"],
    },
    {
        "code": "B-117", "kind": "rui-ro", "seen": "28/12/2026",
        "title": "Sàn không trả số dư thì `BALANCE_USDT` bị dùng làm mốc lỗ ngày và cỡ lệnh",
        "symptom": "`TradingBot` khởi tạo `equity`/`balance` bằng số cấu hình (1000). Lần đọc vốn đầu tiên hỏng thì `adopt_now` và lúc gỡ kill-switch vẫn lấy số đó làm mốc lỗ ngày: TESTNET (vốn ~4.700) bị ngắt lại khi mới lỗ 1,5%, LIVE (~45) có trần lỗ ngày 60 USDT nên coi như không có trần. `turbo_round` cũng tính cỡ lệnh theo 1000. Tìm ra khi diễn tập, chưa thấy xảy ra thật. Khoảng 1% số kỳ đồng bộ có cả 5 lần đọc số dư đều hỏng (TESTNET 37/3.455, LIVE 38/3.374)",
        "guard": "Mọi lần đọc vốn của `turbo_demo.py` đi qua `sync_equity`, chỉ khi đọc được mới đặt `equity_known`. Chưa biết vốn thật thì giữ mốc cũ và không mở lệnh mới (`SKIP_DATA`), vòng sau đọc lại",
        "files": ["turbo_demo.py", "bot.py", "tests/test_risk_boundaries_b093.py", "tests/test_signal_source.py", "tests/test_exchange_exits.py"],
        "tests": ["test_risk_boundaries_b093.py::TestAdoptKhongDocDuocVon::test_sang_ngay_moi_ma_khong_doc_duoc_thi_doi_lan_doc_sau",
                  "test_risk_boundaries_b093.py::TestMonitorOnlyReset::test_san_khong_tra_so_du_thi_giu_moc_cu",
                  "test_risk_boundaries_b093.py::TestMonitorOnlyReset::test_san_khong_tra_so_du_va_chua_co_moc_thi_lan_doc_sau_dat_moc",
                  "test_signal_source.py::TestVongQuet::test_chua_doc_duoc_von_that_lan_nao_thi_khong_mo_lenh",
                  "test_signal_source.py::TestVongQuet::test_da_biet_von_that_thi_mot_lan_doc_hong_khong_chan_lenh",
                  "test_exchange_exits.py::TestCaVongLapChinh::test_luc_bat_len_khong_doc_duoc_von_thi_vong_chinh_dat_moc"],
    },
    {
        "code": "B-118", "kind": "rui-ro", "seen": "28/12/2026",
        "title": "Lệnh đóng hỏng mà bot vẫn xóa sổ sách và hủy SL/TP",
        "symptom": "`_close` xóa vị thế khỏi sổ sách rồi mới gửi lệnh, và hủy hết SL/TP dù lệnh có vào hay không. Đo thật LIVE 20/11 10:28: sàn chặn IP và báo `-4061`, 4 lệnh đóng hỏng nhưng nhật ký vẫn ghi CLOSE với pnl 0; 4 vị thế tiền thật không có SL và không ai quản lý tới 12:12 (1 giờ 44 phút). TESTNET 01/12: ACE cùng kiểu. Từ khi `ADOPT_EXTERNAL_POSITIONS=false`, vị thế bị quên như vậy không bao giờ được nhận lại. Cùng gốc: vị thế bụi bị sàn từ chối đóng vẫn được ghi CLOSE mỗi lần thử; lệnh đóng làm lật chiều để lại vị thế ngược không SL",
        "guard": "`_close` chỉ xóa sổ sách, hủy SL/TP và ghi CLOSE khi sàn xác nhận đã đóng; chưa đóng được thì giữ nguyên và vòng sau thử lại. `-4061` thì đọc lại chế độ tài khoản rồi thử thêm 1 lần, đọc hỏng thì giữ chế độ đã biết. Lật chiều thì đóng lại ngay, đúng 1 lần",
        "files": ["bot.py", "exchange.py", "tests/test_p0_safety.py", "tests/test_always_protected.py"],
        "tests": ["test_always_protected.py::TestDongHongThiVanGiu::test_san_chan_ip_luc_dong_het_thi_giu_so_sach_va_sl",
                  "test_always_protected.py::TestDongHongThiVanGiu::test_cham_sl_ma_lenh_dong_hong_thi_vong_sau_dong_va_ghi_dung_mot_lan",
                  "test_always_protected.py::TestDongHongThiVanGiu::test_mat_tra_loi_nhung_lenh_dong_da_khop_thi_coi_nhu_da_dong",
                  "test_always_protected.py::TestDongHongThiVanGiu::test_khong_doc_lai_duoc_vi_the_thi_giu_roi_vong_sau_ghi_theo_fill",
                  "test_always_protected.py::TestDongHongThiVanGiu::test_san_chi_khop_mot_phan_thi_giu_phan_con_lai",
                  "test_always_protected.py::TestDongHongThiVanGiu::test_nguon_khac_mo_chung_cap_thi_khong_dong_theo",
                  "test_always_protected.py::TestDongHongThiVanGiu::test_san_cap_nhat_vi_the_cham_mot_nhip_thi_van_ghi_da_dong",
                  "test_always_protected.py::TestDongHongThiVanGiu::test_vi_the_da_het_ma_san_tu_choi_lenh_dong_thi_ghi_da_dong",
                  "test_always_protected.py::TestDongHongThiVanGiu::test_lenh_dong_lam_lat_chieu_thi_dong_lai_ngay",
                  "test_always_protected.py::TestDongHongThiVanGiu::test_nho_sai_che_do_tai_khoan_thi_lenh_dong_tu_thu_lai",
                  "test_always_protected.py::TestDongHongThiVanGiu::test_mat_mang_thi_nho_che_do_tai_khoan_da_biet",
                  "test_always_protected.py::TestDongHongThiVanGiu::test_dao_chieu_tin_tuc_ma_khong_dong_duoc_thi_khong_ghi_so",
                  "test_always_protected.py::TestDongHongThiVanGiu::test_san_che_lenh_dong_qua_nho_thi_van_giu_sl",
                  "test_always_protected.py::TestDongHongThiVanGiu::test_bui_chua_dong_duoc_thi_giu_sl_va_chi_ghi_close_khi_dong_that",
                  "test_always_protected.py::TestDongHongThiVanGiu::test_bui_khong_the_dong_thi_thoi_quan_ly_nhung_sl_van_con_tren_san",
                  "test_always_protected.py::TestDongHongThiVanGiu::test_dong_bui_xong_thi_khong_om_phan_cua_nguon_khac",
                  "test_always_protected.py::TestDongHongThiVanGiu::test_khong_dong_duoc_khi_ngat_thi_khoi_dong_lai_van_quan_ly"],
    },
    {
        "code": "B-119", "kind": "rui-ro", "seen": "28/12/2026",
        "title": "Đọc vị thế bị lỗi được hiểu là sàn không còn vị thế nào",
        "symptom": "`fetch_positions` trả danh sách rỗng khi mất mạng, và `adopt_now` coi đó là không còn vị thế ⇒ xóa sạch `managed_state.json`. Đo thật hai lần: LIVE 20/11 10:28:51, 4 vị thế mất sổ sách ngay lúc khởi động lại; TESTNET 29/12 09:58, sàn không trả số dư và vị thế khoảng 3 phút, đúng vòng ADOPT định kỳ, bot quên 4 lệnh đang mở và 7 tiếng sau mới có người thấy. Cùng hậu quả: cặp bị bỏ khỏi danh sách quét thì vị thế đang giữ không được nhận lại; `dust_skip.json` không tự xóa nên vị thế mới trên cặp từng là bụi cũng bị bỏ qua (TESTNET còn 5 cặp như vậy từ 03/12)",
        "guard": "Đọc lỗi thì giữ nguyên sổ sách, báo Telegram 1 lần, không mở lệnh mới và mỗi phút đọc lại. Sàn trả rỗng mà không báo lỗi cũng vậy: vị thế biến mất mà không có lệnh khớp nào đóng nó thì 10 phút sau mới tin, và chỉ khi số dư vẫn đọc được (`unproven_gone`). Chưa được sàn xác nhận là 0 thì giữ cả bản ghi quản lý. `adopt_now` đọc tất cả vị thế rồi lọc theo danh sách quét, file state và sổ sách. Danh sách bụi chỉ có tác dụng khi vị thế còn đúng cỡ bụi",
        "files": ["turbo_demo.py", "position_sync.py", "exchange.py", "tests/test_always_protected.py"],
        "tests": ["test_always_protected.py::TestDocLoiKhongLamQuenViThe::test_doc_loi_luc_khoi_dong_thi_giu_state_va_khong_mo_lenh_moi",
                  "test_always_protected.py::TestDocLoiKhongLamQuenViThe::test_loi_khong_co_noi_dung_van_la_loi",
                  "test_always_protected.py::TestDocLoiKhongLamQuenViThe::test_su_co_29_12_san_hong_dung_vong_adopt_dinh_ky_thi_khong_quen_lenh",
                  "test_always_protected.py::TestDocLoiKhongLamQuenViThe::test_vi_the_bien_mat_khong_dau_vet_thi_10_phut_sau_moi_tin",
                  "test_always_protected.py::TestDocLoiKhongLamQuenViThe::test_san_hong_lau_hon_10_phut_thi_van_khong_tin",
                  "test_always_protected.py::TestDocLoiKhongLamQuenViThe::test_san_dong_luc_bot_tat_thi_co_lenh_khop_nen_tin_ngay",
                  "test_always_protected.py::TestDocLoiKhongLamQuenViThe::test_chua_xac_nhan_da_dong_thi_giu_ca_ban_ghi_quan_ly",
                  "test_always_protected.py::TestDocLoiKhongLamQuenViThe::test_bo_cap_khoi_danh_sach_quet_thi_vi_the_dang_giu_van_duoc_nhan",
                  "test_always_protected.py::TestDocLoiKhongLamQuenViThe::test_danh_sach_bui_cu_khong_lam_roi_vi_the_that",
                  "test_always_protected.py::TestDocLoiKhongLamQuenViThe::test_vi_the_bui_that_van_bi_bo_qua"],
    },
    {
        "code": "B-120", "kind": "rui-ro", "seen": "28/12/2026",
        "title": "Vị thế vừa mở có thể đứng không SL/TP hoặc bị bot quên",
        "symptom": "Lệnh vào khớp rồi bot mới hỏi giá khớp, ghi nhật ký, gửi Telegram, sau đó mới đặt SL/TP; đặt hỏng thì đợi vòng sau (3–5 phút). `managed_state.json` chỉ lưu cuối vòng, nên bot bị tắt giữa chừng là vị thế thành của nguồn khác và không bao giờ có SL/TP. Lệnh vào mất trả lời mà cũng không đọc được vị thế thì bị ghi ORDER_FAILED rồi quên. Đặt SL hết giờ thì đặt thêm kiểu lệnh thứ hai ⇒ trùng SL. `main.py` mở lệnh mà không có vòng canh SL/TP. Hình học 14/69 từng cho TP âm (APR 22/10), sàn không nhận. Tìm ra khi rà code và diễn tập; đường bình thường vẫn tốt: 15 lệnh thật 22–28/12 có SL sau khi khớp 1,3–1,9 giây",
        "guard": "`turbo_demo.open_protected` là đường duy nhất mở lệnh: ghi state trước khi gửi (không ghi được thì không gửi), SL/TP ngay sau khi khớp, thử 3 lượt và chỉ đặt chặng còn thiếu. Sàn không nhận SL thì đóng lệnh ngay, nghỉ mở lệnh mới 30 phút (`NO_SL`, mã `SL_TP_MISSING`). Không rõ kết quả thì đọc lại sàn trước khi mở thêm. Mốc SL/TP ≤ 0 thì không vào lệnh. `main.py` chỉ chạy khi `DRY_RUN=true`",
        "files": ["turbo_demo.py", "exchange.py", "bot.py", "main.py", "reason_codes.py", "tools/learner_refit.py", "tests/test_always_protected.py"],
        "tests": ["test_always_protected.py::TestMoLenhLaCoSlTp::test_ghi_state_truoc_khi_gui_lenh_va_dat_sl_tp_truoc_moi_viec_khac",
                  "test_always_protected.py::TestMoLenhLaCoSlTp::test_bot_bi_giet_ngay_sau_khi_khop_thi_bat_lai_van_la_lenh_cua_bot",
                  "test_always_protected.py::TestMoLenhLaCoSlTp::test_bot_bi_giet_truoc_khi_gui_lenh_thi_khong_con_dau_vet",
                  "test_always_protected.py::TestMoLenhLaCoSlTp::test_dat_sl_hong_thi_thu_lai_ngay_trong_vai_giay",
                  "test_always_protected.py::TestMoLenhLaCoSlTp::test_dat_duoc_sl_nhung_hong_tp_thi_chi_dat_bu_tp",
                  "test_always_protected.py::TestMoLenhLaCoSlTp::test_sl_da_vao_ma_mat_tra_loi_thi_khong_dat_trung",
                  "test_always_protected.py::TestMoLenhLaCoSlTp::test_san_khong_nhan_sl_thi_dong_lenh_ngay_va_nghi_30_phut",
                  "test_always_protected.py::TestMoLenhLaCoSlTp::test_khong_biet_sl_da_vao_chua_thi_khong_dong_oan",
                  "test_always_protected.py::TestMoLenhLaCoSlTp::test_mat_tra_loi_nhung_vi_the_da_mo_thi_ghi_nhan_va_dat_sl_tp",
                  "test_always_protected.py::TestMoLenhLaCoSlTp::test_mat_tra_loi_va_khong_doc_duoc_vi_the_thi_khong_quen",
                  "test_always_protected.py::TestMoLenhLaCoSlTp::test_khong_ghi_duoc_state_thi_khong_gui_lenh",
                  "test_always_protected.py::TestMoLenhLaCoSlTp::test_moc_tp_am_thi_khong_vao_lenh",
                  "test_always_protected.py::TestMoLenhLaCoSlTp::test_san_tu_choi_lenh_vao_thi_khong_de_lai_dau_vet",
                  "test_always_protected.py::TestMoLenhLaCoSlTp::test_san_tu_choi_dung_luc_nguon_khac_vao_cung_cap_thi_khong_nhan_nham",
                  "test_always_protected.py::TestDuongCuChiChayThu::test_main_py_khong_gui_lenh_that"],
    },
    {
        "code": "B-121", "kind": "rui-ro", "seen": "28/12/2026",
        "title": "SL/TP mất hoặc bị vượt qua giữa hai vòng thì đợi hết vòng mới xử lý",
        "symptom": "`PROTECT_CHECK_SEC=60` chỉ là giãn cách tối thiểu; việc soi SL/TP chạy 1 lần mỗi vòng 3–5 phút. `-2021` (giá đã vượt mốc) bị coi là lỗi đặt lệnh và hẹn vòng sau thay vì đóng: TESTNET 7 lần, LIVE 12 lần. Sàn vừa đóng vị thế thì bot vẫn đặt lại SL/TP: TESTNET 4 lần `-4509`. `orders_audit` coi vị thế chỉ còn TP là đã được bảo vệ, và coi vị thế lớn là bụi nếu tên cặp còn trong `dust_skip.json`",
        "guard": "`guarded_sleep` soi SL/TP mỗi 60 giây trong lúc nghỉ giữa hai vòng (cả vòng chỉ quản lý) và gọi vòng mới sớm khi giá đã vượt mốc hoặc sàn vừa đóng vị thế. `-2021` thì xét đóng ngay. Trước khi đặt lại thì hỏi vị thế còn không. `orders_audit` tính là trần khi không có lệnh cắt lỗ",
        "files": ["turbo_demo.py", "tools/orders_audit.py", "tests/test_orders_audit.py", "tests/test_always_protected.py"],
        "tests": ["test_always_protected.py::TestCanhGiuaHaiVong::test_mat_sl_giua_hai_vong_thi_mot_phut_sau_da_co_lai",
                  "test_always_protected.py::TestCanhGiuaHaiVong::test_ngat_giao_dich_van_canh_sl_giua_hai_vong",
                  "test_always_protected.py::TestCanhGiuaHaiVong::test_sl_chi_khop_mot_phan_thi_phan_con_lai_dong_trong_mot_phut",
                  "test_always_protected.py::TestCanhGiuaHaiVong::test_chot_mot_phan_ma_dat_lai_sl_hong_thi_trong_mot_phut_co_lai",
                  "test_always_protected.py::TestCanhGiuaHaiVong::test_san_vua_dong_thi_khong_dat_lai_sl_va_ghi_so_ngay",
                  "test_always_protected.py::TestCanhGiuaHaiVong::test_gia_da_vuot_moc_thi_dong_ngay_trong_vong",
                  "test_always_protected.py::TestCanhGiuaHaiVong::test_doc_vi_the_loi_luc_khoi_dong_thi_vong_lap_tu_doc_lai",
                  "test_always_protected.py::TestCanhGiuaHaiVong::test_ngat_giao_dich_ma_doc_vi_the_loi_thi_cung_tu_doc_lai",
                  "test_always_protected.py::TestCanhGiuaHaiVong::test_dang_bi_chan_ip_thi_khong_goi_san_luc_ngu",
                  "test_always_protected.py::TestCanhGiuaHaiVong::test_khong_giu_vi_the_nao_thi_ngu_khong_goi_san",
                  "test_always_protected.py::TestCanhGiuaHaiVong::test_nhip_tim_luc_canh_giu_nguyen_vong_va_von",
                  "test_orders_audit.py::TestViTheBuiVaTran::test_chi_con_tp_ma_mat_sl_thi_van_la_tran",
                  "test_orders_audit.py::TestViTheBuiVaTran::test_cap_trong_danh_sach_bui_ma_vi_the_lon_thi_van_bao_tran"],
    },
    {
        "code": "B-122", "kind": "rui-ro", "seen": "28/12/2026",
        "title": "LIVE bị interlock chặn thì thoát ngay, bỏ mặc vị thế đang mở",
        "symptom": "`main` gặp interlock chặn giao dịch là thoát, bộ giám sát bật lại liên tục mà không lần nào soi SL/TP hay ghi sổ lệnh sàn vừa đóng. Tìm ra khi rà code; LIVE đang không có vị thế nên chưa thấy xảy ra thật",
        "guard": "`watch_until_flat`: còn vị thế thì tiếp tục quản lý, soi SL/TP và ghi sổ tới khi đóng hết, không mở lệnh mới",
        "files": ["turbo_demo.py", "tests/test_always_protected.py"],
        "tests": ["test_always_protected.py::TestLiveBiChanVanCanhViThe::test_con_vi_the_thi_quan_ly_toi_khi_dong_het",
                  "test_always_protected.py::TestLiveBiChanVanCanhViThe::test_khong_co_vi_the_thi_thoat_nhu_cu"],
    },
    {
        "code": "B-123", "kind": "rui-ro", "seen": "28/12/2026",
        "title": "Chốt một phần xong thì sót đúng 1 hợp đồng không có SL/TP",
        "symptom": "Sàn cắt khối lượng xuống bội số của bước, còn sổ sách trừ số chưa cắt. Đo thật TESTNET 27/12: chốt 30% của 20.833 ALT là 6.249,9, sàn đóng 6.249 ⇒ sàn còn 14.584 mà sổ sách và SL/TP chỉ 14.583. SL/TP khớp xong là còn 1 hợp đồng trần, nhỏ quá nên không lệnh nào đóng được. `dust_skip.json` ghi 20 cặp bị bỏ lại vì phần dư quá nhỏ, 19 cặp dư đúng 1 bước khối lượng. Phần chốt nhỏ hơn 1 bước thì ccxt ném lỗi, bot tính là lỗi API của kill-switch và sổ sách vẫn ghi đã chốt",
        "guard": "Sau khi chốt một phần, sổ sách giảm đúng số sàn đã đóng (`before_qty`/`left_qty`, hoặc `filled`), lãi đã chốt chia lại theo số đó. Lệnh đóng lấy luôn phần lệch nhỏ hơn 1 bước. Phần chốt nhỏ hơn 1 bước thì không gửi lệnh, chỉ dời SL. So với bước bằng `qty_step`, không bằng `quantize_qty` (ccxt ném lỗi khi cắt về 0, hàm đó trả lại nguyên số lẻ)",
        "files": ["bot.py", "exchange.py", "tests/test_always_protected.py"],
        "tests": ["test_always_protected.py::TestDongHongThiVanGiu::test_chot_mot_phan_bi_cat_le_thi_sl_van_phu_het_phan_con_lai",
                  "test_always_protected.py::TestDongHongThiVanGiu::test_san_bao_so_khop_thi_chot_mot_phan_ghi_dung_so_do",
                  "test_always_protected.py::TestDongHongThiVanGiu::test_phan_chot_nho_hon_mot_buoc_thi_chi_doi_sl",
                  "test_always_protected.py::TestDongHongThiVanGiu::test_so_sach_lech_duoi_mot_buoc_thi_dong_het_ca_phan_le",
                  "test_always_protected.py::TestDongHongThiVanGiu::test_phan_cua_bot_con_duoi_mot_buoc_thi_coi_nhu_da_dong",
                  "test_always_protected.py::TestDongHongThiVanGiu::test_khop_gan_het_van_giu_phan_con_lai",
                  "test_always_protected.py::TestDongHongThiVanGiu::test_sl_khop_gan_het_phan_du_qua_nho_thi_van_ghi_lenh_thua"],
    },
    {
        "code": "B-124", "kind": "rui-ro", "seen": "29/12/2026",
        "title": "Nguồn khác vào ngược chiều đúng cặp bot vừa đóng ⇒ bot nhận nhầm, hủy cắt lỗ rồi đóng lệnh của họ",
        "symptom": "SL của bot khớp trên sàn, vài giây sau nguồn khác vào SHORT đúng cặp đó. Sổ sách chỉ so theo tên cặp, không so chiều: khởi động lại thì gắn SL/TP của lệnh LONG cũ cho lệnh SHORT của họ, hủy cắt lỗ của họ, thấy giá đã vượt mốc nên đóng luôn; đang chạy thì đặt lại SL/TP bằng cách hủy hết lệnh treo của cặp, có lúc đóng bớt lệnh của họ. Lệnh thua của bot không được ghi vì `reconcile` thấy cặp còn vị thế là bỏ qua. Chưa thấy xảy ra thật, tìm ra khi dựng lại sự cố B-119; tài khoản TESTNET đang có khoảng 29 vị thế của nguồn khác",
        "guard": "`position_sync.adopt` so cả chiều: ngược chiều với lệnh của bot là của nguồn khác, chỉ dọn sổ sách và hủy đúng lệnh của bot (`exchange.cancel_ids`, theo clientOrderId). `_rearm_missing` kiểm tra `_position_gone` trước khi đặt hoặc hủy lệnh bảo vệ, thấy ngược chiều thì ADOPT đọc lại ngay. `reconcile` chỉ bỏ qua cặp còn vị thế cùng chiều",
        "files": ["position_sync.py", "exchange.py", "turbo_demo.py", "reconcile.py", "tests/test_always_protected.py"],
        "tests": ["test_always_protected.py::TestNguonKhacVaoNguocChieu::test_luc_bot_tat_thi_khoi_dong_lai_khong_nhan_nham",
                  "test_always_protected.py::TestNguonKhacVaoNguocChieu::test_dang_chay_thi_hai_phut_sau_da_don_so_ma_khong_huy_cat_lo_cua_ho",
                  "test_always_protected.py::TestNguonKhacVaoNguocChieu::test_dang_chay_ma_gia_van_duoi_sl_cu_thi_khong_dong_bot_lenh_cua_ho",
                  "test_always_protected.py::TestNguonKhacVaoNguocChieu::test_cap_con_vi_the_ma_san_khong_noi_chieu_thi_chua_ghi_bu",
                  "test_always_protected.py::TestNguonKhacVaoNguocChieu::test_tai_khoan_hai_chieu_thi_van_nhan_dung_phia_cua_bot"],
    },
    {
        "code": "B-125", "kind": "im-lang", "seen": "29/12/2026",
        "title": "Bot quên vị thế đang mở mà không có gì báo, vì nhịp tim và SL/TP trên sàn trông vẫn bình thường",
        "symptom": "TESTNET 29/12 09:58 bot bỏ 4 lệnh đang mở khỏi sổ sách (`B-119`) rồi chạy tiếp như không giữ lệnh nào. Chiều mới thấy khi soi tay, 17:45 mới trả lại được. Trong gần 8 giờ đó 4 lệnh không được chốt lời từng phần, không được dời SL về hòa vốn, và nếu mất SL/TP thì không ai đặt lại. Bộ soi 10 phút một lần chỉ hỏi vị thế có SL/TP trên sàn không; SL/TP vẫn còn nên nó báo sạch",
        "guard": "`orders_audit.forgotten_symbols`: vị thế đang mở có lệnh chờ mã `glow…` (mã riêng của bot) mà `logs/managed_state.json` không ghi. Sổ sách được đọc trước và sau khi gọi sàn để lệnh vừa mở hay vừa đóng không bị báo nhầm; không đọc được thì không kết luận. `watch_regress` báo lên Telegram ngay lần soi đầu (loại `forgotten`), `ops.py`, `harness_audit` và bảng điều khiển cùng hiện. `orders_audit` nêu vị thế thiếu SL/TP và vị thế bị quên trước mọi kết luận khác; trước đây vị thế không có lệnh nào trên sàn được kết luận là sạch. Chỉ báo, không tự nhận lại: cách trả lại sổ sách ở `OPERATIONS.md`",
        "files": ["tools/orders_audit.py", "tools/watch_regress.py", "tools/ops.py", "tools/harness_audit.py",
                  "dashboard_server.py", "dashboard/app.js",
                  "tests/test_orders_audit.py", "tests/test_watch_regress.py", "tests/test_dashboard_server.py"],
        "tests": ["test_watch_regress.py::TestBotQuenViThe::test_su_co_29_12_thi_bao_ngay_lan_soi_dau",
                  "test_watch_regress.py::TestBotQuenViThe::test_bot_dang_quan_ly_binh_thuong_thi_khong_bao",
                  "test_watch_regress.py::TestBotQuenViThe::test_so_sach_doi_dung_luc_dang_doc_san_thi_khong_bao_nham",
                  "test_watch_regress.py::TestBotQuenViThe::test_chi_dong_canh_bao_khi_da_doc_lai_duoc_san",
                  "test_watch_regress.py::TestBotQuenViThe::test_chay_tay_cong_cu_nao_cung_thay",
                  "test_watch_regress.py::TestBotQuenViThe::test_harness_audit_cung_thay",
                  "test_dashboard_server.py::TestViTheBotDaQuen::test_bang_dieu_khien_khong_ghi_ok_khi_bot_quen_vi_the",
                  "test_orders_audit.py::TestSummarize::test_viec_nang_noi_truoc",
                  "test_orders_audit.py::TestViTheBuiVaTran::test_con_lenh_cua_bot_ma_so_sach_khong_ghi_thi_bao_bi_quen",
                  "test_orders_audit.py::TestViTheBuiVaTran::test_khong_doc_duoc_so_sach_thi_khong_ket_luan_bi_quen",
                  "test_orders_audit.py::TestViTheBuiVaTran::test_phan_du_qua_nho_bot_da_thoi_quan_ly_thi_khong_phai_bi_quen"],
    },
    {
        "code": "B-126", "kind": "rui-ro", "seen": "01/01/2027",
        "title": "Công cụ của bot xóa lệnh chờ của nguồn khác vì gom và hủy theo cặp, không nhìn lệnh của ai",
        "symptom": "Nguồn khác gắn thêm 1 SL + 1 TP (mã `q13g_`/`q13h_`) lên vị thế của bot ở TESTNET. Bộ soi 10 phút một lần đếm thấy 4 lệnh bảo vệ nên tự chạy `--dedupe`; họ đặt lại, 10 phút sau lại bị xóa. Đo trên sàn từ 26/12 đến 15:10 ngày 01/01, 6 cặp: 2.914 lệnh của họ bị xóa đúng nhịp của bộ soi, 0 lệnh của bot. Bot còn giữ được SL/TP chỉ vì may: sàn trả giờ ở `createTime` mà code đọc `bookTime`/`time`, nên luật 'giữ lệnh mới nhất' thành giữ lệnh cũ nhất. Cùng gốc: `cancel_symbol_orders` xóa sạch lệnh chờ của cặp mỗi khi bot đóng lệnh hay đặt lại SL/TP; `fetch_protection` tính SL của họ là SL của bot nên che mất việc SL của bot bị mất",
        "guard": "Chỉ lệnh có mã `glow…` là của bot. `orders_audit` (`plan_cleanup`, `orphans`, `dupes`) bỏ qua lệnh khác và `cancel_orders` từ chối ở bước cuối; `exchange.cancel_symbol_orders` hủy từng lệnh của bot thay cho hai lệnh xóa cả cặp của sàn; `fetch_protection` chỉ đọc lệnh của bot; vị thế có trong sổ sách mà thiếu cắt lỗ của bot thì báo TRẦN dù nguồn khác có gắn cắt lỗ. Giờ đặt lệnh đọc từ `createTime`. Sàn giả trong test báo lỗi nếu code gọi lại lệnh xóa cả cặp",
        "files": ["exchange.py", "tools/orders_audit.py", "tests/test_orders_audit.py", "tests/test_protect_trigger.py"],
        "tests": ["test_orders_audit.py::TestKhongDungLenhNguonKhac::test_gom_lenh_khong_huy_lenh_cua_ai_ca",
                  "test_orders_audit.py::TestKhongDungLenhNguonKhac::test_khong_bao_trung_va_khong_bao_mo_coi",
                  "test_orders_audit.py::TestKhongDungLenhNguonKhac::test_cua_cuoi_cung_cung_tu_choi",
                  "test_orders_audit.py::TestKhongDungLenhNguonKhac::test_lenh_trung_cua_bot_van_duoc_gom",
                  "test_orders_audit.py::TestKhongDungLenhNguonKhac::test_gio_dat_lenh_lay_dung_truong_cua_san",
                  "test_orders_audit.py::TestKhongDungLenhNguonKhac::test_sl_cua_ho_khong_che_mat_viec_bot_mat_sl",
                  "test_orders_audit.py::TestExchangeAlgo::test_cancel_symbol_orders_chi_huy_lenh_cua_bot",
                  "test_orders_audit.py::TestExchangeAlgo::test_fetch_protection_khong_tinh_lenh_nguon_khac",
                  "test_protect_trigger.py::TestNoiDay::test_khoi_dong_lai_thi_lenh_cu_duoc_thay_bang_lenh_theo_mark"],
    },
]


def _strip_accents(s: str) -> str:
    """Bo dau tieng Viet de tim kiem khong phu thuoc cach go."""
    out = "".join(c for c in unicodedata.normalize("NFD", str(s or ""))
                  if unicodedata.category(c) != "Mn")
    return out.replace("\u0111", "d").replace("\u0110", "D")


def norm(s: str) -> str:
    return _strip_accents(s).lower()


def graph(catalog=None, tests_dir=None) -> dict:
    """So do `hanh vi -> file -> test` (nodes/edges) — ban dich nho cua "honeycomb" (§15.3).

    Vi sao: REPO_IDEAS ghi "chua co graph hanh vi <-> ma". Du lieu DA CO ngay trong danh muc
    nay (bug -> file -> test) => sinh duoc so do ma KHONG phai khai bao tay (khong lech thuc te).
    """
    idx = test_index(tests_dir)
    nodes: dict = {}
    edges: list = []

    def nid(prefix: str, name: str) -> str:
        return prefix + re.sub(r"\W+", "_", str(name)).strip("_")

    for c in (CLASSES if catalog is None else catalog):
        b = nid("", c.get("code"))            # "B-021" -> "B_021"
        nodes[b] = {"id": b, "kind": "behavior", "label": "%s %s" % (c.get("code"), c.get("title"))}
        for f in (c.get("files") or []):
            fn = nid("F_", f)
            nodes[fn] = {"id": fn, "kind": "file", "label": f}
            edges.append([b, fn])
            for t in (c.get("tests") or []):
                tn = nid("T_", t)
                ok = t in idx["refs"] or t in idx["files"]
                nodes[tn] = {"id": tn, "kind": "test", "label": t, "exists": ok}
                edges.append([fn, tn])
    return {"nodes": sorted(nodes.values(), key=lambda x: x["id"]), "edges": edges,
            "n_behavior": sum(1 for n in nodes.values() if n["kind"] == "behavior"),
            "n_file": sum(1 for n in nodes.values() if n["kind"] == "file"),
            "n_test": sum(1 for n in nodes.values() if n["kind"] == "test")}


def graph_md(catalog=None, tests_dir=None) -> list:
    """So do dang Mermaid (dan duoc vao tai lieu/PR) + bang 'hanh vi -> test'."""
    g = graph(catalog, tests_dir)
    out = ["```mermaid", "graph LR"]
    for n in g["nodes"]:
        if n["kind"] == "behavior":
            out.append('  %s["%s"]' % (n["id"], str(n["label"])[:46]))
    for e in g["edges"]:
        a, b = e
        if a.startswith("B_"):
            out.append("  %s --> %s" % (a, b))
    out += ["```", "", "| Hanh vi (lop loi) | File | Test chot |", "|---|---|---|"]
    for c in (CLASSES if catalog is None else catalog):
        out.append("| %s %s | %s | %s |"
                   % (c.get("code"), str(c.get("title"))[:60],
                      ", ".join("`%s`" % f for f in (c.get("files") or [])),
                      "<br>".join("`%s`" % t for t in (c.get("tests") or []))))
    out += ["", "_Sinh tu `tools/bug_catalog.py --graph` (%d hanh vi / %d file / %d test)._"
            % (g["n_behavior"], g["n_file"], g["n_test"])]
    return out


def test_index(tests_dir=None) -> dict:
    """Doc `tests/` -> {'refs': {...}, 'files': {...}} (refs dang `file.py::Class::test`)."""
    d = Path(tests_dir or (ROOT / "tests"))
    files: set = set()
    refs: set = set()
    try:
        paths = sorted(d.glob("test_*.py"))
    except OSError:
        return {"refs": refs, "files": files}
    for p in paths:
        files.add(p.name)
        cls = ""
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for ln in text.splitlines():
            m = re.match(r"class (\w+)", ln)
            if m:
                cls = m.group(1)
                refs.add("%s::%s" % (p.name, cls))
            m2 = re.match(r"\s+def (test_\w+)", ln)
            if m2 and cls:
                refs.add("%s::%s::%s" % (p.name, cls, m2.group(1)))
    return {"refs": refs, "files": files}


def manifest(catalog=None) -> dict:
    """Ban "witness" cua danh muc: hash danh sach (ma lop loi -> test chot).

    Chi hash DANH SACH ID (khong hash noi dung file test): muc dich la bat test bi XOA/DOI TEN.
    Sua noi dung test la viec binh thuong, khong nen lam do `--check` moi lan.
    """
    items = list(CLASSES if catalog is None else catalog)
    pairs = [(str(c.get("code")), str(t)) for c in items for t in (c.get("tests") or [])]
    ids = sorted("%s::%s" % (code, t) for code, t in pairs)
    files = sorted({t.split("::")[0] for _code, t in pairs})
    return {"n_classes": len(items), "n_tests": len(ids),
            "digest": hashlib.sha256("\n".join(ids).encode("utf-8")).hexdigest(),
            "files": files}


def write_manifest(path=None, catalog=None) -> dict:
    """Ghi lai manifest (chay khi THAY DOI test chot co chu y)."""
    p = Path(path) if path else MANIFEST_PATH
    m = manifest(catalog)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(m, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    except OSError as e:
        return {**m, "ok": False, "err": str(e)[:160]}
    return {**m, "ok": True, "path": str(p)}


def check_manifest(path=None, catalog=None) -> dict:
    """So manifest da ghi voi danh muc hien tai. Tra {ok, reason, was, now}."""
    p = Path(path) if path else MANIFEST_PATH
    now = manifest(catalog)
    try:
        was = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"ok": False, "reason": "chua co manifest — chay `--manifest` de ghi",
                "was": None, "now": now}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": "manifest hong: %s" % str(e)[:120],
                "was": None, "now": now}
    if was.get("digest") == now["digest"]:
        return {"ok": True, "reason": "", "was": was, "now": now}
    return {"ok": False,
            "reason": ("danh sach test chot DA DOI (was %s test / now %s test) — neu la thay doi"
                       " co chu y thi chay `--manifest`; neu khong, co test bi xoa/doi ten"
                       % (was.get("n_tests"), now["n_tests"])),
            "was": was, "now": now}


def check(catalog=None, tests_dir=None) -> dict:
    """Xac minh moi `tests` trong danh muc CO THAT. Tra {ok, n, pinned, missing, no_test}."""
    idx = test_index(tests_dir)
    missing: list = []
    no_test: list = []
    pinned = 0
    items = list(CLASSES if catalog is None else catalog)
    for c in items:
        refs = list(c.get("tests") or [])
        if not refs:
            no_test.append(str(c.get("code") or c.get("title")))
            continue
        for r in refs:
            if r in idx["refs"] or r in idx["files"]:
                pinned += 1
            else:
                missing.append("%s -> %s" % (c.get("code"), r))
    man = check_manifest(catalog=items)
    return {"ok": not missing and not no_test and man["ok"], "n": len(items),
            "pinned": pinned, "missing": missing, "no_test": no_test,
            "tests_scanned": len(idx["files"]), "manifest": man}



def find(catalog=None, text: str = "") -> list:
    """Tim lop loi theo trieu chung/ten/cach chan (bo dau, khong phan biet hoa thuong)."""
    q = norm(text)
    items = list(CLASSES if catalog is None else catalog)
    if not q:
        return items
    out = []
    for c in items:
        hay = norm(" ".join([str(c.get("code")), str(c.get("title")), str(c.get("symptom")),
                             str(c.get("guard")), str(c.get("kind")),
                             " ".join(c.get("files") or [])]))
        if q in hay:
            out.append(c)
    return out



def table(items: list) -> list:
    """Bang tom tat (list dong) — gon de doc trong terminal/Telegram."""
    lines = ["%-6s %-9s %-5s %s" % ("MA", "LOAI", "TEST", "LOP LOI")]
    for c in items:
        lines.append("%-6s %-9s %-5d %s"
                     % (c.get("code"), c.get("kind"), len(c.get("tests") or []),
                        str(c.get("title"))[:78]))
    return lines


def detail(c: dict) -> list:
    """Chi tiet 1 lop loi (kem test chot + file lien quan)."""
    out = ["%s  [%s]  %s" % (c.get("code"), c.get("kind"), c.get("title")),
           "  Gap that : %s" % c.get("seen", "?"),
           "  Nhan ra  : %s" % c.get("symptom"),
           "  Chan bang: %s" % c.get("guard"),
           "  File     : %s" % ", ".join(c.get("files") or []),
           "  Test chot:"]
    out += ["    - %s" % t for t in (c.get("tests") or ["(CHUA CO TEST — phai bo sung)"])]
    return out


def main(argv: list | None = None) -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="Danh muc lop loi + test chot")
    ap.add_argument("--grep", default="", help="tim theo trieu chung / ten / cach chan")
    ap.add_argument("--kind", default="", help="loc theo loai: %s" % ", ".join(KINDS))
    ap.add_argument("--code", default="", help="chi tiet 1 ma (vd B-003)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--graph", action="store_true",
                    help="so do 'hanh vi -> file -> test' (mermaid + bang)")
    ap.add_argument("--check", action="store_true",
                    help="xac minh moi test duoc dan CO THAT (exit 1 neu thieu)")
    ap.add_argument("--manifest", action="store_true",
                    help="GHI LAI hash danh sach test chot vao golden/bug_manifest.json")
    args = ap.parse_args(argv)

    if args.manifest:
        m = write_manifest()
        print("=== MANIFEST | %d lop | %d test chot ===\n  %s\n  digest=%s"
              % (m["n_classes"], m["n_tests"], m.get("path") or m.get("err"),
                 m["digest"][:16]))
        return 0 if m.get("ok") else 1

    if args.graph:
        if args.json:
            print(json.dumps(graph(), ensure_ascii=False, indent=1))
        else:
            print("\n".join(graph_md()))
        return 0

    if args.check:
        rep = check()
        if args.json:
            print(json.dumps(rep, ensure_ascii=False, indent=1))
        else:
            print("=== KIEM TRA BUG CATALOG | %d lop | %d test chot | %d file test ==="
                  % (rep["n"], rep["pinned"], rep["tests_scanned"]))
            if rep["no_test"]:
                print("  LOP LOI CHUA CO TEST: %s" % ", ".join(rep["no_test"]))
            if rep["missing"]:
                print("  TEST BI THIEU (lop loi mat chot chan):")
                for m in rep["missing"]:
                    print("    - %s" % m)
            man = rep.get("manifest") or {}
            if not man.get("ok"):
                print("  MANIFEST: %s" % (man.get("reason") or "lech"))
            print("  KET LUAN: %s" % ("OK" if rep["ok"] else "CAN SUA"))
        return 0 if rep["ok"] else 1

    items = find(text=args.grep)
    if args.kind:
        items = [c for c in items if str(c.get("kind")) == args.kind]
    if args.code:
        items = [c for c in items if str(c.get("code")).upper() == args.code.upper()]
        if not items:
            print("khong co ma %s" % args.code)
            return 2
    if args.json:
        print(json.dumps({"n": len(items), "kinds": KINDS, "items": items},
                         ensure_ascii=False, indent=1))
        return 0
    print("=== DANH MUC LOP LOI | %d muc (grep=%r kind=%r) ==="
          % (len(items), args.grep, args.kind))
    if args.code:
        for c in items:
            print("\n".join(detail(c)))
    else:
        for ln in table(items):
            print(ln)
        print("\nLOAI: " + " · ".join("%s = %s" % (k, v) for k, v in KINDS.items()))
        print("Chi tiet: `python tools/bug_catalog.py --code B-00X` · "
              "kiem tra: `python tools/bug_catalog.py --check`")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

