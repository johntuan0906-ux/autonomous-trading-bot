# OPERATIONS.md — Vận hành 2 instance bot (nhanh, ổn định, ít lệnh)

> Cập nhật 12/10/2026. Đọc kèm `CONTEXT.md` (§0–§6) và `AGENTS.md`.
> Mục tiêu: mọi việc thường ngày chỉ cần **1 lệnh**, không phải mở log bằng tay,
> không có cửa sổ console nhảy lên, và không làm treo terminal VS Code.

---

## 1. Ba lệnh dùng hằng ngày

```bash
python tools/ops.py                 # 1) Sức khoẻ 2 instance (~25 dòng)
python tools/restart_bot.py --target live --reset --wait-flat   # 2) Restart an toàn
python tools/pick_symbols.py --target live --top 40 --dry-run   # 3) Xem danh sách cặp
```

Hoặc trong VS Code: **Ctrl+Shift+P → Tasks: Run Task** → chọn
`Ops: bao cao 2 instance` / `Ops: restart LIVE (reset + cho phang)` / `Test: toan bo suite`.
Task chạy ở panel riêng, **không** dùng shell tích hợp nên không bị "Command
completion could not be observed".

`tools/ops.py` in ra: vòng quét hiện tại, nhịp tim, kill-switch, số vị thế,
và **đếm lỗi trong N phút** (FETCH_TIMEOUT / DATA_FAIL / 429 / pool full /
ORDER_FAILED / SKILL_DATA...). Kết luận cuối là `OK` hoặc `CAN XEM: <instance>`.

---

## 2. Không còn cửa sổ console nhảy lên (12/10)

**Nguyên nhân**: bot chạy dưới `pythonw.exe` (không có console). Mọi tiến trình
con do Windows spawn từ tiến trình không-console sẽ **tự mở một cửa sổ console
mới** — cụ thể là `git.exe` mỗi 30 phút (do `state_sync.py` chạy `git commit/push`
từ supervisor), và `taskkill`/`tasklist` của watchdog.

**Cách sửa**: module `winproc.py` (một chỗ duy nhất):

```python
import winproc
subprocess.run(["git", "status"], **winproc.hide_kwargs())   # CREATE_NO_WINDOW + SW_HIDE
```

Đã áp cho: `state_sync.py` (git + taskkill), `run_forever.py` (taskkill/tasklist),
`restart_when_flat.py`, `status.py`, `memory_graph.py`, `memory_agent.py`,
`serve_glow.py`, `bench_retrieval.py`, `agents.py`, và
`tools/restart_bot.py`. Test chốt: `tests/test_ops_tools.py::TestWinproc`.

**Cửa sổ console MỒ CÔI của agent (06/11 — B-042).** `winproc` chỉ ẩn được cửa sổ do **tiến trình con của bot** sinh ra.
Các tiện ích có thể để lại **shell rỗng ngoài VS Code**; khi shell đó
treo, Windows bật hộp thoại **"The window is no longer responding (Keep waiting / Reopen / Close)"** liên tục.
Hai lớp xử lý (chạy tự động, không cần bấm):

```powershell
python tools/terminal_hygiene.py --hide-consoles --dry-run   # xem sẽ ẩn cửa sổ nào
python tools/terminal_hygiene.py --hide-consoles             # XOÁ shell rác + ẨN cửa sổ console mồ côi
```

* Ẩn = `ShowWindow(SW_HIDE)`: **cửa sổ biến mất, tiến trình VẪN chạy** (chỉ còn trong Task Manager). Chỉ đụng cửa sổ của
  `powershell/pwsh/cmd/conhost/OpenConsole/WindowsTerminal` — không đụng VS Code/trình duyệt.
* Chạy nền vĩnh viễn: **`%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\ATB-HideConsoles.vbs`** (quét 20 giây/lần,
  ẩn hoàn toàn). Dùng Startup **vì `schtasks /Create` bị `Access is denied`** (cần quyền admin) — đã thử 06/11.
* Trong VS Code: task **"Ops: theo doi don terminal (nen)"** đã bật `--hide-consoles` (2 phút/lần).

---

## 3. Vì sao "làm hết mục tiêu Next" mất ~3 ngày — và cách rút ngắn

**Đo thực tế**: 3 ngày cho ~10 mục, trong đó thời gian *máy chạy* chỉ khoảng vài
giờ. Phần lớn là **vòng chờ + thao tác lặp**. Nguyên nhân cụ thể:

| # | Nguyên nhân | Thời gian mất | Cách rút ngắn (đã làm / cần làm) |
|---|---|---|---|
| 1 | **Shell VS Code chập chờn**: mỗi lệnh foreground mới *đóng* terminal cũ, lệnh đang chạy bị kill; `Start-Sleep 300+` bị cắt ngang; output log dòng dài hàng KB làm treo terminal | ~40% | Dùng **process tách rời + ghi ra file** (đã làm), **tasks.json** (đã làm), và `tools/ops.py` thay cho `Get-Content -Tail` |
| 2 | **Vòng quét 5 phút × 458 cặp**: mỗi thí nghiệm phải chờ 1–2 vòng mới biết đúng/sai | ~25% | Thu hẹp danh sách (LIVE 40 → POLL 120s; TESTNET 150 → POLL 180s): **phản hồi nhanh 2.5×** |
| 3 | **Sai giả thuyết lần 1** (cache OHLCV chưa đủ — còn OI/funding/liq ~1800 req/vòng) → phải sửa rồi chờ lại | ~15% | Đo **số request/vòng** trước khi sửa (đếm endpoint trong `_fetch_one`), không chỉ đo weight |
| 4 | **Kill-switch trip làm bot dừng** → phải dừng bot, reset, chạy lại (5–6 lệnh tay), rồi chờ khởi động lại | ~10% | `tools/restart_bot.py` (1 lệnh, đã làm) + `--wait-flat` đọc sàn thật |
| 5 | **Chờ bot khởi động lại + adopt vị thế + vòng 1 nặng** (mỗi lần restart ~5 phút) | ~7% | Tránh restart: đưa tham số quét vào `.env` (đã làm) và **không** restart khi chỉ đổi danh sách cặp — dùng `apply_symbols` + restart 1 lần |
| 6 | Máy nặng: 2 instance × 8 luồng + hội đồng 15 model + 690 test + VS Code | ~3% | Thu hẹp danh sách; chạy test module nhỏ trước, full suite sau |

**Quy tắc vàng để lần sau nhanh**:

1. **Vòng phản hồi ngắn nhất trước**: `python -m unittest tests.<module>` (≈0.2s)
   → rồi mới full suite (≈150s) → rồi mới chạy bot thật.
2. **Đo trước khi sửa**: log 1 vòng quét có bao nhiêu request/lỗi? (`tools/ops.py`).
3. **Thay đổi gộp theo lô**: nhiều fix trong 1 lần restart, không restart từng fix.
4. **Không chờ bằng `Start-Sleep` dài trong terminal**: spawn process nền + đọc file.
5. **Ưu tiên danh sách nhỏ**: 40 cặp cho LIVE vừa dễ kiểm soát rủi ro vừa cho vòng
   quét 2 phút → thấy kết quả nhanh gấp 2.5 lần.

### 3.1 Giật lag / treo máy / mất kết nối

- **Nguyên nhân chính**: (a) 458 cặp × 2 instance → ~1.4 request/giây mỗi instance
  + 8 luồng HTTP; (b) hội đồng LLM gọi CLI node/copilot mỗi lệnh; (c) `git commit/push`
  mỗi 30 phút; (d) log `turbo_err.log` phình (dòng tóm tắt 458 cặp ~5–10 KB/dòng).
- **Giảm tải đã áp**: danh sách 40/150 cặp; cache OHLCV tăng dần + cache OI/liq 600s
  (giảm ~75% request); `SCAN_WORKERS=8`; cửa sổ console đã ẩn (không còn tranh GPU/foreground).
- **Nếu vẫn lag**: `tools/pick_symbols.py --target testnet --top 80` rồi `apply_symbols`,
  hoặc tạm dừng TESTNET khi cần máy cho việc khác:
  `python tools/restart_bot.py --target testnet --dry-run` (xem trước) rồi
  `Stop-Process -Name pythonw` (tắt hết bot) — nhớ bật lại bằng
  `python tools/restart_bot.py --target both`.
- **Mất kết nối (dual-WAN)**: bot đã có retry + cache + cooldown; nếu thấy
  `FETCH_TIMEOUT` tăng vọt trong `ops.py`, kiểm tra mạng trước khi sửa code.

---

## 4. Thu hẹp danh sách cặp (LIVE 40 / TESTNET 150) — đã áp 12/10

**Vì sao**: 458 cặp trên tài khoản 19–20 USDT làm cả 2 instance **trip kill-switch
cùng ngày** (LIVE −2.27%, TESTNET −2.15%): nhiều lệnh nhỏ, khó kiểm soát rủi ro,
và vòng quét nặng. Danh sách hẹp + thanh khoản cao = spread thấp, dễ đạt notional
tối thiểu, vòng quét nhanh, dễ đối soát.

```bash
python tools/pick_symbols.py --target live --top 40 --dry-run   # xem trước
python tools/pick_symbols.py --target live --top 40             # ghi logs/live_whitelist.txt
python tools/apply_symbols.py --target live                     # nap vao atb-live/.env
python tools/restart_bot.py --target live --reset --wait-flat    # ap dung
```

Tiêu chí (tất định, in ra lý do từng cặp): bỏ cặp đã ban vĩnh viễn
(`logs/banned_pairs.json`) → bỏ cặp journal đã chứng minh thua (`n≥5`, `avgR≤−0.10`)
→ **giữ cặp đang có vị thế** → xếp theo khối lượng 24h → lấy top N.

Muốn quay lại danh sách đầy đủ: `python tools/pick_symbols.py --target live --clear`
rồi `apply_symbols --target live --no-whitelist`.


> Nếu vẫn thấy cửa sổ: đó là cửa sổ do **chính bạn** mở (chạy `.cmd`/`git` bằng tay)
> — script chạy ngầm không còn tạo cửa sổ nào.


---

## 5. Restart an toàn — 1 lệnh, đúng thứ tự

```bash
python tools/restart_bot.py --target both --reset --wait-flat --stagger 90
python tools/restart_bot.py --target live --dry-run          # xem truoc, khong lam gi
```

Thứ tự thực hiện (đúng như `CONTEXT.md` §6):

1. `--wait-flat`: chờ **hết vị thế** trước khi tắt. Nguồn sự thật là **sàn**
   (`fetch_positions`), không phải journal (journal hay còn dòng OPEN mồ côi).
   Không đọc được sàn ⇒ **không** tắt (fail-safe).
2. `taskkill /F /T` cây supervisor (kill cả tiến trình con + luồng), **ẩn cửa sổ**.
3. `--reset`: xoá `logs/risk_state.json` — **chỉ khi bot đã dừng** (nếu bot đang
   chạy, nó ghi lại state cũ ngay vài giây sau ⇒ reset vô hiệu).
4. Chạy lại `pythonw run_forever.py` (ẩn cửa sổ).
5. `--stagger 90`: chờ giữa 2 instance để 2 vòng quét đầu không chồng nhau.

Sau đó luôn kiểm tra: `python tools/ops.py`.

---

## 6. Shell VS Code chập chờn — nguyên nhân và cách làm việc

**Triệu chứng**: `[Command completion could not be observed]`, output biến mất,
lệnh sau kill lệnh trước, `Get-Content -Tail` trên log lớn làm treo panel.

**Nguyên nhân**:
1. Shell integration của VS Code đôi khi không báo kết thúc (đặc biệt khi có
   process con giữ stdout, hoặc output rất lớn).
2. Mỗi lệnh foreground mới trong cùng terminal **thay thế** lệnh đang chạy.
3. Log của dự án có dòng dài hàng KB (tóm tắt 458 cặp) → panel render cực nặng.

**Quy tắc làm việc (đã kiểm chứng trong phiên 12/10)**:

- Lệnh **ngắn** (<30s) chạy trực tiếp; **mọi việc dài** (chờ vòng quét, chạy suite,
  restart) → dùng **task VS Code** hoặc process nền rồi **đọc file kết quả**:
  `Start-Process python -ArgumentList ... -WindowStyle Hidden` + `Out-File`.
- Không bao giờ `Start-Sleep` > 60s trong terminal tích hợp.
- Không `Get-Content -Tail` log lớn: dùng `python tools/ops.py` (đọc trực tiếp file,
  in gọn ≤25 dòng).
- Nếu terminal đã "kẹt": mở terminal mới (nút `+`) thay vì gửi lệnh vào terminal cũ.
- Trong VS Code: giảm `terminal.integrated.scrollback` (vd 1000) để panel nhẹ hơn.

---

## 7. Bảng lệnh tham chiếu

| Việc | Lệnh |
|---|---|
| Sức khoẻ 2 instance | `python tools/ops.py [--minutes 15] [--json]` |
| Restart an toàn | `python tools/restart_bot.py --target both --reset --wait-flat` |
| Xem/chọn danh sách cặp | `python tools/pick_symbols.py --target live --top 40 --dry-run` |
| Nạp danh sách vào `.env` | `python tools/apply_symbols.py --target both` |
| Vị thế thật trên sàn | `python positions.py` (chạy trong từng instance) |
| Kill-switch | `python risk.py --reset` (bot phải đã dừng) |
| Test nhanh 1 module | `python -m unittest tests.test_ops_tools` |
| Audit model hội đồng | `python tools/model_audit.py [--target live]` |
| Audit 1 repo HF | `python tools/model_audit.py --hf <repo> --params-b <B> --bits 8` |
| Hội đồng chạy nền: trạng thái | `python tools/council_daemon.py --status` |
| Hội đồng chạy nền: 1 chu kỳ (KHÔNG tốn tiền) | `python tools/council_daemon.py --once` |
| Hội đồng chạy nền: bật gọi LLM thật (có trần) | `python tools/council_daemon.py --once --live --max-usd-day 0.6 --max-topics 3` |
| Hội đồng chạy nền: cài/bỏ task 15 phút | `python tools/council_daemon.py --install-task` · `--uninstall-task` |
| Hội đồng nền cho LIVE (task riêng) | `cd atb-live; python tools/council_daemon.py --install-task --task-name ATB-Council-Live` |
| Sổ thay đổi harness (bằng chứng) | `python tools/harness_ledger.py --list` · `--check` · `--add --kind prompt --change "..." --evidence "B-023"` · `--decide H-20261021-003 --decision rejected --evidence "probe ..."` |
| Đo A/B một thay đổi harness (0 đồng nếu chưa `--live`) | `python tools/council_probe.py --cases logs/probe_cases.json` · thêm `--live` để đo thật (≈0,02 USD/lần) |
| Hội đồng quyết định (không bao giờ "hoà ⇒ không quyết") | `python tools/council_vote.py --question ... --allow ... --veto ... --rounds 2` → in luật phá thế hoà (`majority`/`confidence`/`conservative`/`quorum`) |
| Trần lỗ ngày / tự gỡ kill-switch | `.env`: `MAX_DAILY_LOSS_PCT=6.0` (hội đồng 22/10) · `KILL_AUTO_RESET_HOURS`: TESTNET `1` giờ (người vận hành 28/12, `B-115`), LIVE luôn coi là `0` · mốc lỗ ngày và cỡ lệnh chỉ theo vốn đọc được từ sàn (`sync_equity`), không theo `BALANCE_USDT` (`B-117`) — đổi xong **restart** mới có hiệu lực |
| Kiểm kê bảo vệ + cảnh báo (B-028) | `python tools/watch_regress.py --check --orders` (task `ATB-WatchRegress` đã chạy sẵn 10 phút/lần) · báo vị thế thiếu SL/TP, lệnh trùng, và vị thế bot đã quên (`B-125`) · dọn cặp lệnh trùng: `python tools/orders_audit.py --target live --dedupe` |
| Xem "vấn đề có được báo không" | `python tools/ops_queue.py list` (mọi vấn đề tiến trình/an toàn nay nằm ở đây, kèm cooldown 1h) |
| Cảnh báo có bị MẤT không? (B-029) | `Select-String logs\regress_watch.log -Pattern 'VAN DE|KHONG GHI DUOC'` — mỗi cảnh báo phải có dòng tương ứng; dòng `KHONG GHI DUOC HANG DOI` = hàng đợi ghi thất bại (nay đã báo ra stderr) |
| Nhận cảnh báo + ra lệnh từ điện thoại (Telegram) | task `ATB-Telegram` (1 phút/lần) · thử tay: `python tools/telegram_bridge.py --once` · gửi thử: `--test "noi dung"` · khô: `--dry` |
| Lệnh Telegram có sẵn | `/status` `/health` `/list` `/ask <câu hỏi>` `/answer <TESTNET\|LIVE> <id> <nội dung>` · **GHI** (cần `TELEGRAM_ALLOW_WRITE=true`): `/dedupe <t>` `/reset <t> confirm` `/restart <t>` |
| Kiểm vết cầu nối Telegram | `Get-Content logs\telegram_bridge.log -Tail 20` (mọi lệnh + kết quả + nguồn chat_id) |
| Đo chất lượng proxy biến động (ATR) | `python tools/atr_quality_probe.py --target testnet` · thêm `--with-exchange --sample 30` để lấy **ATR thật** từ sàn · `--json` cho máy đọc |
| So sánh hình học SL/TP **có phí + slippage** | `python backtest.py --tf 15m --days 30 --risk 0.012` (biến thể `V4_hien_tai_14_69`, `V5_hep_6_12`, `V6_hep_4_8`) — slippage đặt qua `.env`: `SLIPPAGE_PCT=0.0002` |
| Stress-test đường tiền (bootstrap R thật) | `python tools/stress_harness.py --target live --paths 3000` → P(kết thúc âm), drawdown, **P(chạm trần ngày) với trần 2% vs 6%**, sức chịu chi phí (+0.05/0.10/0.20R) · `--json` cho máy đọc |
| **Về lại hình học SL/TP cũ (14/69)** | sửa `.env` (cả 2): `SL_ATR_MULT=14`, `TP_ATR_MULT=69`, `PARTIAL_AT_R=2.86` → `python tools/restart_bot.py --target both --stagger 60` (backup sẵn: `.env.bak-hinhhoc1346`) |
| Kiểm kê lệnh chờ (thường + **algo**) | `python tools/orders_audit.py [--target live]` |
| Gom lệnh còn 1 SL + 1 TP / vị thế | `python tools/orders_audit.py --target live --dedupe` (chỉ gom lệnh mã `glow…` của bot, `B-126`) |
| **Đóng vị thế BỤI** (notional < 5 USDT, sàn từ chối) | `python tools\close_dust.py` (DRY-RUN, in kế hoạch) · `--apply` (**lệnh NÂNG phải ≥ minNotional** rồi đóng **toàn bộ**, đọc lại; nếu step quá lớn ⇒ không đặt lệnh và báo `phải đóng tay`, B-070) · `--clear-skip` (xoá symbol khỏi `dust_skip.json`) · `--prune-skip` (ghi lại danh sách = **đúng** symbol đang là bụi; nếu không, `orders_audit` sẽ in nhãn "BỤI" cho vị thế TRẦN thật) · `--target live` phải thêm `--yes-live` |
| **Sinh lại LESSONS.md từ journal + kiểm số** | `python tools\lessons_wiki.py` (xem trước) · `--write` (ghi phần AUTO, giữ khối `<!-- HUMAN -->`) · `--check` (**từ chối** khi số trong tài liệu ≠ journal; `--instance live` để kiểm sổ LIVE) |
| **Phí vs kỳ vọng (tự điều phối theo số dư thật)** | `.env`: `FEE_TAKER_PCT=0.05` · `MAX_FEE_RATIO=0.35` · `EXP_R_ASSUMED=0.086` (cập nhật từ `perf_report --bot-only`). Cổng `fee_edge.plan()` chạy trước mỗi lệnh: `phí 2 chiều ≤ 35% kỳ vọng` và `notional ≥ minNotional`; không đạt ⇒ `SKIP_FEE_EDGE` kèm "cần SL rộng ≥ X%". **Tỉ lệ này không phụ thuộc vốn** (2·fee/(exp_r·SL%)) nên tài khoản nhỏ vẫn quyết định được — không cần ngưỡng ">150 USDT" |
| **Cổng hoàn thành TESTNET → LIVE** (sửa 15/11) | `python live_ready.py` — in **hai** con số: `n_toan_bo`/`PF($)` gộp **và** `n_bot`/`PF(R)`/`PF($)` **riêng lệnh BOT** (lệnh tay không OPEN bị loại — xem `RESEARCH_1115.md`). Cổng PF dùng số **bot** khi `n_bot ≥ 20`, dưới ngưỡng đó dùng số gộp + cảnh báo. Vì sao: 2.425 lệnh tay (−1.135 USDT) đã làm số gộp sai hoàn toàn |
| **Chống "nhìn trước" (no-lookahead)** | `.env`: `DROP_FORMING_CANDLE=true` (mặc định) — `exchange.fetch_ohlcv` bỏ **nến đang hình thành** để mọi chỉ số/quyết định chỉ dùng **nến đã đóng**. Đặt `false` nếu muốn so sánh hành vi cũ |
| **Lỗi mạng provider (ECONNRESET, EPIPE, DNS)** | `agents.classify_provider_error` trả mã **NETWORK** (tách khỏi `ERR`) · `_backoff_sleep()` chờ **0,3s → 0,6s → 1,2s … trần 8s** · `.env` `AGENT_RETRY_ATTEMPTS=3`. Nếu vẫn lặp: **kiểm tra đường mạng** (VPN/proxy/TLS inspection/ISP), giảm kích thước prompt, hoặc đổi provider (`AGENT_PROVIDER`) — đừng đổi key khi mã là NETWORK |
| **Chặn lệnh "đuổi giá" (chase)** | `CHASE_GATE=true` (mặc định) · chặn khi `strategy=NONE` **và** `setup_type=BOS_UP/BOS_DOWN` mà **không** có retest/vol-confirm ⇒ `SKIP_CHASE` + mã `BREAKOUT_CHASE`. Bằng chứng: LIVE n=83 PF 0,53–0,67 (−54 USDT), TESTNET n=152 PF 0,67–0,91 (−74); chặn xong LIVE PF($) **1,172→1,289**, TESTNET **1,014→1,049** (B-067) |
| **Chấm điểm "đã sẵn sàng LIVE"** | `python live_ready.py --instance live` (đọc journal LIVE) · `--instance testnet` (mặc định, giữ hành vi cũ) · `--journal <path>` để ghi đè. **Đừng** chạy không tham số rồi kết luận về LIVE — bản cũ đọc nhầm journal TESTNET (B-066) |
| **Chiến lược đang lỗ / chặn theo chiến lược** | `python tools\perf_report.py --bot-only --split strategy --days 0 --instance live` (đọc `strategy` ở bản ghi OPEN) · chặn **cứng** bằng `.env`: `STRATEGY_BLOCK=A_TREND_PULLBACK,D_RANGE_REVERSAL` (hiện tại, bằng chứng âm ở **cả hai** instance) · `STRATEGY_GATE=true` chỉ chặn theo số liệu tích luỹ `logs/strategy_stats.json` nên **không đủ** (B-060: file này từng đứng im vì `strategy` chỉ nằm trong RAM) |
| **Lệnh của bot luôn phải có SL/TP** (người vận hành 28/12, `B-118` → `B-124`) | Bot tự lo: ghi `managed_state.json` trước khi gửi lệnh, đặt SL/TP ngay sau khi khớp (3 lượt), soi lại mỗi 60 giây kể cả giữa hai vòng, chỉ xóa sổ sách và hủy SL/TP khi sàn xác nhận đã đóng. Dòng log cần để ý: `KHONG CO SL` (sàn không nhận lệnh cắt lỗ: đã đóng lệnh, nghỉ mở lệnh mới 30 phút, mã `SL_TP_MISSING`) · `CHUA DONG DUOC` (giữ vị thế và SL/TP, vòng sau thử lại) · `ADOPT: khong doc duoc vi the` / `CHUA mo lenh moi` (chưa đọc được sàn, hoặc vị thế biến mất mà không có lệnh khớp nào đóng nó: giữ sổ sách, mỗi phút đọc lại, 10 phút sau mới tin và chỉ khi số dư vẫn đọc được). Cặp đang ở chiều ngược với lệnh của bot là lệnh của nguồn khác: bot không nhận, không hủy cắt lỗ của họ. Sửa code: mở lệnh chỉ qua `turbo_demo.open_protected`, đóng lệnh chỉ qua `bot._close`; test chặn `tests/test_always_protected.py` |
| **Bot quên vị thế đang mở** (`B-125`) | Cảnh báo `bot da QUEN n vi the dang mo` (Telegram, `ops.py`, `harness_audit`, `orders_audit`): vị thế còn SL/TP mã `glow…` trên sàn mà `logs/managed_state.json` không ghi. SL/TP còn đó nên chưa gấp, nhưng bot không chốt lời từng phần, không dời SL về hòa vốn, không đặt lại SL/TP nếu mất. Bộ soi chỉ báo, không tự nhận lại. **Trả lại sổ sách**: (1) lấy hướng, qty, entry, SL, TP, partial, BE, mfe_R ở bản `STATE.md` cuối cùng còn ghi cặp đó (`git log -p -- STATE.md`), `strategy` ở dòng OPEN trong journal, `prot_ids` là hai mã `glow…` đang treo (`sl`, `tp`); cặp nào nay khác chiều hoặc khác khối lượng trên sàn thì bỏ qua. (2) Dừng bot rồi mới thêm vào `trades`, đủ các trường của `managed_state.FIELDS`, vì bot đang chạy sẽ ghi đè file này. (3) Bật lại bằng `python tools/restart_bot.py --target testnet`; log phải có `ADOPT vi the san: adopted=[…]` đủ các cặp đó. LIVE: cần người vận hành xác nhận trước |
| **Không đụng lệnh của nguồn khác** (người vận hành 01/01/2027, `B-126`) | Chỉ lệnh có mã `glow…` là của bot. Mọi lệnh khác (`q13…`, `aos_…`, lệnh đặt tay không có mã) thì không hủy, không sửa, không tính là SL/TP của bot, kể cả khi chúng gắn lên vị thế của bot; chúng có thể đóng vị thế của bot sớm hơn kế hoạch, người vận hành đã chấp nhận. Sửa code: không gọi `cancel_all_orders` hay `fapiPrivateDeleteAlgoOpenOrders` (xóa cả cặp), lọc bằng `exchange.own_order` hoặc `orders_audit.is_mine`; test chặn `tests/test_orders_audit.py::TestKhongDungLenhNguonKhac` |
| **Vị thế không có SL/TP trên sàn** | `python arm_protection.py --target live` (chỉ đọc) → `--arm --yes-live` (đặt thật) · `--default-sl-pct 6` cho vị thế **mở tay** không có trong `managed_state` · tự đọc `dualSidePosition` để dùng `positionSide` (HEDGE) hay `reduceOnly` (ONE-WAY) · đếm lệnh bằng Algo API nên **không đặt trùng**; nếu đã trùng: `python tools\orders_audit.py --target live --dedupe` (B-065) |
| **Lệnh bị `-4061` (position side không khớp)** | Tài khoản đổi **hedge ↔ one-way** trong khi bot đang chạy. Nay `hedge_mode()` có **TTL 300s** và `-4061` ⇒ xoá cache + truy vấn lại + **thử lại 1 lần** (cả lệnh vào và SL/TP), nên tự khỏi trong ≤1 lần gọi. Nếu vẫn lặp: kiểm tra `GET /fapi/v1/positionSide/dual` của đúng tài khoản (LIVE vs DEMO là **2 tài khoản khác nhau**) — đừng đoán theo instance kia (B-064) |
| **Quét theo ĐỢT + do trễ khởi động (chống ban IP)** | `.env`: `SCAN_BATCH` (0 = quét hết như cũ; LIVE **12**, TESTNET **20**) · `SCAN_WARMUP_SEC` (**120**; 0 = tắt) · `SCAN_WORKERS` (LIVE 4, TESTNET 6). `scan_plan.pick_scan_batch()` quay vòng từng đợt, **vị thế đang mở luôn được quét** ⇒ mỗi vòng chỉ ~12–20 request thay vì 40; `scan_plan.warmup_seconds()` chờ trước vòng quét **đầu tiên** sau restart và **ngay sau khi ban hết hạn** (đo thật 19/11: ban 11:18 → 11:59 → 20:30 vì quét 40 cặp ngay lúc vừa hết ban) (B-068) |
| **Đặt lại SL/TP — ĐỪNG đặt trùng** | `python arm_protection.py --target live` (chỉ đọc, in `lenh treo=N` mỗi vị thế) rồi `--arm --yes-live`. `--arm` chỉ đặt **chặn còn thiếu** (`arm_protection.missing_legs()` phân loại theo `type`: `STOP_MARKET/STOP/TRAILING_STOP_MARKET` = có SL, `TAKE_PROFIT_MARKET/TAKE_PROFIT` = có TP; lệnh `LIMIT` **không** tính) ⇒ vị thế đủ bảo vệ in `-> KHONG dat them`. Nếu lỡ trùng: `python tools\orders_audit.py --target live --dedupe` (giữ 1/loại) + `--cancel-orphans` (lệnh của vị thế đã đóng). Sự cố 20/11: `--arm` đặt vô điều kiện ⇒ 14 lệnh trùng trên LIVE, phải huỷ 15 + 2 (B-069). **Bot tự arm lại** cũng có thể trùng nếu **đọc** lỗi: `fetch_protection()` trả `unknown=true` ⇒ `_rearm_missing()` in `RE-ARM BO QUA … (API loi)` và **không đặt thêm** — trước 22/11 nó coi lỗi đọc là "thiếu bảo vệ" ⇒ ETH có 4 lệnh (B-071). Vị thế **nửa bảo vệ** (còn 1 chặng): tool in `<-- THIEU SL` / `<-- THIEU TP`, bot tự đặt **đúng chặng thiếu** (`legs=("tp",)` / `("sl",)`, không huỷ chặng còn lại) — trước 23/11 chặng thiếu nằm lại vĩnh viễn (B-072) |
| **SL/TP chạy theo giá nào** (B-114) | `.env`: `PROTECT_TRIGGER=auto` (mặc định: TESTNET theo **giá mark**, LIVE theo **giá khớp**) · `mark` · `last`. Áp dụng cho cả lệnh trên sàn lẫn monitor của bot. Đổi xong phải restart, lúc đó bot tự thay SL/TP cũ bằng lệnh theo loại giá mới; dòng `TURBO DEMO start` trong log ghi loại đang dùng. Log có `RE-ARM: dat lai chan thieu` mà không rõ vì sao mất lệnh: xem `rejectReason` trong lịch sử lệnh điều kiện của cặp đó (`fapiPrivateGetAllAlgoOrders`) |
| **Sàn chặn IP (`-1003` / `418`) — kể cả khi chỉ muốn "kiểm kê"** | Đọc `logs/api_ban.json` **trước** khi gọi API: `orders_audit.py` in `[CHO] ... con N phút -> KHONG goi API` và `exit 3`. Tuyệt đối không chạy công cụ đọc sàn trong lúc bị chặn — mỗi request cộng thêm giờ (đo 17/11: 16:33 → **17:50**, +77 phút chỉ vì một lần `orders_audit`) và (19/11: 11:18 → **11:59** chỉ vì một lần `arm_protection`). Mọi công cụ nay **ghi lại** mốc ngay khi chạm `-1003` (`exchange.note_error_ban`) nên không còn "quên"; bot vẫn tự nghỉ (`phase=api_ban`) rồi tự chạy lại (B-044/B-059/B-063) |
| **Tải trọng IP gần trần (weight)** | `exchange.weight_used()` đọc header `X-MBX-USED-WEIGHT-1M` và **tự nghỉ cho hết phút** khi ≥ 75% trần 2400 (B-062). Vì sao: 2 instance + hội đồng + công cụ dùng **cùng một IP**; ban hết hạn mà quét tiếp 40 cặp ⇒ chạm `-1003` ngay và bị cộng 40 phút. Muốn giảm tải thật: bớt `SYMBOLS`, tăng `ROUND_SEC`, hạ `SCAN_WORKERS` |
| **Chống xoá test cho xanh** | `python tools\bug_catalog.py --manifest` (ghi `golden/bug_manifest.json` = hash danh sách test chốt) · `--check` báo lỗi khi danh sách đổi ⇒ nếu là thay đổi **có chủ ý** mới được chạy `--manifest` |
| **Chấm điểm setup** (1 lệnh, offline) | `python tools/harness_audit.py --both` |
| Chấm điểm + kiểm tra lệnh bảo vệ thật | `python tools/harness_audit.py --target live --with-exchange` |
| **Rút kinh nghiệm từ journal** | `python tools/learn_review.py [--target live] [--impact]` |
| Đo quyền veto (luật VETO-vs-baseline) | `python agents.py --authority --rule baseline` |
| **Sức khoẻ hội đồng** (model nào treo) | `python agents.py --council-health --hours 48` |
| **Lý do thật từng phiếu** (model nào treo vì gì) | `python tools/journal_tail.py 40 [live]` |
| Dò model Copilot CLI | `python tools/provider_probe.py --copilot` (in mã `OK`/`MODEL_GATED`/`AUTH`/`QUOTA`; xem B-051) |
| Kill-switch LIVE + chạy lại (dừng → xoá risk_state → chạy) | `python tools/restart_bot.py --target live --reset` |
| **Chấm điểm TỪNG model hội đồng** (theo kết quả thật) | `python tools/council_eval.py [--target live] [--hours 336] [--min-n 8] [--json]` |
| **Sao lưu có kiểm chứng** (.env + journal + state) | `python tools/backup.py [--target live] [--keep 14]` → `backups/*.zip` |
| **Đăng ký backup hằng ngày** (Task Scheduler) | `python tools/backup.py --install-task [--task-time 03:30]` / gỡ: `--uninstall-task` |
| **Bảng điểm vào lệnh** (B-099) | Bật/tắt trong `.env`: `ENTRY_SCORECARD=off\|shadow\|enforce`, độ chặt `ENTRY_SCORECARD_TOP_PCT=20` (nhỏ hơn = ít lệnh hơn, chọn kỹ hơn). Log: `BANG DIEM: hoc …` lúc nạp bảng, `dang gom du lieu …` trong ~10–15 phút đầu sau restart (chưa mở lệnh), `SKIP_SCORECARD` kèm lý do; bản ghi OPEN có trường `scorecard`. **Học lại** mỗi ~6 tháng hoặc khi đổi `SL_ATR_MULT` / `TP_ATR_MULT` / `PARTIAL_*`: `python tools\scorecard_train.py download --data D:\atb_klines` (~400 MB, để ngoài repo) → `python tools\scorecard_train.py train --data D:\atb_klines` (chỉ báo cáo) → thêm `--write` để ghi `scorecard/entry_scorecard.json`; ngoài mẫu không hơn rõ ràng thì công cụ từ chối ghi. Bot tự đọc lại khi file đổi, không cần restart |
| **Dựng lại learner (fit + kiểm định)** | `python tools\learner_refit.py --target both` (chỉ báo cáo) · thêm `--write` để áp dụng. **(B-081)** `--write` backup vào `logs/learner.json.bak-refit-<YYMMDD-HHMMSS>` (mỗi lần chạy một file riêng, **không đè**), giữ 5 bản mới nhất — đổi bằng `--keep-backups N` (`0` = giữ hết); `.bak-refit` chỉ tạo nếu chưa tồn tại nên nó luôn là **đường lui đầu tiên**. Báo cáo in đúng đường dẫn backup đã tạo · `--json` cho máy đọc. **Lưới an toàn**: không thắng base-rate trên holdout ⇒ learner TRUNG TÍNH (không chặn). **Phải restart bot** (`tools/restart_bot.py --target testnet`) rồi mới có hiệu lực — `OnlineLearner.load()` chỉ chạy lúc khởi tạo, còn `update()`→`save()` ghi đè từ RAM (B-080). **B-079**: mặc định **loại CLOSE có `reason=FLATTEN`** khỏi tập train (lệnh bị kill-switch ép đóng, 2352/3597 bản ghi TESTNET) — dùng `--exclude-reasons ""` để tái lập dữ liệu cũ, `--exclude-reasons FLATTEN,DUST` để lọc thêm |
| **Learner đã trôi khỏi model đã kiểm định? (B-080)** | `python status.py` mục 4 in `CANH BAO (B-080)` khi `‖w‖` hiện tại lệch xa mốc `refit.w_norm` (hoặc khi `refit.neutral=true` mà `w≠0`) · đo thẳng: `python -c "import learner as L; print(L.OnlineLearner(path='logs/learner.json').refit_drift())"` · ngưỡng `.env`: `LEARNER_DRIFT_WARN_ABS` (0.15), `LEARNER_DRIFT_WARN_RATIO` (2.0) · **Ý nghĩa**: `refit.neutral=true` chỉ là bằng chứng cho model **tại lúc refit**; sau khi bot học lại thì mọi kết luận veto/`--authority` dựa trên learner phải chạy lại refit |
| **Cổng learner & `score100` (`LEARN_MIN_EDGE`, `MIN_SCORE_100`)** | `.env`: `MIN_SCORE_100=60` (ngưỡng NO-TRADE cho `score100` khi `\|alpha\| < 0.15`, mặc định `60.0`) · `LEARN_MIN_EDGE=-0.30` (thứ tự ưu tiên: biến môi trường `LEARN_MIN_EDGE` > `learner.refit_min_edge` khi `edge_calibrated=true` > mặc định `-0.30`). Số đo (`logs/turbo_err.log*`, 20/11→05/12): TESTNET **`BLOCKED_LEARN=1897` / `OPENED=45`** (42 lệnh bị chặn cho 1 lệnh vào); LIVE **`BLOCKED_LEARN=0`** (vướng `SKIP_MAX_POS=58112` trước nên gate không kịp lên tiếng). Sau refit 07/12 (`w=0`, `b=1.007` ⇒ edge hằng **+0.46**) gate **không chặn lệnh nào** — nhưng TESTNET đang MONITOR-ONLY (kill-switch) nên `OPENED=0`, **chưa phải bằng chứng**. **Giữ mặc định `-0.30`** vì `turbo_demo.py` chỉ `continue` (bỏ qua lệnh), **không bao giờ tăng size** ⇒ chiều lỗi của nó là "bỏ lỡ", không phải "mất tiền"; gỡ sẽ xoá phanh duy nhất chống learner *tự tin sai* và làm vô nghĩa `blocked_pct_test` trong báo cáo refit + cảnh báo `BLOCKED_LEARN > OPENED` của `monitor_report.py`. **Cấm "sửa bằng cách nới ngưỡng"** (`REPO_IDEAS.md:958`): 1897 block đến từ **trọng số trôi chưa kiểm định** (B-080), không phải do ngưỡng. Việc còn treo: ràng buộc gate chỉ chặn khi model **còn dấu kiểm định** (drift ⇒ coi như trung tính + warn) — đó là sửa đường tiền trong `turbo_demo.py`, **cần người vận hành duyệt** |
| **Kiểm định HÀNH VI bằng bộ ca (golden set)** | `python tools\golden_set.py [--verbose]` (**45 ca**, ~2 s) · `--check` → exit 1 nếu có ca FAIL **hoặc hành vi ĐỔI** so với `golden/baseline.json` · `--write-baseline` chỉ sau khi xem lại từng ca · sinh lại bộ ca: `python tools\golden_build.py` |
| **Tuổi dữ liệu (freshness/TTL)** | `python -c "import freshness as F; print(F.summary_line(F.evaluate({'candles': 3000, 'deriv': 600})))"` · `.env`: `DATA_TTL_SEC=candles=900,deriv=1200` · `DATA_TTL_HARD_MULT=3` (quá 3× TTL = dữ liệu CHẾT ⇒ chặn quyết định) · `DATA_TTL_ENFORCE=true` · `DATA_TTL_CANDLES_BASE` (ghi đè TTL nến) |
| Vì sao cần golden set (B-046) | Ca gọi **thẳng hàm thật** (`extract_features`, `OnlineLearner.edge`, `classify_strategy`, `gate_check`, `gate_list`, `can_add_risk`, `can_open`) + đọc `feats` **thật** trong journal ⇒ bắt được "sửa code làm đổi quyết định" mà `tests/` (khẳng định điều mình viết) không bắt |
| Mã lý do chuẩn hoá (reason code) | `reason_codes.CODES` — **45 mã / 7 nhóm** (data·context·reasoning·policy·tool·execution·decision) · `STATUS_CODES` map `status` thật của vòng quét → mã · đọc lý do cũ trong log: `python -c "import reason_codes as R; print(R.classify_text('tran risk danh muc'))"` → `RISK_CAP` |
| **Ghép phiếu hội đồng ↔ lệnh** (B-045) | `python tools\council_eval.py` → dòng `Ghep phieu->lenh: x/y ... chinh xac (decision_id) n | noi duoc theo id m`: phần "chính xác" là ghép theo `decision_id` **và** lệnh đã đóng (có kết quả để chấm); "nối được theo id" là phiếu đã khớp đúng lệnh dù lệnh chưa đóng ⇒ `0` ở cột chính xác **không** có nghĩa là cơ chế hỏng |
| **Hiệu chuẩn độ tin của hội đồng** (B-045) | `.env`: `AGENT_CALIB_CAP=true` (mặc định) · `AGENT_CALIB_N_FULL=20` (dưới ngưỡng mẫu ⇒ hạ trần) · `AGENT_CALIB_MAX_CONF=0.7`. Trần **chặn bằng code** (không chỉ nhắc trong prompt); lý do bị hạ ghi vào `note` của bản ghi `AGENT` |
| **Lỗi xác thực của hội đồng phải NHÌN THẤY được (B-082/083/084, 09/12)** | **(B-082)** provider HTTP lỗi 401/403 nay ghi `HTTP <mã>: <thân phản hồi ≤200 ký tự>` vào `note` — mã + lý do nằm TRƯỚC nên sống sót qua ngưỡng cắt 120 ký tự (trước đây URL dài 103 ký tự ăn hết chỗ, thân phản hồi bị vứt); `classify_provider_error` → `AUTH`, journal có mã **`PROVIDER_AUTH`** (nhóm `tool`). Retry không đổi: 429/5xx vẫn retry, 401/403 vẫn fail ngay. **(B-083)** `AgentBudget` **đọc lại file dưới khóa chung** trước khi đếm ⇒ 2 instance (`budget` vòng 1 + `hard_budget` vòng ngân sách) không xóa `disabled_by`/lùi `errors_by` của nhau; file hỏng/mất thì GIỮ bộ đếm trong bộ nhớ (fail-safe). **Bản vá 2 theo phản biện Challenger 09/12**: `save()` đặt cờ `_dirty`, `_sync` **hợp nhất** RAM + đĩa (đếm lấy MAX, `disabled_by` lấy UNION) thay vì gán đè — file cũ còn hợp lệ mà ghi hỏng (vd bị lock trên Windows) thì trước đây bộ đếm kẹt ở 2/3, provider không bao giờ bị tắt. **(B-084)** provider **1 seat** chết vì LỖI GỌI bị pause + log (guard cũ `len(models) < 2` bỏ rơi nó ⇒ hội đồng khai 5 model nhưng chỉ 4 phiếu); 1 model abstain thật vẫn không bị coi là provider chết. **Việc còn lại thuộc người vận hành**: seat `qwencloud/qwen3.8-27b` trả 401 từ 07/12 (key `sk-…` 115 ký tự gửi tới host `ap-southeast-1.maas.qwencloudapi.com`, không phải host DashScope) — đổi key hoặc đổi `QWENCLOUD_BASE_URL` về nơi cấp key, hoặc tắt seat (`QWENCLOUD_SKIP_MODELS`); agent **không** tự sửa `.env` |
| **Tự vận hành (autonomy, có giới hạn)** (B-048) | `python tools\council_gaps.py` (thiếu hụt + kế hoạch tự học → `COUNCIL_GAPS.md`) · `python tools\selfops.py` (in kế hoạch) · `python tools\selfops.py --apply` (chạy việc AN TOÀN: gaps/drift/golden/refit) · `--instance live` **không** đụng state LIVE trừ khi thêm `--allow-live-state` · nhật ký: `logs/autonomy.jsonl` · **(B-053)** 3 chỉ số "hội đồng nói dối": `roster_drift` (khai báo N model vs số model có phiếu thật 24h), `model_dormant` (từng có phiếu 7 ngày, nay im), `routine_silent` (không có bản ghi `applied` mới 48h) — cả 3 `auto=False` |
| **Drift tài liệu ↔ code** (B-047) | `python tools\drift_docs.py [--check]` — so số liệu trong tài liệu (mã lý do, số ca/cổng golden, lớp bug catalog) với code thật, kiểm mọi tool có được nhắc tên, bắt mã lý do gõ sai (khoảng cách sửa ≤ 2) |
| **Audit bảo mật (6 pha)** (B-054/B-055) | `SECURITY_AUDIT.md` = báo cáo; `security/findings.json` = bản máy đọc (mỗi phát hiện có `file`+`line`+`pattern`, `tests`); `python tools\security_audit.py --check` đọc **lại code** để xác nhận: mẫu còn/đã mất, test chốt tồn tại thật, số dòng bảng trong `.md` khớp JSON. Đã sửa: `serve_glow.py` không phục vụ `.env` nữa, `telegram_bridge` fail-closed khi thiếu `chat_id`, `redact()` token Telegram khỏi log |
| **Web Dashboard trực quan (chỉ đọc)** | `python dashboard_server.py [--port 8780]` → mở `http://127.0.0.1:8780` (xem cả TESTNET & LIVE song song, 0 gọi API Binance, chỉ đọc file cục bộ, bind cứng `127.0.0.1`, redact URL ping/token/IP phía server; giữ tách cổng với `serve_glow.py` :8770 và `vscode_lm_bridge` :8765) |
| **Chuỗi kiểm tra trước khi commit** | `python tools\bug_catalog.py --check` (**126 lớp / 619 test chốt**) → `python tools\golden_set.py --check` (45 ca / 14 cổng, khớp baseline) → `python tools\drift_docs.py --check` (tài liệu ↔ code) → `python tools\security_audit.py --check` (bằng chứng audit bảo mật) → `python -m unittest discover -s tests -t .` |
| **Đối soát sổ ↔ sàn (LIVE)** (B-050) | `python reconcile.py` (xem trước) · `python reconcile.py --apply` (ghi bù `CLOSE` bị thiếu, có backup `journal.jsonl.bak-*`) · `python positions.py` (3 nguồn: sàn / journal / `managed_state`) · vòng lệnh **không có `OPEN` trong journal** = lệnh do NGƯỜI đặt tay, không phải bot · **(B-074)** mặc định chỉ quét fill cho **cặp còn `OPEN` chưa `CLOSE`** (thêm `--all-symbols` để quét hết), quét **đủ mọi cửa sổ 7 ngày** (không dừng khi một cửa sổ rỗng), và ghep buoc 2 (`exchange_loose`) khi `entry` journal lệch fill <= 3% nhưng cặp/hướng/qty (±2%)/thời gian (±10 phút) chỉ có **đúng một** ứng viên |
| **Dọn OPEN bị ghi TRÙNG** (B-073) | `python tools\journal_fix.py` (xem trước) · `--apply` (thêm `void: true` vào bản ghi `OPEN` lặp, **có backup**, KHÔNG xoá lịch sử; `monitor_report.load_journal` bỏ qua bản ghi `void` nên `positions.py`/`live_ready.py`/`live_guard.py`/`loss_report.py` sạch theo) — chỉ đánh dấu khi **cùng cặp + hướng + khối lượng + giá vào** và trong nhóm đã có `OPEN` khác được `CLOSE`; việc chặn tái phát nằm ở `position_sync.adopt(unclosed_fn=...)` (mỗi vị thế chỉ ghi `OPEN` một lần) · `--void-stale` (B-074): đánh dấu `NO_FILL_EVIDENCE` cho `OPEN` **cũ hơn `--stale-days` (mặc định 1) mà trên sàn KHÔNG còn vị thế** (khớp cặp + qty 2% + giá vào 0,5%) và `reconcile` không ghi bù được — đọc vị thế lỗi (0 vị thế) thì **bỏ qua**, không đánh dấu gì |
| **Đóng vị thế DEMO hàng loạt** | `python close_position.py --pair BTC/USDT:USDT` (từng cặp) — dùng `BinanceFutures.close_position()` để có fallback `-2022 → _close_exact`; vị thế **dust** (notional < 5 USDT) có thể KHÔNG đóng được (`-2022` + `-4164`) ⇒ ghi lại, đừng cố bằng tay |
| **Tool phụ trợ ít dùng** (vẫn phải có tài liệu) | `tools\diag_review.py` (soi 1 phiên review) · `tools\instance_env.py` (chẩn đoán `.env` file vs OS vs `Settings()`) · `tools\margin_audit.py` (kiểm kê margin/ký quỹ) · `tools\ops_artifact.py` (artifact chuẩn hoá 1 sự cố) · `tools\probe_local_json.py` (thử JSON của model local) · `tools\wait_btw_isolate.py` (đợi hết vị thế rồi đặt ISOLATED) |

| Vì sao phải kiểm định (B-033) | Learner online lệch calibration: TESTNET dự đoán p=23% trong khi thực tế 58% ⇒ chặn 64% setup. Xem `logs/learner.json` → `refit` (neutral/logloss) |
| **Đo lại 1 chiến lược bằng R THẬT** | ghép OPEN→CLOSE theo giá (xem `tools/review_due.py` / `tools/drift_probe.py`), rồi xem `logs/strategy_stats.json` (đã lọc R rác từ 28/10) |
| **Gỡ/thêm chặn chiến lược** | `.env`: `STRATEGY_BLOCK=` (đã gỡ 28/10, backup `.env.bak-goblock`) · cổng TỰ ĐỘNG chặn khi `n ≥ STRAT_MIN_N` **và** `avgR ≤ −STRAT_AVG_R` |
| **Kiểm tra R/nhãn có bị rác lại không** | `python tools\drift_probe.py --target both` (rr khai báo vs thực tế) · `python monitor_report.py --days 7` (PF(R) đã lọc R rác) · `python -m unittest tests.test_learner_label` |
| **Hiệu năng theo thời gian** (B-057) | `python tools\perf_report.py --days 30` — 8 chỉ số: CAGR · Sharpe · Sortino · Calmar · MaxDD · Ulcer · PF · kỳ vọng (tách theo `setup_type`/`market_regime`). Cảnh báo tại chỗ khi **kỳ vọng R và USDT ngược dấu** (journal có lệnh tay — B-050) hoặc khi vốn về ≤ 0. **Cooldown theo cặp**: `.env` `PAIR_COOLDOWN_MIN=60` (0 = tắt) — cặp vừa THUA không vào lại trong 60′ (đọc journal nên sống qua restart; lệnh THẮNG không bị chặn) |
| **Nhãn learner (B-032)** | `learner.money_label(pnl)` = sự thật tiền; muốn dựng lại learner: dùng `python tools\learner_refit.py --target both --write` (backup có timestamp `.bak-refit-<YYMMDD-HHMMSS>` — B-081) — phương pháp replay cũ đã bị thay vì vì nó không kiểm định được calibration (B-033) |
| **Đo lệch khai báo vs thực tế + lệch đầu vào** | `python tools/drift_probe.py --target both ` (mặc định cửa sổ 24h) · `--hours 168` để xem 7 ngày · `--check` (exit 1 nếu cần người quyết) — task **`ATB-DriftProbe`** 08:30 mỗi ngày |
| Vì sao phải đo lệch (B-031 → bot đứng yên) | 28/10: `.env STRATEGY_BLOCK=A_TREND_PULLBACK` đặt theo digest journal (`r` RÁC) ⇒ 18.048 `BLOCKED_STRAT` / 2 `OPENED` ⇒ bot không vào lệnh mới; xem `ops_queue` #2 |
| Vết đo lệch | `Get-Content logs\drift_probe.log -Tail 20` · `logs/drift_probe.json` (chống hỏi lại, cooldown 24h) |
| **Rà soát lại thay đổi ĐÃ ÁP sau vài ngày** | `python tools/review_due.py --list` (mục đến hạn) · `--force H-20261026-007` (rà soát ngay) · `--check` (exit 1 nếu **cần người vận hành quyết**) — task **`ATB-ReviewDue`** chạy 09:00 mỗi ngày |
| Hẹn ngày rà soát / xác nhận | `python tools/harness_ledger.py --add ... --review-days 3` (kèm `--rollback "cách lùi"`, `--min-n 100`, `--only TESTNET` nếu cần) · `--schedule H-20261026-007 --days 3` · `--due` · `--review H-20261026-007 --note "giữ nguyên, n=64"`. Trả lời câu `Ra soat H-…` trong hàng đợi **không** chốt mục này: phải chạy thêm `--review`, nếu không hôm sau nó lại đến hạn (`H-20261026-007` được trả lời 2 lần trong tháng 11 mà vẫn bị hỏi lại) |
| Vì sao phải rà soát (B-031) | Trường `r` trong journal là **RÁC** (đo 26/10: `r=793`, `r=+196` cho lệnh LỎ) ⇒ mọi `avgR/PF` đọc trực tiếp từ journal vô nghĩa; dùng `tools/review_due.pair_trades()` (R tính từ giá) |
| Vết rà soát | `Get-Content logs\review_due.log -Tail 20` (mỗi lần rà soát 1 dòng: n, avgR, PF, hành động) · `logs/review_due.json` (chống spam) |
| **Dead-man switch** (báo khi bot NGỪNG) | `python tools/deadman.py [--dry-run] [--json]` — điền `HEALTHCHECKS_URL` vào `.env` để nhận cảnh báo ngoài máy |
| **Đăng ký dead-man mỗi 15 phút** | `python tools/deadman.py --install-task [--task-min 15]` / gỡ: `--uninstall-task` |
> ⚠️ Task Scheduler phải gọi **`pythonw.exe`** (không phải `python.exe`), nếu không cứ mỗi chu kỳ sẽ hiện 1 cửa sổ cmd đen. `--install-task` đã tự chọn `pythonw.exe` (`backup.hidden_python()`); vì không có console nên lỗi được ghi vào `logs/backup_task.log` / `logs/deadman_task.log`.
| **`/evolve`** (rút kỹ năng có tên từ tổ hợp) | `python tools/learn_review.py --dry --evolve` |
| **`/prune`** (trục xuất tổ hợp cũ khỏi lessons.json) | `python tools/learn_review.py --prune --stale-days 30` |
| Quét ngưỡng lessons | `python tools/learn_review.py --target live --sweep` |
| Đổi model local (llamafile ↔ ollama) | `python tools/switch_local_model.py .env llamafile` |
| Metrics cho Prometheus | `python tools/ops.py --prom` → `logs/metrics.prom` |
| Model local không cần daemon | `python tools/llamafile_setup.py --check` |
| **Vì sao bot mở/đóng 1 lệnh** (chuỗi đầy đủ) | `python tools/trace_trade.py --pair SOL [--last 3] [--json]` |
| **Truy ngược bằng chứng 1 tổ hợp** (mã `EV-xxxxxx`) | `python tools/trace_trade.py --key "B_BREAKOUT_RETEST \| BOS_UP \| COMPRESSION \| LONG"` |
| **Đang chờ người vận hành trả lời gì** | `python tools/ops_queue.py resume` (mỗi instance) |
| Thêm/trả lời câu hỏi vận hành | `python tools/ops_queue.py add "..." --why "..." --option a --option b` · `answer <id> "..."` |
| Câu hỏi bị bỏ quên > 24h (CI/kiểm tra) | `python tools/ops_queue.py --check` |
| **Lớp lỗi cũ còn test chốt không** | `python tools/bug_catalog.py --check` (mất test = mất chốt chặn) |
| Tra lớp lỗi theo triệu chứng | `python tools/bug_catalog.py --grep "hội đồng"` · `--code B-011` |
| Manifest năng lực tool (cho agent) | `python tools/capabilities.py [--json] [--check]` |
| Test toàn bộ | `python -m unittest discover -s tests -t .` (**2099 test**) |
| Đẩy code | `tools\git-sync.cmd "mo ta"` |

## Mẫu TP/SL của người vận hành (ĐÃ BẬT 21/10 — theo yêu cầu người vận hành)

Đo từ lệnh tay `BICOUSDT` trên LIVE: LONG 706 @ 0.01703, **SL 0.0154 (−9.57%)**, chốt **30% ở +27.4%**,
chốt **50% ở +47.4%**, giữ **20% chạy**, SL **cố định** (`closePosition=true`).

Quy đổi sang cấu hình bot (`R` = khoảng cách SL):

| Tham số | Giá trị mẫu |
|---|---|
| `SL_ATR_MULT` | `14` (= 5.5×ATR(1h) ≈ −9.5%) |
| `TP_ATR_MULT` | `69` (= 4.95R ≈ +47%) |
| `PARTIAL_AT_R` / `PARTIAL_PCT` | `2.86` / `0.3` (= 30% ở +27%) |
| `BE_AT_R` / `TRAIL_ATR_MULT` | `0` / `0` (người dùng **không dời SL**) |

Khối này nằm sẵn trong `.env` (comment) của cả 2 instance — bỏ `#` 6 dòng rồi restart là bật.

**Vì sao đang tắt:** hội đồng 20/10 **1 ALLOW / 3 VETO**; mô phỏng trên 3.231 lệnh của bot cho **−14% tổng R**;
trên LIVE $40 vốn, SL 9.57% + risk 0.25% ⇒ notional **$1.04 < min 5 USDT** ⇒ không vào được lệnh
(muốn vào phải `RISK_PER_TRADE_PCT ≥ 1.2`). Chi tiết + bằng chứng: `LESSONS.md` (khối `<!-- HUMAN -->`)
và `CONTEXT.md`.

**Lưu ý:** mã hiện tại **luôn kéo SL về hoà vốn** sau khi chốt một phần ⇒ khác mẫu (SL cố định).
Muốn đúng 100% phải sửa `trade_mgmt` (partial không dời SL).

**Lệnh tay của người vận hành:** thêm symbol vào `ADOPT_SKIP_SYMBOLS` (hiện `BTW,BICO`) để bot
**không bao giờ** adopt/dời SL/chốt — kiểm chứng: dòng `ADOPT vi the san: ... skipped=[...]`.


## 8. Provider checks

- Copilot CLI: `python tools/provider_probe.py --copilot`; candidate models are cached for
   `AGENT_COUNCIL_PROBE_TTL_DAYS` and re-read each council round.
- Qwen CLI: `python tools/provider_probe.py --qwen <model>`; `MODEL_FORMAT` means the model id
   does not match the CLI's required format.
- Google Gemini API (`AGENT_COUNCIL_GEMINI`, `GEMINI_API_KEY` / optional `GEMINI_USE_ADC`):
   `python tools/provider_probe.py --gemini gemini-2.5-flash`.
- Antigravity CLI Gemini 4 (`AGENT_PROVIDER=antigravity`, `AGENTS_COUNCIL_MULTI_MODEL=true`, `AGENT_ANTIGRAVITY_TIMEOUT_SEC=60`, `AGENT_COUNCIL_COPILOT_UNTIL=2027-01-01`):
   `python tools/provider_probe.py --antigravity gemini-4-hydrogen-low,gemini-4-carbon-low,gemini-helium-low`.
- Colab GPU quant & ML sweep (`notebooks/colab_gpu_quant_sweep.ipynb`, `17` entries bundle + Section 8 scorecard OOS audit, dùng `data.binance.vision` 0 HTTP 451):
   `python tools/colab_quant_pack.py --check --strict-fresh`, `--export --target both --embed-notebook`,
   `--run-learner-grid --target both`, `--run-sweep --tf 1h --days 365 --modes baseline,st_adx --variants all --alphas 0.05,0.10,0.15 --scores 0,60,65 --workers 4`,
   `--run-testnet-replay --days 180 --top-pcts 20,15,10 --geoms 6x12,14x69 --adx-mins 25,20 --max-positions 4 --partial-pct 0.3 --min-tp-pct 0.004 --replay-out logs/colab_testnet_replay.json --cache-dir logs/colab_kline_cache`,
   `--import-result logs/colab_result_1h_365d.json`, `--import-result logs/colab_testnet_replay.json`.
- Learner refit + causal edge calibration (`calibrate_min_edge_causal`, `allow_nan=False`):
   `python tools/learner_refit.py --target both [--write]`.
- Auto live parity & 7-gate LIVE resume (`tools/auto_live_ops.py`, hook trong `state_sync.py` khi `AUTO_SYNC_LIVE_PARITY=true` / `AUTO_RESUME_ATB_LIVE=true`; giu `atb-live/tools/agent_workflow.py` & `tests/test_agent_workflow.py` va `.env*`/`logs/*`/`LESSONS.md`/`STATE.md`; LIVE bi ngat trong ngay UTC nao thi som nhat ngay UTC sau moi xet mo, `B-116`):
   `python tools/auto_live_ops.py --check` · `--sync-only` · `--run-now` · `--dry-run`.
- Weekly scorecard review automation (`tools/review_due.py` voi `AUTO_REVIEW_DECIDE=true` / `--auto-decide`):
   `python tools/review_due.py --target testnet --force H-20261224-001 --no-notify`.
- Council health: `python agents.py --council-health --hours 1`.
- Before adding models, review `python tools/council_eval.py --hours 720`; require `prec > 0.5`
   and at least 8 matched cases.
