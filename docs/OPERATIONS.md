# 轴温监测与限速工单工作台 —— 盲区响应策略交付与操作说明

本交付在既有“采集 → 去重修订 → 配对诊断 → 工单 → 信号派发 → SQLite 读回”
安全链路上，新增**盲区期间的逐轴处置策略（per-axle）**以及工单实际执行时的
**版本 / 范围 / 代次闸门**。CLI 与 HTTP 复用同一个 `Workbench` 业务服务；
`fault-replay` 场景与 `scripts/http_chain_smoke.py` 都是对真实业务逻辑的端到端
驱动，不是两份静态展示结果。

- 选定策略：**逐轴处置（per-axle）**。
- 选定样本：`K27/ax1` 探头漂移、`K41/ax2` 真实热轴（仅该轴 60 km/h）、
  `K58/ax3` 复测缺失（检查拦停），补测 `81,81` 后 `K58` 改判探头漂移并签校准。
- 结论、活动方案、工单目标、可自动执行的列车轴位在同一条链路上严格一致；
  旧代次工单与回执原样保留在 SQLite，但不再能驱动自动信号。

---

## 1. 复跑方式（Python 3.11，纯标准库）

```bash
# 仓库根目录 /workspace
python3 --version            # Python 3.11.x

# 1) 全量回归（原有 53 个 + 新增 26 个 = 79 个测试）
PYTHONPATH=src python3 -m unittest discover -s tests -p "test_*.py"

# 2) 一键交付校验：回归 + fault-replay + fuzz + 真实 socket HTTP 烟测
bash scripts/delivery_checks.sh

# 3) 单独运行新增的盲区全链路（默认每次使用全新临时 SQLite，自动重开校验）
PYTHONPATH=src python3 -m axlewatch fault-replay
# 或指定持久化库（请使用新路径；同一库重复跑会因工单已消费而使对照断言失败）
PYTHONPATH=src python3 -m axlewatch fault-replay --db ./blind-chain.db

# 4) 既有入口保持可用
PYTHONPATH=src python3 -m axlewatch demo      # 旧的“完整才出方案”链路
PYTHONPATH=src python3 -m axlewatch fuzz --seed 11 --turns 16
PYTHONPATH=src python3 -m axlewatch bench --samples 2000 --runs 3
python3 run.py fault-replay                  # run.py 已自带 src 路径引导
```

交付校验产物保存在 `docs/evidence/`：

| 文件 | 内容 |
|---|---|
| `test-results.txt` | 79 个测试的 verbose 日志（`Ran 79 tests ... OK`） |
| `fault-replay.json` | 48 项链路/对照/读回检查的完整 JSON 报告（`all_checks=true`） |
| `http-smoke.txt` | 20 项真实 HTTP 检查全部 PASS |
| `fuzz.json` | 乱序/平移不变性探针（`all_checks=true`） |
| `bench.json` | 2000 样本 × 3 轮基准 |

---

## 2. 同一业务样本与诊断结论（十进制精确）

部署固定区段 `Donghuan-line-7`，登记三个目标，当前传感器修订均为 `4`，
诊断阈值 `hot=85`、`drift=5`、`max_spread=1`，规则版本 `rule_version=1`，
诊断规则族 `axle-pair-v1`。

| 轴位 | 主探头读数 | 便携复测读数 | 均值/跨度/残差（Decimal） | 诊断状态 | 依据 |
|---|---|---|---|---|---|
| `K27/ax1` | `86,87` | `78,78` | 主均值 `86.5`（跨 `1`）；复测均值 `78`（跨 `0`）；残差 `8.5` | `sensor-drift` | 复测 `78 ≤ 85` 未热，但 `|残差|=8.5 ≥ 5` |
| `K41/ax2` | `93,94` | `93,94` | 两侧均值 `93.5`，跨均 `1`，残差 `0` | `bearing-hot` | 独立复测均值 `93.5 > 85` |
| `K58/ax3`（初始） | `91,92` | 无有效复测（仅有一条 `valid:false` 的 `99` 槽） | 主均值 `91.5`（跨 `1`）；复测样本数 `0` | `insufficient-retest` | 缺少独立且足够稳定的复测对，保持盲区 |
| `K58/ax3`（补测后） | `91,92` | `81,81`（证据修订 2） | 复测均值 `81`（跨 `0`）；残差 `91.5-81=10.5` | `sensor-drift` | 复测 `81 ≤ 85`，残差 `10.5 ≥ 5`，判定探头漂移而非热轴 |

初始批次 12 行的摄入结果（见 `docs/evidence/fault-replay.json` 的
`early_intake`）：

- `inserted=11`：12 行中 `k27p1` 的完全重送与首条内容、身份
  `(key, evidence_revision=1)` 完全一致，计入 `replayed=1`，不重复落库；
- `rejected=[]`：无效槽 `k58-mask`（`value=99, valid=false, reason=masked`）
  解析成功并**保留**在 `measurements` 表，诊断时进入 `isolated`
  （`{"key":"k58-mask","reason":"masked"}`），不参与配对；
- 补测两条 `k58r1/k58r2=81`（`evidence_revision=2`）`inserted=2`；
  对同一补测批次再完整重送一次：`inserted=0, replayed=2`，两次 digest 相同。

单条到达、整体逆序、补测逐条分批、固定种子乱序分块、完全重送五种到达方式
得到的 `DiagnosisReport.payload()` 完全相等（报告
`ordering_invariance.all_equal=true`）。两路同时平移 `+10` 时残差与各自跨度
不变（既有 `fuzz` 与 `tests/test_paired_analysis.py` 覆盖），而绝对热轴按平移后
温度判断（`K27` 平移后复测 `88 > 85` → `bearing-hot`）。

---

## 3. 正常完整工单链（实际运行记录）

以下 ID/代次取自 `docs/evidence/fault-replay.json`（内容寻址，全新库复跑得到
相同的 plan/order 短 ID；收据 ID 亦由 `order_id+车+轴+代次` 确定性派生）。

### 阶段 A：盲区期间签发第 1 代活动方案 `per-axle-blind`

`POST /v1/plans/issue`（body `{"strategy":"per-axle"}`）→
`generation=1`，`plan_id` 前缀 `d5334b07a4a2bb49`，
`diagnosis_digest` 前缀 `214c0676862644d2`，`active=true`，
`blind=["K58/ax3"]`，`issued=3`：

| 序列 | 工单目标 | 工单类型 | 限速 | 绑定传感器修订 | order_id 前缀 | 业务义务 |
|---|---|---|---|---|---|---|
| 1 | `K27/ax1` | `calibration` | — | 4 | `244d3a8edb7cd59e` | 安排探头校准 |
| 2 | `K41/ax2` | `axle-speed-limit` | **60 km/h** | 4 | `5a2e5f94514389a4` | 仅对 `K41/ax2` 执行 60 限速 |
| 3 | `K58/ax3` | `inspection-stop` | —（拦停） | 4 | `69c31393a06b5b9b` | 检查拦停，该轴不得自动放行 |

此时 `K27`、`K41` 是已验证对象，分别在自己的工单范围内受控运行；
`K58` 的局部盲区由拦停工单兜底，不影响其他列车/轴位，也不存在区段级降速。

### 阶段 B：盲区期派发对照（第 1 代方案仍为当前方案）

对第 1 代工单依次发起 `POST /v1/dispatch`（CLI/HTTP 同一闸门），结果与期望
逐条一致（报告 `dispatch_contrast_generation_one`，8/8 OK）：

| 用例 | 工单 | 请求车/轴 | 现场修订 | 请求代次 | 实际返回 | 是否落收据 |
|---|---|---|---|---|---|---|
| 未知工单 | `order-id-that-does-not-exist` | `K41/ax2` | 4 | 1 | `unknown-order` | 否 |
| 错误轴位 | K41 的 60 工单 | `K58/ax3` | 4 | 1 | `wrong-axle-scope` | 否（工单仍 open） |
| 旧传感器修订 | K27 校准工单 | `K27/ax1` | **3** | 1 | `stale-sensor-revision` | 否（工单仍 open） |
| 请求代次指向别处 | K58 拦停工单 | `K58/ax3` | 4 | **2** | `plan-generation-mismatch` | 否 |
| 正常执行 K27 校准 | `244d3a8e…` | `K27/ax1` | 4 | 1 | `work-order-applied` | 是，收据前缀 `cb15b683524b` |
| 正常执行 K41 60 | `5a2e5f94…` | `K41/ax2` | 4 | 1 | `work-order-applied` | 是，收据前缀 `b2fee2851388` |
| 正常执行 K58 拦停 | `69c31393…` | `K58/ax3` | 4 | 1 | `work-order-applied` | 是，收据前缀 `8713d5cbbe11` |
| 重复执行 K41 | 同上 | `K41/ax2` | 4 | 1 | `order-already-consumed` | 否（唯一约束 + 状态闸） |

### 阶段 C：补测后签发第 2 代方案，旧方案被替代

摄入 `K58/ax3=81,81` 后再次 `issue(strategy="per-axle")` →
`generation=2`，`plan_id` 前缀 `fb6bf19bfd604c4a`，
`diagnosis_digest` 前缀 `f283036ef60fd670`，模式 `per-axle`、`blind=[]`，
`issued=3`，三张全新内容寻址工单（与第 1 代 order_id 完全不同）：

| 序列 | 目标 | 类型 | 限速 | order_id 前缀 | 与第 1 代的关系 |
|---|---|---|---|---|---|
| 4 | `K27/ax1` | `calibration` | — | `e6805a3869dc82ad` | 新证据摘要下的新代次校准单 |
| 5 | `K41/ax2` | `axle-speed-limit` | **60** | `3c527d5fe4d90807` | 结论不变，仍只约束该轴 60 |
| 6 | `K58/ax3` | `calibration` | — | `c17ba5cb94aa4f39` | 替代第 1 代的 `inspection-stop` |

第 1 代方案在第 2 代生效后**不再是当前可执行方案**。对旧工单的派发对照
（报告 `dispatch_contrast_generation_two`，9/9 OK）：

| 用例 | 请求 | 实际返回 | 说明 |
|---|---|---|---|
| 旧 K58 拦停工单（已执行过，用原始请求重放） | `K58/ax3, rev4, gen1` | `plan-superseded` | 代次闸先于状态闸：旧方案已被 gen2 替代，拒绝自动信号 |
| 旧 K41 60 工单重放 | `K41/ax2, rev4, gen1` | `plan-superseded` | 同上 |
| 新 K58 校准单 + 现场旧修订 `7` | `K58/ax3, rev7, gen2` | `stale-sensor-revision` | 拒绝且工单保持 open |
| 新 K27 校准单 + 错误轴位 `K58/ax3` | — | `wrong-axle-scope` | 拒绝 |
| 新 K41 60 单但请求代次填 `1` | `K41/ax2, rev4, gen1` | `plan-generation-mismatch` | 请求所指代次与工单绑定代次不一致 |
| 执行 gen2 K27 / K41 / K58 三张单 | 各自目标，rev4，gen2 | 全部 `work-order-applied` | 收据前缀分别 `fb0249075080`、`765225f0233e`、`13fd6353b2e5` |
| 重复执行 gen2 K58 | 同请求 | `order-already-consumed` | 拒绝 |

为覆盖“**旧工单仍 open 时被新方案替代**”这一关键边界，报告
`open_superseded_probe` 在独立内存库中只签发两代方案、不消费第 1 代工单：
open 的旧 K58 拦停单在 gen2 后派发仍明确返回 `plan-superseded`（两次），
而 gen2 新 K58 校准单正常受理、gen2 K41 单配 `gen1` 请求返回
`plan-generation-mismatch`（4/4 OK）。

### 阶段 D：SQLite 重开读回

`fault-replay` 在 `Workbench` 关闭后用同一 SQLite 路径重新打开并校验
（`readback`，`ok=true`），并由 `tests/test_blind_chain.py` 再次独立重开：

- `plans=2`：`gen1 per-axle-blind/per-axle`、`gen2 per-axle/per-axle`；
- `orders=6`、`claims=6`、`measurements=13`；
- 6 张工单最终均为 `consumed`，6 张收据的 `train_id/axle_id/
  installed_sensor_revision/plan_generation` 与成功派发请求逐字段一致；
- 旧 K58 拦停工单及其 gen1 收据原样可读；`GET /v1/orders`、
  `GET /v1/status` 始终返回全部历史；
- 重开后对已消费旧单再派发仍被拒（`tests/test_dispatch_gates.py`
  `TestGateAcrossReopen`）。

HTTP 实测库 `/tmp/http-chain2.db` 的跨进程读回同样显示：gen1 的 K27 校准与
K41 60 两张单在 HTTP 烟测中未被消费、状态仍为 `open`，但因所属 gen1 已被
gen2 替代，`GET /v1/signals` 的 `enforceable_orders` 只包含 gen2 的三张单——
“历史 open 工单”不等于“当前可自动执行工单”。

---

## 4. 所选策略的盲区边界（验收要点）

1. **盲区定义**：某登记轴位的主/复测可用样本不足 `minimum_samples=2`，或任一
   源跨度 `> max_spread=1`，诊断状态为 `insufficient-retest` /
   `unstable-retest`，进入 `report.uncertain` 与方案 `blind`。无效槽、未知轴位、
   旧传感器修订读数在配对前隔离，不能把盲区“洗”成正常。
2. **盲区期动作边界**：盲轴只得到 `inspection-stop` 检查拦停单（无速度数值、
   不可被任何下游默认放行）；已确诊的 `K27` 走校准、`K41` 走且仅走该轴
   `60 km/h` 限速。其他已验证对象不被连坐降速、继续运行。
3. **工单范围边界**：每张工单的目标是 `train_id/axle_id` 精确字符串，派发请求
   的车/轴必须与其完全相等；`K41/ax2` 的 60 单不会作用到 `K58/ax3`，反之亦然。
4. **版本边界**：派发请求必须同时满足“请求代次 == 工单所属方案代次”且“该方案
   是本区段最新可执行方案”。补测引发的新证据摘要产生 gen2 后，gen1 的一切工单
   （含 K58 拦停）自动退出信号可执行集；历史与收据保留但不再影响自动信号。
5. **速度解释边界**：逐轴策略不签发任何区段限速，因此不存在 80 与 60 的叠加；
   `K41/ax2` 的有效限速恒为其轴级工单 `60`（`/v1/signals` 的
   `effective_speed_limits={"K27/ax1": …无数字…, "K41/ax2": 60, …}`）。
   代码中另实现并测试了区段保守备选规则表（整段 80 素材化为每轴
   `section-speed-limit`，同时保留 K41 的 60 轴级单，
   `effective_speed_limits["K41/ax2"]=60` 取最小值），确保即使将来启用该策略，
   80 也不可能被解释成 K41 可突破 60；但本次交付实际激活、CLI/HTTP 端到端跑通
   的只有逐轴策略。
6. **执行一次性**：工单状态 `open → consumed` 与 `claims.order_id UNIQUE`
   共同保证重复派发被明确拒绝；被闸门拒绝的请求不改变工单状态、不写收据。

---

## 5. 派发闸门错误码对照（CLI / HTTP 同一实现）

闸门顺序见 `docs/SPEC.md`。所有业务拒绝在 HTTP 层均为 `200` +
`{"accepted": false, "reason": ...}`；字段缺失/类型错误为 `400`。

| reason | 触发条件 | 本样本中的复现 |
|---|---|---|
| `unknown-order` | 工单 ID 不存在 | 用 `order-id-that-does-not-exist` 派发 |
| `wrong-axle-scope` | 请求车/轴 ≠ 工单绑定目标 | K41 的 60 单以 `K58/ax3` 请求 |
| `stale-sensor-revision` | 现场修订 ≠ 工单绑定修订（样本绑定 4） | K27 单上报 `installed_sensor_revision=3`（或 gen2 K58 单报 7） |
| `plan-not-found` | 工单关联方案行缺失 | 仅防御性分支（正常持久化不会出现） |
| `plan-not-executable` | 所属方案 `active=false` 或 `mode=withheld` | 对旧的 withheld 方案工单构造派发（单测覆盖） |
| `plan-generation-mismatch` | 请求 `plan_generation` ≠ 工单所属方案代次 | gen1 单请求填 `2`；gen2 单请求填 `1` |
| `plan-superseded` | 所属方案不是该区段最新可执行方案 | gen2 生效后派发 gen1 的 K58 拦停/K41 60 单（含仍 open 的旧单） |
| `order-already-consumed` | 工单已有收据 | 对已成功执行的工单第二次派发 |
| `work-order-applied` | 全部条件通过，收据落库 | 各代次三张当前工单的正常派发 |

---

## 6. HTTP 操作说明（可照做）

```bash
# 终端 1：启动服务（--db 可换成 ./rail.db 做持久化）
PYTHONPATH=src python3 -m axlewatch --db /tmp/ops-chain.db serve --host 127.0.0.1 --port 24424

# 健康与路由
curl -fsS http://127.0.0.1:24424/healthz
curl -fsS http://127.0.0.1:24424/routes
curl -fsS http://127.0.0.1:24424/v1/signals

# 1) 摄入初始样本（仓库自带 examples/early-readings.json 为 11 行版本；
#    完整含 k27p1 重送的 12 行样本由 fault-replay / http_chain_smoke 内置）
curl -fsS -X POST http://127.0.0.1:24424/v1/readings \
  -H 'Content-Type: application/json' \
  --data @examples/early-readings.json

# 2) 签发逐轴盲区方案（响应里取 plan.generation 与 orders[].order_id）
curl -fsS -X POST http://127.0.0.1:24424/v1/plans/issue \
  -H 'Content-Type: application/json' \
  -d '{"strategy":"per-axle"}'

# 3) 派发（把 <OID>、<GEN> 换成上一步返回值；错误对照见第 5 节）
curl -fsS -X POST http://127.0.0.1:24424/v1/dispatch \
  -H 'Content-Type: application/json' \
  -d '{"order_id":"<OID_K58_STOP>","train_id":"K58","axle_id":"ax3",
       "installed_sensor_revision":4,"plan_generation":<GEN1>}'

# 4) 补测 K58，再签发新一代方案
curl -fsS -X POST http://127.0.0.1:24424/v1/readings --data @examples/supplement-readings.json
curl -fsS -X POST http://127.0.0.1:24424/v1/plans/issue \
  -H 'Content-Type: application/json' -d '{"strategy":"per-axle"}'

# 5) 历史与当前信号态
curl -fsS http://127.0.0.1:24424/v1/orders
curl -fsS http://127.0.0.1:24424/v1/status
curl -fsS http://127.0.0.1:24424/v1/signals
```

无人值守的等价 HTTP 全链路（20 项断言，含全部错误对照）：

```bash
PYTHONPATH=src python3 -m axlewatch --db /tmp/http-smoke.db serve --port 24424 &
python3 scripts/http_chain_smoke.py http://127.0.0.1:24424
# 实测：All 20 HTTP chain checks passed.（日志 docs/evidence/http-smoke.txt）
```

Docker 单容器可选部署不变：`docker compose up --build` 后访问
`http://127.0.0.1:24424/healthz`（容器内 SQLite 为 `/tmp/axlewatch.db`）。

---

## 7. 可复跑测试结果（本机 2026-12-12）

- 全量回归：`Ran 79 tests in 0.392s — OK`（原 53 个全部保持通过；新增
  `tests/test_per_axle_policy.py` 9 个、`tests/test_dispatch_gates.py` 12 个、
  `tests/test_blind_chain.py` 5 个）。完整日志：`docs/evidence/test-results.txt`。
- `fault-replay`：**48/48 检查通过**，含 8+9 个主链派发对照、4 个 open 旧代次
  对照、6 种到达不变性、摄入计数、两代方案断言与 SQLite 读回；进程退出码 0。
  完整报告：`docs/evidence/fault-replay.json`。
- HTTP 真实 socket 烟测：**20/20 PASS**（`docs/evidence/http-smoke.txt`）。
- `fuzz --seed 11 --turns 16`：`all_checks=true`，状态
  `K27/ax1=sensor-drift`、`K41/ax2=bearing-hot`、`K58/ax3=sensor-drift`
  （`docs/evidence/fuzz.json`）。
- `bench --samples 2000 --runs 3`：`linear_baseline_ok=true`，
  `throughput_samples_per_second=1393.93`，`p95_milliseconds=508.057`，
  `peak_memory_bytes=2021980`（`docs/evidence/bench.json`；数值随机器变化，
  线性基线与派发成功率是稳定性断言）。
- 直接启动器 `python3 run.py fault-replay` 与 `python3 run.py fuzz` 均验证通过。

---

## 8. 代码与契约变更清单

- `src/axlewatch/response_policy/contracts.py`：`ResponsePlan` 新增
  `strategy` 字段（默认 `complete`，旧载荷/旧测试兼容）。
- `src/axlewatch/response_policy/service.py`：新增
  `plan_per_axle_response`（选定策略）、`plan_section_conservative_response`
  （备选规则表）、`effective_speed_limits` 与工单类型/限速常量；
  `plan_complete_response` 行为保持不变。
- `src/axlewatch/signal_dispatch/service.py`：以 `evaluate_dispatch` 实现
  八步闸门与稳定 reason 码；`dispatch_workorder` 复用同一判定并保留
  一次性消费/收据语义；`dispatch_preview` 同步走闸门。
- `src/axlewatch/workorder_store/store.py`：新增
  `current_executable_plan(section_id)`（最新 active 且非 withheld 方案）；
  表结构未变，新字段全部走 JSON payload，旧库可直接重开。
- `src/axlewatch/workbench.py`：`issue(strategy=...)` 复用同一业务服务并回带
  `strategy/current_generation/effective_speed_limits`；新增 `signal_state()`，
  `status()` 增加 `signals`。
- `src/axlewatch/http_api.py`：`/v1/plans/issue` 支持 `strategy`；新增
  `GET /v1/signals` 与路由表条目。
- `src/axlewatch/blind_chain.py`（新）：样本构造、逐轴全链路场景、
  到达不变性探针、open 旧代次对照、SQLite 重开校验、`run_fault_replay`。
- `src/axlewatch/__main__.py` / `run.py`：新增 `fault-replay` 子命令与退出码；
  `run.py` 自动引导 `src/`。
- `scripts/delivery_checks.sh`、`scripts/http_chain_smoke.py`（新）；
  `.gitignore`（忽略 `*.db`/缓存/证据库文件）；文档 `docs/SPEC.md`、
  `docs/DESIGN.md`、`README.md` 与本文件更新。

未引入任何第三方依赖，未改动 Python 版本要求与 Docker 部署形态。
