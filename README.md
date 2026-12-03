# 会议物资返还台长停留复看

渡桥公共会议服务中心四人返还流程组，轮值六个返还工位的纯后端工作流。巡场只遇见返还台尚未办完的来宾：每站仅留下站点时段、已等时长及经手物品件数，离台记录随后补登。均值把快速单件交回和讲解后多件归还揉在一起，少量长停留的工位又易被重复指派观察。按已等时长修正拟合快慢两成分（未离台者以已等时长为下限），结合尾概率和真实时长汇总站点时段，给引导领班交出可复看工位与对应的单件或多件情景。

## 本机启动

```bash
cp .env.example .env
python3 -c 'import pathlib,secrets; p=pathlib.Path(".env"); s=p.read_text(); p.write_text(s.replace("replace-with-a-random-string-of-32-or-more-characters",secrets.token_hex(32))); p.chmod(0o600)'
docker compose up -d --build --wait
curl --fail http://127.0.0.1:18333/healthz
curl --fail http://127.0.0.1:18333/api/workflow
```

直接访问 API 使用端口 19333，通过网关使用 18333，PostgreSQL 映射至 17833。所有对外端口绑定到回环地址。`/openapi.json` 提供请求与响应结构。Redis、PostgreSQL、API、后台作业和 Nginx 网关各自带健康检查。

首次启动会按 `SEED_DEMO=true` 准备 `duqiao-return-desk-D61.csv` 的合成观测及三种角色。可在容器里执行 `docker compose exec -T backend python -m scripts.seed_demo` 重跑装载。密码 `Local-badge-2026!` 仅供本地演示。非演示部署应设置独立的 `JWT_SECRET` 和 `POSTGRES_PASSWORD`，禁用 `SEED_DEMO`，并按部署环境配置 TLS。手工清理使用 `docker compose down`。只有明确要清除本地数据时才加 `-v`。

| 用户 | 角色权限 |
|---|---|
| analyst | 导入观测、提交计算、补登离台记录、提交插单、浏览并下载已发布产物 |
| reviewer | 审核门槛、记录最终结论、生成并开看复看单、读取审计、下载已发布产物 |
| reader | 查看观测、运行摘要、复看单、插单依据、预约状态和已发布产物 |

## 按班次交接

1. 分析员在 08:30 从 `POST /api/auth/login` 获得令牌。
2. 值班员通过 `GET /api/meeting-return-desk-dwell` 定位 `duqiao-return-desk-D61.csv`。自有批次通过 `POST /api/meeting-return-desk-dwell` 以名称和 JSON 行导入。
3. 通过 `POST /api/runs` 提交 `dataset_id` 及可选 `parameters`。重复请求复用 `Idempotency-Key`。
4. 运行从 `queued` 进入 `running`，最终保存 `succeeded` 或 `failed`。使用 `GET /api/runs/{id}` 获取结果。该结果的 `handoff.review_ids` 列出待复核项。
5. 审核员检查 两成分对数正态混合密度 指标 `holdout_mixture_log_gain`。门槛为 ≥ 0.045，低质量输出只能拒绝。
6. 审核员向 `PUT /api/runs/{id}/review` 写入 `approve` 或 `reject` 及说明。
7. 下游从 `GET /api/runs/{id}/release` 取带输入 SHA-256 的发布清单，并从同前缀的 `release.csv` 获取观测级或特征级交付。

登录请求样例

```bash
curl --fail http://127.0.0.1:18333/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"analyst","password":"Local-badge-2026!"}'
```

后续请求需提供 `Authorization: Bearer <access_token>`。读接口使用 `limit`、`offset` 分页。数据名称在同一工程内唯一，重复上传相同内容返回同一批次 ID。

## 容量约束交接

审批通过后，`GET /api/runs/{id}/release/badge-desk-observations?capacity=5` 生成本班次计划。
容量接受 0–500 的整数。容量为 0 时交接项为空，同时保留本批的需求摘要。下游可用返回的输入 SHA-256 定位源批次。

渡桥会务中心记录来宾归还标牌、讲义夹或会务小件的匿名巡场观测，仅以工位、散场阶段和件数汇总。导入 `duqiao-return-desk-D61.csv` 对应的 180 条记录后，由领班审批工位复看清单。

对时长取自然对数后，在训练子集用删失混合 EM 拟合两个高斯成分：已离台者贡献密度 f(t)，未离台者按已等时长下限贡献生存概率 S(e)，M 步用截尾正态条件矩填补未离台者。模型按位置标记快慢成分，用慢成分后验和全混合生存函数合筛长停留。留出集用同一删失似然计算两成分与单成分的平均对数似然差。拟合过于集中、成分支持太小、两成分间距不足、已离台样本太少或 EM 未收敛会使作业失败。时段与件数用于运营复看，拟合本身只有时长这一变量。

`capacity` 计一次工位时段观察。同一工位和时段合并成一张复看单，优先覆盖不同散场阶段。按该组单件及多件案例占比安排重演，附历史案例最高延迟与件数。实际是否更改提示牌内容由会务组决定。

验收可比较容量 0、5 和超过全部候选的清单，核对每个工位时段只有一单，再把停留时长固定后验证拟合失败。巡场交接可核对：复看单开看后跟到离台才结案；插单不足九成把握不接；到点未离台的预约改派空闲同事、无人可接记失约；晚到的离台记录补正时长且不改写已改派预约；补录与改派并发时以改派当时记录为准；同键重试不重复建单派人；原单可回读完整接单依据。

## 巡场、插单与预约交接

审批通过后，复看与插单按以下规则运转：

1. 审核员通过 `POST /api/runs/{id}/review-tasks?capacity=5` 把复看清单落成复看单，同一工位时段仍只出一单，重复提交不重复建单。
2. 复看员 `POST /api/review-tasks/{id}/open` 开看：离台记录已在册的直接结案，否则转入跟随，直到该来宾的离台记录补登才结案，结案时长以补登记录为准。
3. 分析员向来宾会话插单：`POST /api/insert-orders` 带 `dataset_id`、`session_id`、`staff_id`、当前 `elapsed_seconds` 与距下个预约的 `appointment_in_seconds`。服务按已等时长用条件生存概率估余时，离台把握 ≥ 0.9 才接单；离台记录已在册的按记录直接判定。接单即生成预约，重复请求复用 `Idempotency-Key`，重试不重复派人。
4. 后台作业每到点预约判定一次：来宾未离台就把预约改派给空闲同事（名下无待到点预约、无未离台改派单、也未在替人接单），无人可接记 `missed` 失约；来宾已按时离台记 `kept`。
5. `POST /api/leave-records` 补登离台：晚到的记录补正会话时长，已改派或已失约的预约照旧不变；判定以改派当时可见的记录为准，并随预约存档。
6. 任何角色可用 `GET /api/insert-orders/{id}` 回读原单及接单依据（模型发布号、成分参数、已等时长、预约间隔、离台把握与阈值），用 `GET /api/appointments`、`GET /api/staff` 查看预约状态与同事忙闲。

## 观测与算法

每行均需提供批次内唯一的 `id`。范围、参数默认值和错误由 `/api/workflow` 与 API 共同约束。

| 字段 | 输入范围 |
|---|---|
| `desk` | 类别字符串 |
| `return_wave` | 类别字符串 |
| `items_returned` | 1–16 |
| `elapsed_seconds` | 1–3600，巡场遇见时已等时长 |
| `departed_seconds` | 1–3600，可空；空表示巡场后仍未见离台，总时长以已等时长为下限 |

调优字段为 `review_tail`。可查阅 `backend/src/domain/algorithm.py` 中的拟合、指标和导出字段。`fixture.py` 固定模拟数据随机种子，作业保存输入哈希及算法参数。演示数据用于验证代码和交接流程，门槛为该模拟团队的验收设置。

## 源码

- `backend/src/domain/` 定义观测、删失拟合、余时估计、复核门槛和样本。
- `backend/src/routes/`、`schemas/`、`services/`、`models/` 分别处理 HTTP、数据结构、业务和查询。
- `backend/src/worker.py` 执行后台任务，并巡扫到点预约与跟随中的复看单。PostgreSQL 保存队列、领取租约、会话、复看单、插单与预约，Redis 加速唤醒并执行请求配额。
- `backend/migrations/` 保存数据库约束。角色、作业状态、审核、预约及复看单枚举同时见 `backend/src/enums.py`。
- `backend/tests/` 覆盖删失拟合、余时估计与完整巡场交接流，在 `backend/` 执行 `python -m pytest tests/`（需要可写的 PostgreSQL，连接见 `tests/conftest.py`）。

本地开发使用 Python 3.11.2，容器构建时验证补丁版本。安装 `backend/requirements.txt` 并设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET` 后，在 `backend/` 执行 `uvicorn src.app:app` 及 `python -m src.worker`。也可以直接通过 Compose 验证完整工作流。

License: MIT
