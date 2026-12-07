# 钟表游丝校准台 · cc-watchhair-lab

其他垂类 · 钟表游丝校准台（从零新建，禁同皮换骨）。

- 端口：**14300**（docker-compose 映射 `14309:14300`）
- 栈：tornado + sqlite + 原生 JS（无构建）
- 导航壳：timeline / 主题 gunmetal + 金色 accent
- 主链：机芯入台 → 游丝选配 → 摆轮装校 → 等时性测 → 位差测 → 温度补偿 → 走时走字 → 出厂检定签
- 登录：`dispatcher` / `watchhair`（可写）；`observer` / `watchhair`（只读，写口 403）
- 禁同骨：切向/粗磨/克拉/品位证/回测批/风控尺
- 15 切口：`题库/watchhair_15切口规划_20261204.md`

```powershell
cd claude-workspace/scripts
python _smoke_lab_access.py --dir ..\cc-watchhair-lab --keep-up
```

## watchhair-10 · 静置只读窗冻结切口

**缺陷定性**：摆轮装校点「完成」时只拨了 `balance_fit.status='已完成'`，静置序列没有冻成只读窗，
事后等时册仍能把无窗完成刷成可测等时（装校链路 + 等时链路两处假绿）。

**修复契约**：完成落账与静置只读窗在同一 `BEGIN IMMEDIATE` 事务内捆死——
窗空（无任何测读）则整笔回滚，完成态与窗皆不动、正式完成零增，并落一条
`freeze_intent(verdict='rejected_rollback')` 旁路凭证；窗非空才写 `rest_window` 窗头 +
`rest_window_row` 窗行并把完成置位，重试/并发靠 `rest_window.bal_id UNIQUE`、
`window_no UNIQUE` 与 `IntegrityError` 幂等认领保证「双完成不双窗」。

- 两套读集合分叉：裸完成 `balance_fit.status='已完成'`（raw，含假绿）vs
  与非空只读窗 JOIN 的 `completed_bound`（正式完成）。等时待办与等时写口只认窗集合，
  无窗完成一律 400（`window_not_frozen` / `freeze_window_empty`）。
- 乙轨双轨分流：完成意图沉 `freeze_intent` 旁路凭证；被拒意图在正式冻窗后升正
  `promoted`；未冻序列可经 `POST /api/freeze/archive-sweep` 沉入只读归档层 `rest_archive`。
- 红账四类：`red_windowless_completed`（完成有、窗无）、`red_orphan_window`（窗有、完成无）、
  `red_empty_window`（空窗）、`duplicate_windows`（重复窗），由
  `GET /api/freeze/reconcile` 账实联查输出；检定闸 `hair_gate.snapshot()` 新增
  `rest_window` readiness 检查，红账进 `triage()`。
- 前端：摆轮装校页（`balances.html`）新增「完成落账」捆窗卡与窗灯徽（绿=完成徽亮·窗已冻；
  红=窗灯红·拒入；灰=完成徽不亮·无窗），拒因进装校详情；等时页（`isochrons.html`）
  新增「等时待办 · 只读窗集合」与冻结序列卡；新增附页 `freeze.html`（账实联查、窗册、
  旁路凭证、归档层）。

### 测试（TDD：先红后绿，25 个契约测试 + 2 个既有测试）

```bash
python -m pytest tests/test_wh_freeze_alpha.py tests/test_wh_freeze_beta.py tests/test_wh_freeze_race.py -q
python -m pytest tests/ -q          # 全套 27 passed
```

- `test_wh_freeze_alpha.py`（11）：甲轨缺窗整笔回滚、状态/窗/完成条数皆不动、红账灯、observer 403、双完成幂等。
- `test_wh_freeze_beta.py`（10）：乙轨读集合分叉、等时拒无窗、意图升正、归档层、附页、检定闸联动。
- `test_wh_freeze_race.py`（4）：同摆轮并发双完成、HTTP 并发双请求、同游丝批双摆轮并发、UNIQUE 兜底。

### 交付脚本（纯标准库，`scripts/`）

```bash
# 1) 静置只读窗并发双请求脚本：自启临时 Tornado（/dev/shm 临时库），
#    覆盖甲轨回滚 / 乙轨种红+同拒 / 屏障并发双完成 / 同游丝批 / API↔SQL 账实核对 / 七页可达
python scripts/wh_freeze_concurrency.py

# 打已运行服务（如 docker compose 后的 http://127.0.0.1:14309）
python scripts/wh_freeze_concurrency.py --base-url http://127.0.0.1:14309

# 2) 只读窗联查核对账实（直连 SQLite，mode=ro 只读；有红账退出码 1）
python scripts/wh_freeze_reconcile.py --db /data/watchhair.sqlite3
python scripts/wh_freeze_reconcile.py --base-url http://127.0.0.1:14309

# 3) 五页主链走查：机芯入台→游丝选配→摆轮装校(捆窗)→等时性测→走时走字→出厂检定签
python scripts/wh_five_page_walkthrough.py
```

### 本地起服务（不依赖 docker）

```bash
python -m venv /tmp/wh-venv && /tmp/wh-venv/bin/pip install -r backend/requirements.txt
WATCHHAIR_DATA=/tmp/wh-data WATCHHAIR_PORT=14300 \
  LAB_FRONTEND=/workspace/frontend PYTHONPATH=/workspace/backend \
  /tmp/wh-venv/bin/python -m main        # cwd=/workspace/backend
# 浏览器打开 http://127.0.0.1:14300/login，dispatcher/watchhair
```

关键 API：`GET /api/freeze/reconcile|windows|todo|intents|archive`、
`POST /api/balances/{id}/complete`（body `{"readings":[...]}` 或逗号字符串；空序列即拒）、
`POST /api/balances/{id}/rest`（暂存静置序列）、`POST /api/freeze/archive-sweep`（写口，dispatcher）。
