# 水文水资源监测系统

水文工程师、测站值守员和数据分析师共同管理水文测站的流量水位监测，记录水质采样数据和洪水预警，核验报汛数据后编制水资源公报。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 测站登记 | `station_register` | 测站档案 | 测站编号、测站名称、所在流域 |
| 水位监测 | `water_level` | 水位数据 | 关联测站、水位值、警戒水位 |
| 流量监测 | `flow_rate` | 流量数据 | 关联测站、流量值、流速 |
| 雨量监测 | `rainfall_monitor` | 雨量数据 | 关联测站、时段雨量、日雨量 |
| 水质监测 | `water_quality` | 水质数据 | 采样断面、采样深度、水温 |
| 泥沙测验 | `sediment_test` | 泥沙数据 | 关联测站、含沙量、输沙率 |
| 洪水预警 | `flood_warning` | 预警信息 | 预警编号、影响流域、预警等级 |
| 报汛电报 | `report_telegram` | 报汛档案 | 发报测站、发报时间、水情要素 |
| 仪器校准 | `instrument_calib` | 校准记录 | 仪器名称、仪器编号、校准参数 |
| 地下水监测 | `groundwater_level` | 地下水位 | 监测井号、井位坐标、地下水埋深 |
| 水资源公报 | `water_resource` | 公报档案 | 公报年份、公报范围、水资源量 |
| 水库运行 | `reservoir_oper` | 调度档案 | 水库名称、库水位、库容 |
| 流域调查 | `basin_survey` | 调查报告 | 调查流域、调查内容、地貌特征 |
| 应急演练 | `emergency_drill` | 演练记录 | 演练方案、参与单位、演练科目 |
| 资料整编 | `hydrology_archive` | 整编档案 | 整编年度、整编项目、原始数据 |
| 污染事件 | `pollution_event` | 事件档案 | 事件编号、发生河段、污染物 |
| 经费预算 | `expend_budget` | 预算台账 | 预算项目、预算年度、预算金额 |
| 公众服务 | `public_service` | 服务记录 | 服务内容、服务对象、服务方式 |

## 跨期公报证据卷（W1/W2 迟报复核场景）

水资源公报与地下水监测之间新增了一条跨期证据卷工作流，代码集中在
`backend/app/evidence_seed.py`（场景台账种子）、`backend/app/evidence_store.py`
（独立 SQLite 台账）、`backend/app/services/evidence_case.py`（状态机与证据包生成）、
`backend/app/routers/evidence.py`（接口），前端为 `/evidence` 页面
（`frontend/src/views/EvidenceVolumeView.vue`，左侧导航「跨期证据卷」，
水资源公报/地下水监测工作台右上角也有入口）。

场景固定事实（启动即落库的初始态势）：

- 2025 年长江流域水资源公报（`water_resource#1`，编制人张长江，已发布）发布时
  实际采用 **W1 三条观测** `OBS-W1-01/02/03`，各有采纳回执 `HS-W1-01/02/03`，
  归入首卷 **`EV-2025-W1-001`**（初始「待批准」）。
- 编制人（原下载人）张长江已发起下载请求 **`DL-EV-2025-W1-001`**（初始「已发起」，
  尚未取到完整文件）。
- W1 迟到资料 **`LATE-W1-001`**（`OBS-W1-L01/02` 两条）已由归期员秦归期提交
  归期复核 **`GR-2025-W1-01`**，初始恰有一项「待确认」可办理复核。
- 同一用户（张长江）曾在立项办以同一迟报试办补卷，因复核未确认被退回
  （`SUP-EV-2025-W1-001`，留痕）。
- **W2 批次仍待确认**（`OBS-W2-01/02`），任何阶段都不得进入正式公报证据卷。

任务书规定的执行顺序与对应接口（也可直接在 `/evidence` 页面点按钮完成）：

1. `POST /api/evidence/volumes/EV-2025-W1-001/approve`（批准首卷，生成 zip 证据包：
   年度公报依据、实际采用观测 CSV、采纳回执 CSV、对应查验 JSON，含 sha256）。
2. `POST /api/evidence/downloads/1/interrupt {"ratio":0.5}`（模拟下载半途断开，
   请求置「下载中断」并保留断点部分文件）。
3. `POST /api/evidence/reviews/1/confirm {"operator":"秦归期"}`（归期员确认 W1 迟报；
   两条迟到观测/回执改判「供后续勘误」，原三条采用事实与回执不变）。
4. `POST /api/evidence/downloads/retry-by-volume {"卷号":"EV-2025-W1-001","请求人":"张长江"}`
   （原下载人凭首卷号重试；非原下载人显式重试会被拒绝；成功后
   `GET /api/evidence/downloads/1/content` 取完整 zip，sha256 与台账一致）。
5. `POST /api/evidence/supplements {"关联迟报编号":"LATE-W1-001","申请人":"何立"}`
   （另一人以同一迟报试办补卷；复核未确认时返回 `ok:false` 并记「试办退回」，
   确认后受理为补卷 **`EV-2025-W1-BU-001`** 并唯一承接迟报；重复立项被拒）。
6. `GET /api/groundwater/receipt-check?迟报编号=LATE-W1-001`（地下水监测侧回执核对，
   返回「首卷重试不承接迟报 / 补卷承接迟报」的渠道判定、三条采用事实、W2 未入卷等
   可核验性结论）；`GET /api/groundwater/evidence-crosscheck` 按监测井号与
   `groundwater_level` 后续记录核对已入卷/迟到/W2 观测。
7. `GET /api/evidence/correspondence?公报年份=2025&公报范围=长江流域`
   （年度公报档案 ↔ 证据卷号 ↔ 下载/补卷号码再次对应查验；
   `POST /api/evidence/correspondence/verify` 写审计）。

其他只读入口：`GET /api/evidence`（能力目录与关键号码）、`GET /api/evidence/state`
（全量台账+汇总+不变量）、`GET /api/evidence/volumes/{卷号}/observations|receipts`、
`GET /api/evidence/volumes/{卷号}/export?kind=observations|receipts`（CSV 导出）、
`GET /api/evidence/audit`。接口文档见 FastAPI 自带的 `/docs`。

一键验收（标准库脚本，默认在临时目录启动独立服务并下载校验 zip，97 项断言）：

```bash
cd backend
.venv/bin/python scripts/evidence_scenario_check.py
# 或对已运行的服务回放：
.venv/bin/python scripts/evidence_scenario_check.py --base-url http://127.0.0.1:8000
```

证据卷台账使用独立 SQLite（`backend/runtime/evidence/evidence.sqlite3`，
可用 `WORKBENCH_EVIDENCE_DB` 覆盖），证据包目录可用 `EVIDENCE_PACKAGE_DIR` 覆盖；
不影响原有 18 个模块的 `/api/overview` 计数与通用资源路由。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
