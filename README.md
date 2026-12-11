# 【S3-SOP-016】会员空间平台 · 我的待办与团队待办查询接口

SOP 工作台的三个查询端点：**我的待办**（分组、筛选、分页）、**我的角标数**、**团队待办**（主管看本会所，集团角色跨会所），配套索引调整与 5 万条待办的基准报告。

- 技术栈：Python 3.11+ / FastAPI / SQLAlchemy 2 / Alembic / PostgreSQL 16
- 交付物：查询接口（`sop/`）、索引迁移（`migrations/versions/0001_sop_tasks.py`）、49 个测试、5 万条基准（`docs/benchmark.txt`）、测试结果（`docs/test-results.txt`）

---

## 1. 一页结论

| 验收标准 | 实现位置 | 测试 |
| --- | --- | --- |
| **AC1** 按截止时间、按业务对象两种分组结果正确 | `sop/queries.py::group_counts`（在**全量过滤结果**上聚合，不受分页影响） | `test_group_by_due_puts_overdue_first_then_dates`、`test_group_by_object_counts_every_task_by_type`、`test_group_counts_cover_the_whole_result_not_the_page` |
| **AC2** 会员经理只能看到本人与被委托的待办 | `sop/queries.py::my_scope`（`assignee_id = 我 OR delegated_from_id = 我`；再叠加 `org_id` 与 `deleted_at IS NULL`） | `test_member_sees_only_own_and_delegated_tasks`、`test_delegated_and_outgoing_flags_match_the_viewer`、`test_other_tenant_is_invisible_even_with_the_same_staff_id` |
| **AC3** 主管只能看到本会所的团队待办 | `sop/queries.py::team_scope` + `sop/main.py::check_team_access`（`member` 403、`supervisor` 越权指定他店 403、`group` 才可跨会所） | `test_supervisor_sees_every_task_of_their_site_only`、`test_supervisor_cannot_read_another_site`、`test_group_role_sees_all_sites_in_the_tenant`、`test_member_cannot_open_the_team_view` |
| **附加** 身份头不可裸信：无签名即 401，改角色即签名失效 | `sop/security.py`（HMAC-SHA256 网关签名 + 时间窗），未配置密钥时服务拒绝启动 | `test_role_tampering_breaks_the_signature`、`test_unsigned_request_is_refused_when_a_secret_is_configured`、`test_app_refuses_to_start_without_a_secret_or_dev_flag` |
| **AC4** 5 万条虚构待办下 P95 < 200 ms | `scripts/bench_50k.py`（真实 PG16.4 + 真实迁移 + COPY 造数） | `docs/benchmark.txt`：**最差 P95 = 20.7 ms**（10 个场景，各 40 次采样） |

实测（PostgreSQL 16.4，TCP + SCRAM-SHA-256，干净 venv）：

```
postgres: PostgreSQL 16.4 on x86_64-pc-linux-gnu ...
All checks passed!                              # ruff 0.17.7
Success: no issues found in 16 source files     # mypy 2.4.1
49 passed in 32.90s                             # pytest 9.2.0
```

原始输出见 [`docs/test-results.txt`](docs/test-results.txt)，基准明细与执行计划见 [`docs/benchmark.txt`](docs/benchmark.txt)。

---

## 2. 快速开始

```sh
python3 -m pip install -r requirements-dev.txt

# 1) 起一个 PostgreSQL 16（任意方式均可；下面用 Docker 举例）
docker run --rm -d --name sop-pg -p 5432:5432 \
  -e POSTGRES_PASSWORD=poc_local_pw -e POSTGRES_DB=sop postgres:16.4

export DATABASE_URL='postgresql+psycopg://postgres:poc_local_pw@127.0.0.1:5432/sop'
export SOP_TZ='Asia/Shanghai'          # 可选，默认就是 Asia/Shanghai
export SOP_GATEWAY_SECRET='poc_local_gateway_secret'   # 本地/CI 的网关签名密钥（生产由网关与 Service 共用）

# 2) 建表 + 索引（迁移是 schema 的唯一来源）
python -m alembic upgrade head

# 3) 起服务
python -m uvicorn --factory sop.main:build_app --port 8000

# 4) 质量门：清空 schema → 迁移 → ruff → mypy → pytest（需要一个可写的 QA 库）
PIC_TEST_DSN="$DATABASE_URL" python -m pytest -q

# 5) 基准：5 万条待办，跑完写 docs/benchmark.txt，P95 ≥ 200 ms 时退出码为 1
python -m scripts.bench_50k --rows 50000 --samples 40
```

> `scripts/test.sh` 是本地一体化质量门：起自带的 PostgreSQL 16.4 → 重置 schema → `alembic upgrade head` → ruff → mypy → pytest。CI 里用 GitHub Actions 的 `postgres:16.4` service，步骤相同（见 `.github/workflows/ci.yml`）。

一次真实请求（身份头由 S2-IAM 网关注入，见第 10 节）：

```sh
# 身份头由 S2-IAM 网关注入；本地手工调试时用同一个密钥签一份
python -m sop.security 00000000-0000-0000-0000-0000000a0001 \
  00000000-0000-0000-0000-0000000c0001 00000000-0000-0000-0000-0000000b0001 member
# X-Identity-Timestamp: 1765425600
# X-Identity-Signature: 8f3c…

curl -s 'http://127.0.0.1:8000/api/sop/tasks/my?due=today&group_by=due&page=1&page_size=20' \
  -H 'X-Org-Id: 00000000-0000-0000-0000-0000000a0001' \
  -H 'X-Staff-Id: 00000000-0000-0000-0000-0000000c0001' \
  -H 'X-Site-Id: 00000000-0000-0000-0000-0000000b0001' \
  -H 'X-Role: member' \
  -H 'X-Identity-Timestamp: 1765425600' \
  -H 'X-Identity-Signature: 8f3c…'
```
```json
{
  "items": [
    {
      "id": "…", "instance_id": "…",
      "template": {"name": "招商跟进 SOP", "step": "初次联系"},
      "status": "pending",
      "due_at": "2026-12-11T18:00:00+08:00", "due_date": "2026-12-11",
      "overdue": false, "escalation_level": 2,
      "delegated": false, "delegated_out": false, "relation": "owner",
      "biz_object": {"type": "lead", "id": "…", "name": "虚构客户 A"}
    }
  ],
  "groups": [{"key": "2026-12-11", "count": 1}],
  "group_by": "due",
  "page": 1, "page_size": 20, "total": 1, "total_pages": 1, "has_more": false,
  "as_of": "2026-12-11T12:00:00+08:00"
}
```

---

## 3. 接口

| 方法 / 路径 | 说明 |
| --- | --- |
| `GET /api/sop/tasks/my` | 我的待办：`status`、`due=today\|overdue\|week`、`group_by=due\|object`、`page`、`page_size` |
| `GET /api/sop/tasks/my/counts` | 角标数：`due_today`（今日到期）、`overdue`（已逾期）、`open`（未完成合计） |
| `GET /api/sop/tasks/team` | 团队待办：`site_id`、`assignee`、`template`、`overdue=true\|false`、`status`、分页 |
| `GET /api/sop/tasks/team/counts` | 主管/集团看板的角标数，规则与 `team` 列表完全一致 |
| `GET /healthz` | 健康检查，不泄露任何配置 |

**参数语义（都是显式定义的，没有"看情况"）**

- `status` 缺省 → 只看未完成（`pending`、`in_progress`）。`status=open` 同义；`status=done` / `cancelled` / `pending` / `in_progress` 精确匹配。已完成的待办不是"待办"，所以默认不出现，也不计入任何逾期数。
- `due=today` → 业务时区当天 `[00:00, 次日 00:00)`；`due=overdue` → `due_at < now` 且**未完成**；`due=week` → `[今天 00:00, 今天 00:00 + 7 天)`（不含昨天与第 7 天）。
- `overdue=true` → 逾期且未完成；`overdue=false` → 其补集（未完成且未到期，或已完成）。两个方向都是"逾期"的精确定义，不是"due_at >= now"的近似。
- `site_id`：`supervisor` 传自己的 `site_id` 允许（等价于不传），传**别人的会所**返回 `403 CROSS_SITE_FORBIDDEN`；`group` 可用它把范围收窄到一个会所。
- `page_size` 上限 100；`page < 1`、未知枚举值、缺失身份头 → `422 VALIDATION_ERROR`。

**统一错误信封**

```json
{"error": {"code": "CROSS_SITE_FORBIDDEN", "message": "supervisor may only read their own site"}}
```

| HTTP | code | 触发 |
| --- | --- | --- |
| 403 | `SUPERVISOR_REQUIRED` | `member` 调团队接口 |
| 403 | `CROSS_SITE_FORBIDDEN` | 主管指定他店 `site_id` |
| 403 | `UNKNOWN_ROLE` | `X-Role` 不在 `member/supervisor/group` 内 |
| 401 | `IDENTITY_SIGNATURE_REQUIRED` | 配置了 `SOP_GATEWAY_SECRET` 但请求没有签名头 |
| 401 | `IDENTITY_SIGNATURE_INVALID` | 签名与四个身份头不匹配（例如把 `member` 改成 `group`） |
| 401 | `IDENTITY_SIGNATURE_EXPIRED` | 时间戳超出 `SOP_IDENTITY_MAX_SKEW`（默认 300 秒） |
| 422 | `VALIDATION_ERROR` | 参数校验失败（含缺失身份头），`fields` 列出具体位置 |
| 422 | `PAGE_SIZE_TOO_LARGE` | `page_size` 超过配置上限 |

---

## 4. 配置（全部来自环境变量，仓库内无凭据）

| 变量 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- |
| `DATABASE_URL` | 是 | — | SQLAlchemy DSN（`postgresql+psycopg://…`）；缺失时启动即报错，不使用内置默认口令 |
| `SOP_GATEWAY_SECRET` | 生产必填 | — | 与网关注入身份共用的 HMAC-SHA256 密钥；未设置且未开开发模式时**服务拒绝启动** |
| `SOP_ALLOW_UNSIGNED_IDENTITY` | 否 | 关 | 仅本地/测试用：`1` 时接受未签名身份头（CI 与本地夹具使用） |
| `SOP_IDENTITY_MAX_SKEW` | 否 | 300 | 身份签名时间戳允许的偏差（秒） |
| `SOP_TZ` | 否 | `Asia/Shanghai` | 业务时区，决定"今日/本周"的自然日边界 |
| `SOP_PAGE_SIZE_DEFAULT` / `SOP_PAGE_SIZE_MAX` | 否 | 20 / 100 | 默认与最大分页大小 |

## 5. 数据范围（AC2 / AC3 的核心）

| 角色 `X-Role` | 范围 | 判定 |
| --- | --- | --- |
| `member`（会员经理） | 本人 + 被委托 | `assignee_id = 我 OR delegated_from_id = 我` |
| `supervisor`（主管） | 本会所 | `site_id = 我的 X-Site-Id`，且不能指定他店 |
| `group`（集团） | 本集团（租户）全会所 | `org_id = 我的 X-Org-Id`，可选 `site_id` 收窄 |

- 每条 SQL 都带 `org_id = 我的租户`，**即使身份头被伪造/串号也不可能读到别的租户**（`test_other_tenant_is_invisible_even_with_the_same_staff_id`、`test_group_role_stays_inside_its_tenant`）。
- 软删除（`deleted_at IS NOT NULL`）在列表、分组计数、角标数三处一致排除。
- 被委托的口径：`assignee_id` 是**被委托人**，`delegated_from_id` 是**委托人**。
  - 被委托人看到它，`relation=delegatee`、`delegated=true`；
  - 委托人仍然看到它（否则委托出去就从自己视野里消失了），`relation=delegator`、`delegated_out=true`；
  - 这两种身份都算在各自的"我的待办"和角标数里（`test_counts_include_delegated_and_exclude_finished_or_deleted`）。

---

## 6. 排序、分页与分组

- **稳定排序**：`ORDER BY due_at ASC, id ASC`。只按 `due_at` 排序时，同一时刻的多条待办在两次查询里顺序不定，翻页会重复或漏行；`id` 作为唯一 tie-breaker（`test_equal_due_at_rows_are_ordered_by_id`、`test_pages_partition_the_result_without_gaps_or_repeats`）。
- **分页**：`total`、`total_pages`、`has_more` 与当前页一起返回。
- **`group_by=due`**：`overdue` 单独一组排最前，其余按业务时区日期升序。逾期组只收"逾期且未完成"，已完成的历史任务归到它自己的日期组（`test_status_filter_returns_finished_work`）。
- **`group_by=object`**：按 `biz_object_type` 分组，按数量降序、同数量按类型名升序。
- **分组计数在全量过滤结果上聚合**：一次 `GROUP BY` 子查询，与当前页无关，所以第 3 页的分组数字不会变成"本页 3 条"（`test_group_counts_cover_the_whole_result_not_the_page`）。

---

## 7. 索引调整

所有索引都是**部分索引**：`WHERE deleted_at IS NULL`，个人视图再加 `status IN ('pending','in_progress')`。软删除行永远不会被查询，不该占索引页；默认个人列表只看未完成，热索引越小越容易常驻缓存。

| 索引 | 列 | 谓词 | 服务的查询 |
| --- | --- | --- | --- |
| `ix_sop_todo_my_open_due` | `assignee_id, due_at, id` | `deleted_at IS NULL AND status IN (open)` | 我的待办（默认） |
| `ix_sop_todo_my_due` | `assignee_id, due_at, id` | `deleted_at IS NULL` | 我的待办 `status=done/cancelled` |
| `ix_sop_todo_delegated_open_due` | `delegated_from_id, due_at, id` | `deleted_at IS NULL AND status IN (open)` | 我委托出去的待办 |
| `ix_sop_todo_delegated_due` | `delegated_from_id, due_at, id` | `deleted_at IS NULL` | 同上（含已完成） |
| `ix_sop_todo_site_due` | `site_id, due_at, id` | `deleted_at IS NULL` | 主管团队视图 |
| `ix_sop_todo_site_assignee_due` | `site_id, assignee_id, due_at, id` | `deleted_at IS NULL` | 团队视图按执行人筛选 |
| `ix_sop_todo_site_template_due` | `site_id, template_name, due_at, id` | `deleted_at IS NULL` | 团队视图按模板筛选 |
| `ix_sop_todo_org_due` | `org_id, due_at, id` | `deleted_at IS NULL` | 集团视图 / 租户边界 |
| `ix_sop_todo_biz_object` | `biz_object_type, biz_object_id` | `deleted_at IS NULL` | 按业务对象反查待办 |

每个索引都以 `due_at, id` 结尾，正是接口的 `ORDER BY`，因此索引扫描出来的行已经是分页顺序，不需要对 5 万行做排序。

**执行计划的实际情况（照实写）**：个人列表的 `WHERE (assignee = me OR delegated_from = me)` 是一个 OR，PostgreSQL 无法把两个有序索引合并成有序结果，所以默认查询（无日期条件）选择 `ix_sop_todo_org_due` 顺序扫描、边扫边过滤——实测扫 1,147 行就凑满 20 条，0.72 ms。加上 `due=today` 这类强过滤条件后，计划器改用 `BitmapOr(ix_sop_todo_my_open_due, ix_sop_todo_delegated_open_due)` + 小排序，6 行命中、0.07 ms。最坏情况是**没有任何待办的成员**（必须把有序索引走到末尾才能回答"空页"），实测 P95 5.9 ms，仍远低于 200 ms 预算。

---

## 8. 基准（AC4）

`scripts/bench_50k.py`：用**真实迁移**建 schema → 关掉二级索引 `COPY` 50,000 行 → 重建索引 + `ANALYZE` → 通过 ASGI 应用（与生产同一代码路径）每个场景预热 5 次后采样 40 次。

```
database : PostgreSQL 16.4
rows     : sop_todo 50,000 / 5 sites / 60 staff / 12 templates
load     : 6.8s (COPY + ANALYZE，含索引重建)
scenario                                      P50 (ms)  P95 (ms)
GET /my (default: open, group_by=due)             11.2      14.2
GET /my?due=today                                  5.5       8.3
GET /my?due=week&group_by=due                      6.4      10.0
GET /my?group_by=object                            7.5       8.9
GET /my (member with no tasks)                     5.0       5.9
GET /my/counts                                     3.8       4.4
GET /team (supervisor, own site)                   8.8      10.4
GET /team?overdue=true&assignee=…                  3.8       4.3
GET /team (group, whole tenant)                   16.4      20.7
GET /team/counts (supervisor)                     10.0      13.8
```

最差 P95 = **20.7 ms**，预算 200 ms（约 10 倍余量）。

**可复现性**：造数脚本的行 id 由计数器派生（`uuid.UUID(int=100_000+i)`），不是随机 UUID，因此同一版本重复运行得到完全相同的行集、`ORDER BY due_at, id` 顺序与分组计数——基准数字可以逐字节复现。生产数据里 `id` 是插入时分配、此后不再变化的主键，所以"同一份数据的分页边界稳定"成立；它不承诺两个不同数据集之间的并列行顺序相同。完整表格与三段 `EXPLAIN (ANALYZE, BUFFERS)` 见 [`docs/benchmark.txt`](docs/benchmark.txt)。

---

## 9. 数据模型与迁移

| 表 | 用途 | 关键约束 |
| --- | --- | --- |
| `sop_template` | SOP 模板 | 平台七列 |
| `sop_instance` | 模板在某会所的一次实例化 | `template_id → sop_template.id` |
| `sop_todo` | 待办（本单主表） | `status`/`escalation_level` CHECK；`instance_id` 外键；9 条部分索引 |

三张表都带平台统一七列 `id(UUID) / org_id / site_id / created_at / created_by / updated_at / deleted_at`。`template_name`、`step_name`、`biz_object_*` 在 `sop_todo` 上做了反规范化——列表页因此**不需要 JOIN**，这也是 5 万条下 P95 只有十几毫秒的原因之一（模板改名时由上游工单回写，见第 11 节）。

迁移 `0001_sop_tasks` 是 schema 的唯一来源：`python -m alembic upgrade head` 从空库建出全部表与索引，`downgrade base` 干净回退（`test_migration_round_trip`）。`tests/test_migration.py` 直接查 `pg_indexes`，逐条断言 9 个索引及其部分谓词真实存在——索引不是"写在 README 里"，是测出来的。

---

## 10. 集成点（S2-IAM 未就绪，先接口桩）

| 现在（桩） | 接 S2-IAM 时替换为 |
| --- | --- |
| 网关用 `SOP_GATEWAY_SECRET` 对 `org|staff|site|role|timestamp` 做 HMAC-SHA256，注入四个身份头 + `X-Identity-Signature` / `X-Identity-Timestamp` | 换成 S2-IAM 的 JWT/JWKS 验签（替换 `sop/security.py::verify_identity`），端点与数据范围规则不变 |
| 角色 → 范围映射写死为 `member/supervisor/group` | 由 IAM 的角色表下发；映射表集中在 `sop/identity.py::ROLE_SCOPE` |
| `template_name` / `step_name` / `biz_object_*` 由写入方（SOP 引擎、业务对象工单）维护 | 若改为实时 JOIN，替换 `sop/queries.py` 的取数函数即可，接口契约不变 |

**安全前提**：服务本身不对外暴露；它假定请求头由可信网关注入。`X-Site-Id` 是"我自己的会所"，不是调用方可选的查询参数——想查别的会所只能靠 `group` 角色，这一点由服务端再校验一次（`CROSS_SITE_FORBIDDEN`），不把租户边界交给网关单点负责。

---

## 11. 测试（49 例，全部真库）

| 文件 | 数量 | 覆盖 |
| --- | --- | --- |
| `tests/test_my_tasks.py` | 15 | AC1 两种分组、AC2 本人/被委托/软删除/跨租户、默认状态、`due` 三种边界、参数校验 |
| `tests/test_team_tasks.py` | 11 | AC3 本会所、越权 403、集团跨会所与收窄、成员 403、未知角色、执行人/模板/逾期筛选、分页、团队角标 |
| `tests/test_counts.py` | 3 | 今日/逾期/未完成角标、被委托计入、已完成/软删除/跨租户排除、与列表 `total` 一致 |
| `tests/test_pagination.py` | 4 | 分页划分无重复无遗漏、`due_at` 相同按 `id` 稳定、`total_pages/has_more`、空结果 |
| `tests/test_contract.py` | 5 | OpenAPI 路径、字段契约、错误信封、`as_of` 时区 |
| `tests/test_migration.py` | 4 | 迁移 head、9 个部分索引谓词、索引前缀覆盖、降级/升级往返 |
| `tests/test_identity.py` | 7 | 签名通过、改角色即失效、缺签名 401、过期 401、时间窗边界、无密钥拒绝启动、签名绑定全部身份字段 |

共 49 例。测试夹具使用**固定时钟** `2026-12-11T04:00:00Z`（= Asia/Shanghai 12:00），所有"今天/本周"边界断言与运行时间无关。

---

## 12. 已知限制（明确写出来）

1. **"今日"按业务时区（默认 `Asia/Shanghai`）的自然日**，不是 UTC、也不是服务器本地时区；跨时区部署时用 `SOP_TZ` 配置，测试断言的是边界值本身。
2. **`due=week` 是"今天起 7 天"的滚动窗口**，不是 ISO 周（周一到周日）。若客户要自然周，改 `sop/queries.py::apply_due` 一处即可。
3. **默认只返回未完成**。想看全部历史要显式 `status=done` / `cancelled`；没有"all"枚举，避免前端忘记传参时把已完成任务混进待办列表。
4. **分组只有 `due` / `object` 两种**。按执行人、按优先级的分组不在本单范围（团队接口提供 `assignee` 筛选，但没有 group_by）。
5. **`total` 是精确计数**，每页多一次 `COUNT(*)`；这是为了让 `total_pages` 可信。若后续数据量到百万级，可改为游标分页 + 估算总数，届时接口契约需要一起改。
6. **身份校验是桩但不再是裸信任**：用共享密钥 HMAC + 5 分钟时间窗校验网关注入的身份，未配置密钥时服务拒绝启动；它仍不是完整的会话/JWT 校验，接 S2-IAM 时替换 `sop/security.py::verify_identity` 即可。
7. **`biz_object_name` 是写入时的快照**：业务对象改名后待办列表显示旧名，需上游更新或换 JOIN。
8. **基准数据是程序生成的虚构数据**（5 会所 / 60 员工 / 12 模板 / 4 类业务对象），分布见 `scripts/bench_50k.py`；真实数据倾斜更极端时，`ix_sop_todo_org_due` 的顺序扫描可能变慢，但预算是 200 ms，当前最差 20.7 ms 仍有约 10 倍余量。

---

## 13. 目录结构

```
sop/
  config.py        环境变量（DATABASE_URL / SOP_TZ / 分页上限），仓库内无凭据
  db.py            engine / session 工厂
  models.py        SQLAlchemy 2 模型 + 索引定义（部分索引谓词集中在 OPEN_PREDICATE）
  identity.py      X-Org-Id / X-Staff-Id / X-Site-Id / X-Role → Principal，角色→范围
  security.py      网关身份的 HMAC-SHA256 验签 + 时间窗（`python -m sop.security` 可本地签一份）
  queries.py       范围、due/status 过滤、稳定排序、分组计数、序列化、角标
  errors.py        统一错误信封
  main.py          三个端点 + 健康检查（create_app / build_app 工厂）
migrations/        Alembic（单版本 0001_sop_tasks，含 9 条部分索引）
scripts/           test.sh（质量门）、bench_50k.py（5 万条基准）、pg_start.sh、pg_stop.sh、env.sh
tests/             49 例（真 PG16.4，固定时钟）
docs/              test-results.txt、benchmark.txt
.github/workflows/ci.yml   Python 3.11/3.12 × PostgreSQL 16.4，迁移 + lint + 类型 + 测试 + 基准
```

---

## 14. 数据与保密

- 仓库内全部为**虚构数据**：`scripts/bench_50k.py` 生成的对象名一律为"虚构业务对象 000001"这类占位；测试夹具里是"虚构客户 A"。不含任何真实个人信息、企业信息或客户名称。
- 身份不是裸信任：网关签名缺失/被篡改/过期一律 401，且未配置 `SOP_GATEWAY_SECRET` 时服务拒绝启动（`SOP_ALLOW_UNSIGNED_IDENTITY` 只给本地与 CI）。
- 无任何境外第三方 SDK，运行时依赖只有 FastAPI / SQLAlchemy / Alembic / psycopg / uvicorn，全部可在客户私有云内网安装。
- 配置与凭据只从环境变量读取；仓库内没有口令、令牌或连接串（测试用 DSN 由 `PIC_TEST_DSN` / `DATABASE_URL` 传入）。
- 依赖版本在 `requirements.txt` / `requirements-dev.txt` 中**精确锁定**，CI 与本地跑的是同一组版本（PostgreSQL 16.4、Python 3.11 与 3.12 双矩阵）。
