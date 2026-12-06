# 古籍数字化修复管理平台

图书馆登记古籍、管理修复工序与扫描批次，追踪每册从入库到数字化的全流程。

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
| 古籍登记 | `book` | 古籍 | 书名、著者、版本年代 |
| 修复工序 | `restore` | 修复单 | 古籍编号、损坏描述、修复方案 |
| 纸页检测 | `paper_test` | 检测记录 | 古籍编号、页号、纤维成分 |
| 扫描批次 | `scan_batch` | 扫描批 | 古籍编号、扫描页数、分辨率 |
| 版本比对 | `version_diff` | 比对记录 | 古籍编号、对照版本、异文条数 |
| 库房管理 | `storage` | 库房位置 | 库房编号、架号、层号 |
| 调阅记录 | `lend` | 调阅单 | 古籍编号、调阅人、调阅目的 |
| 专家鉴定 | `expert` | 鉴定单 | 古籍编号、鉴定领域、指派专家 |
| 损坏报告 | `damage` | 损坏记录 | 古籍编号、损坏类型、发现日期 |
| 数字发布 | `publish` | 数字版本 | 古籍编号、文件大小、开放范围 |
| 编目扩展 | `catalog` | 编目条目 | 古籍编号、分类号、主题词 |
| 读者反馈 | `feedback` | 反馈记录 | 古籍编号、反馈内容、反馈人 |
| 经费项目 | `grant` | 项目档案 | 项目名称、经费来源、金额 |
| 展览策划 | `exhibit` | 展览活动 | 展览主题、展品数量、开展日期 |
| 保险登记 | `insurance` | 保险单 | 古籍编号、保险公司、保额 |
| 释读记录 | `transcript` | 释读稿 | 古籍编号、原文段落、释读结果 |
| 温湿度监控 | `temp_monitor` | 环境数据 | 库房编号、记录时间、温度 |
| 缩微拍摄 | `microfilm` | 缩微胶卷 | 古籍编号、胶卷编号、拍摄帧数 |
| 装帧修复 | `bind_repair` | 装帧记录 | 古籍编号、装帧类型、修复材料 |
| 应急方案 | `emergency` | 应急记录 | 方案名称、适用场景、演练日期 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 调阅窗口与工序排期

调阅与修复两端围绕**同一册的实际占用**协作，判定逻辑集中在 `app/scheduling.py`：

- `GET /api/timeline/lend`：调阅时间线，按借出时间降序；支持 `?古籍编号=...&期间=...`
  或 `?开始=...&结束=...` 筛选（左闭右开，8:00-9:00 与 9:00-11:00 边界相接不算交叠）。
- `GET /api/timeline/lend/books/{book_id}/windows`：馆员按具体古籍定位借出与工序占用。
- `POST /api/lend/windows`：申请人在时间线选定区间后生成预约窗口回执。同一申请重试、
  刷新后再次提交都只会占用一次，返回同一张 `RV-xxxx` 回执；受理但未办理的预约不会显示为已借出。
- `GET /api/lend/windows/check`：按**具体古籍**核对借出、预计归还与工序占用期间，给出
  该册可约空档；另一册的空档不会替代被选中的那一册。
- `POST /api/lend/{id}/actions` `{"action":"确认实际借出"}`：核对同册占用后登记实际借出事实；
  事实一旦确认，后续工序排期变化或撤回申请都不会抹除，只有 `实际借出` 为真才显示为已借出。
- `GET /api/timeline/restore`：工序时间线，可按古籍 / 修复师 / 期间筛选。
- `GET /api/restore/occupancy`：修复师对照原占用，核对能否开始办理。
- `POST /api/restore/start`（或动作 `确认实际开工`）：依据预约窗口回执确认开工；已实际借出的册
  不能显示为已在库开工。
- `POST /api/restore/extend`（或动作 `延长工序安排`）：提交延期并核对冲突。与同册已受理的调阅
  预约冲突时，两份待办都保留原申请与原回执，两端经办人分别凭回执核对自己能否执行实际开工或
  实际借出及需要重新办理的事项。
- `GET /api/conflicts`：同一册上借出与工序待办的冲突汇总。

前端在「调阅记录」与「修复工序」两个模块页嵌入时间线面板（`LendTimelinePanel.vue`、
`RestoreTimelinePanel.vue`），完成查询筛选、窗口回执、实际借出/开工与延期核对。
