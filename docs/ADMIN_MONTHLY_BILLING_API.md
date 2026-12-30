# 管理员按月账单 API（Admin Monthly Billing API）

> 适用场景：外部财务系统、成本分摊程序、定时对账脚本按自然月拉取每位成员每天的美元花销。
> 响应格式与 sub2api 的 `/api/v1/admin/usage/monthly-billing` 相同，差异见第 8 节。

---

## 1. 接口概览

| 项目     | 说明                                                                                        |
| -------- | ------------------------------------------------------------------------------------------- |
| 请求方法 | `GET`                                                                                       |
| 接口路径 | `/api/v1/team/admin/usage/monthly-billing`                                                  |
| 响应格式 | `application/json`                                                                          |
| 计费币种 | `USD`（固定）                                                                               |
| 费用口径 | 每次请求结算时按模型价格算出的美元花销（与「我的额度」「用量统计」里的花销相同），见第 5 节 |
| 统计时区 | 环境变量 `TEAM_BILLING_TIMEZONE`，默认 `Asia/Singapore`，不能通过参数覆盖                   |

---

## 2. 认证与权限

以下任意一种都可以。给外部系统用时，推荐**账单专用密钥**：它只能读这个接口，泄露了也碰不到其他数据。

| 认证方式                 | 请求头                                                                    | 说明                                                                                             |
| ------------------------ | ------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------ |
| **账单专用密钥（推荐）** | `x-api-key: <TEAM_BILLING_API_KEY>` 或 `Authorization: Bearer <同一个值>` | 在部署环境变量里设置 `TEAM_BILLING_API_KEY`（至少 32 个字符），只能访问本接口                    |
| 管理员 API 密钥          | `x-api-key: sk-...` 或 `Authorization: Bearer sk-...`                     | 管理员在「设置 → 账户」里创建，需要管理员开启 API 密钥。带有管理员的全部权限，不建议交给外部系统 |
| 管理员登录会话           | 浏览器登录后的会话                                                        | 管理员角色自动放行                                                                               |

设置账单专用密钥：

```bash
# 生成一个 64 位十六进制值，写进部署用的环境文件 .env.team（不要提交到代码仓库）
openssl rand -hex 32
# .env.team 中：
TEAM_BILLING_API_KEY=<上一步的输出>
```

然后重启服务生效：`docker compose --env-file .env.team -f docker-compose.team.yaml up -d open-webui`。不设置（默认留空）时，只能用管理员身份访问。长度不足 32 个字符时服务会拒绝启动。

> 管理员开启了「API 密钥端点限制」（`API_KEYS_ALLOWED_ENDPOINTS`）时，管理员 API 密钥也要把 `/api/v1/team/admin/usage/monthly-billing` 加进允许列表。账单专用密钥不受这个限制影响。

---

## 3. 请求参数

| 参数名  | 类型     | 必填   | 格式 / 说明                                                          | 示例      |
| ------- | -------- | ------ | -------------------------------------------------------------------- | --------- |
| `month` | `string` | **是** | 严格 7 位 `YYYY-MM`，月份 `01`–`12`。缺失或格式不对返回 HTTP `400`。 | `2026-12` |

不接受 `timezone`、`page`、`page_size` 等参数，一次返回该月所有有花销的成员。

---

## 4. 响应格式

### 4.1 顶层信封

| 字段      | 类型     | 说明                                     |
| --------- | -------- | ---------------------------------------- |
| `code`    | `int`    | `0` 表示成功；失败时等于 HTTP 状态码     |
| `message` | `string` | 成功时为 `"success"`，失败时为错误描述   |
| `reason`  | `string` | 可选，错误原因码（如 `"INVALID_MONTH"`） |
| `data`    | `object` | 业务数据，只在成功时返回                 |

### 4.2 `data`

| 字段         | 类型                 | 说明                                                                |
| ------------ | -------------------- | ------------------------------------------------------------------- |
| `month`      | `string`             | 查询的自然月，`YYYY-MM`                                             |
| `currency`   | `string`             | 固定为 `"USD"`                                                      |
| `start_date` | `string`             | 该月**实际有花销的最早日期**（`YYYY-MM-DD`）；整月没有花销时为 `""` |
| `end_date`   | `string`             | 该月**实际有花销的最晚日期**（`YYYY-MM-DD`）；整月没有花销时为 `""` |
| `total_cost` | `number`             | 该月所有成员的美元花销合计，精确等于 `sum(users[*].total_cost)`     |
| `users`      | `array<UserBilling>` | 每位成员的月度花销，没有数据时是 `[]` 而不是 `null`                 |

### 4.3 `data.users[]`

| 字段             | 类型               | 说明                                                                                         |
| ---------------- | ------------------ | -------------------------------------------------------------------------------------------- |
| `user_id`        | `string`           | 用户 ID（UUID 字符串）                                                                       |
| `username`       | `string`           | 用户名，可能为空                                                                             |
| `email`          | `string`           | 邮箱。飞书等企业登录账号返回其企业邮箱（企业授权了邮箱时），没有则为空；本地账号返回登录邮箱 |
| `name`           | `string`           | 显示名称                                                                                     |
| `enterprise_ids` | `array<string>`    | 成员登录用的企业连接 ID（与月报里的「企业 ID」相同），本地账号为 `[]`                        |
| `total_cost`     | `number`           | 该成员当月花销，精确等于 `sum(daily[*].cost)`                                                |
| `daily`          | `array<DailyCost>` | 每天的花销，只包含花销大于 0 的日期                                                          |

已删除的账号：花销照常计入，`username`、`email`、`name` 为空，`enterprise_ids` 为 `[]`，只留 `user_id`。

### 4.4 `data.users[].daily[]`

| 字段   | 类型     | 说明                                                  |
| ------ | -------- | ----------------------------------------------------- |
| `date` | `string` | 日期（`YYYY-MM-DD`，按 `TEAM_BILLING_TIMEZONE` 归日） |
| `cost` | `number` | 当天花销，美元，大于 0，最多 6 位小数                 |

---

## 5. 统计口径与对接约束

1. **费用口径**
   - 每次模型请求结算时，按当时的模型价格（含模型倍率）算出美元花销。按金额计费的套餐，这就是实际扣的额度；按次计费的套餐只扣次数，这里仍给出这次请求按价格算的金额。
   - 价格为 0 的免费模型、按 0 结算的失败请求不产生花销，不会出现。Ollama 的请求不计量。
   - 没有定价的模型在按次套餐下花销为 0。需要完整账单时，先在「模型价格」里给所有模型定价。
2. **只返回有花销的成员和日期（稀疏数组）**
   - 当月花销为 0 的成员不出现在 `users` 里，没有花销的日期不出现在 `daily` 里。
3. **起止日为实际首末日**
   - `start_date` / `end_date` 是该月实际有花销的最早和最晚日期，不是固定的 1 号到月底。查正在进行的当月时，`end_date` 就是最近一个有花销的日期。
   - 整月没有花销时仍返回 HTTP `200`，`start_date: ""`、`end_date: ""`、`total_cost: 0`、`users: []`。
4. **排序固定**
   - `users` 按当月 `total_cost` **降序**；金额相同按 `user_id` **升序**（字符串比较）。
   - 每位成员的 `daily` 按 `date` **升序**。
5. **金额精度**
   - 服务端以微美元（百万分之一美元）整数记账和汇总，没有浮点尾差，所以 `0.1 + 0.2` 返回 `0.3`。整数金额返回整数（如 `20`）。
   - 消费端做财务汇总时建议同样用十进制类型（`Decimal` / `BigDecimal`）。
6. **月边界与时区**
   - 自然月按半开区间 `[YYYY-MM-01 00:00, 次月 1 日 00:00)`，用 `TEAM_BILLING_TIMEZONE` 的本地时间。
   - 数据来自按小时汇总的用量表。单次请求明细默认 90 天后删除（`QUOTA_ENTRY_RETENTION_DAYS`），小时汇总永久保留，所以任何历史月份都能查。
   - 整点偏移的时区（如 `Asia/Singapore`、`Asia/Shanghai`、`UTC`）完全精确。半点时区（如 `Asia/Kolkata`）跨午夜的那一个小时整体归到前一天。
7. **实时性**
   - 请求结算时立即写入，当月数据是实时的。

---

## 6. 响应示例

### 6.1 正常响应（有数据）

```json
{
	"code": 0,
	"message": "success",
	"data": {
		"month": "2026-12",
		"currency": "USD",
		"start_date": "2026-12-01",
		"end_date": "2026-12-29",
		"total_cost": 109.12345,
		"users": [
			{
				"user_id": "6f1c2d3e-8a7b-4c5d-9e0f-112233445566",
				"username": "alice",
				"email": "alice@company.com",
				"name": "Alice",
				"enterprise_ids": ["acme"],
				"total_cost": 89.12345,
				"daily": [
					{ "date": "2026-12-01", "cost": 12.345 },
					{ "date": "2026-12-03", "cost": 76.77845 }
				]
			},
			{
				"user_id": "a0b1c2d3-e4f5-4a6b-8c7d-8899aabbccdd",
				"username": "",
				"email": "bob@company.com",
				"name": "Bob",
				"enterprise_ids": [],
				"total_cost": 20,
				"daily": [{ "date": "2026-12-29", "cost": 20 }]
			}
		]
	}
}
```

### 6.2 正常响应（该月没有花销）

```json
{
	"code": 0,
	"message": "success",
	"data": {
		"month": "2026-01",
		"currency": "USD",
		"start_date": "",
		"end_date": "",
		"total_cost": 0,
		"users": []
	}
}
```

### 6.3 错误响应

先检查认证，再检查参数。

| HTTP 状态码 | 场景                                                     | 响应示例                                                                              |
| ----------- | -------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| `400`       | 缺少 `month`                                             | `{"code":400,"message":"month is required, use YYYY-MM"}`                             |
| `400`       | `month` 格式错误（如 `2026-1`、`2026-13`、`2026-12-01`） | `{"code":400,"message":"Invalid month format, use YYYY-MM","reason":"INVALID_MONTH"}` |
| `401`       | 没有认证信息，或密钥、会话无效或已过期                   | `{"code":401,"message":"...","reason":"UNAUTHORIZED"}`                                |
| `403`       | 不是管理员，或管理员 API 密钥被端点限制挡住              | `{"code":403,"message":"...","reason":"FORBIDDEN"}`                                   |
| `500`       | 数据库查询失败                                           | `{"code":500,"message":"Failed to read usage records"}`                               |

---

## 7. 调用示例

### 7.1 cURL

```bash
curl -fsS \
  -H "x-api-key: ${TEAM_BILLING_API_KEY}" \
  "https://<your-domain>/api/v1/team/admin/usage/monthly-billing?month=2026-12" | jq .
```

### 7.2 TypeScript 类型

```ts
export interface MonthlyBillingEnvelope {
	code: number;
	message: string;
	reason?: string;
	data: MonthlyBillingReport;
}

export interface MonthlyBillingReport {
	month: string;
	currency: 'USD';
	start_date: string;
	end_date: string;
	total_cost: number;
	users: MonthlyBillingUserItem[];
}

export interface MonthlyBillingUserItem {
	user_id: string;
	username: string;
	email: string;
	name: string;
	enterprise_ids: string[];
	total_cost: number;
	daily: MonthlyBillingDailyCost[];
}

export interface MonthlyBillingDailyCost {
	date: string; // YYYY-MM-DD
	cost: number; // USD
}
```

### 7.3 Python

```python
from decimal import Decimal
import requests

resp = requests.get(
    "https://<your-domain>/api/v1/team/admin/usage/monthly-billing",
    params={"month": "2026-12"},
    headers={"x-api-key": "<TEAM_BILLING_API_KEY>"},
    timeout=30,
)
payload = resp.json()
assert resp.ok and payload["code"] == 0, payload

data = payload["data"]
print(f"Month={data['month']} Range={data['start_date']}..{data['end_date']} Total=${data['total_cost']}")
for user in data["users"]:
    daily_sum = sum(Decimal(str(item["cost"])) for item in user["daily"])
    print(f"  {user['name']} {user['email']}: ${daily_sum} ({len(user['daily'])} active days)")
```

---

## 8. 与 sub2api 的差异

同一个对账程序可以同时对接两边，需要注意下面几点：

| 项目       | sub2api                                 | 本平台                                                     |
| ---------- | --------------------------------------- | ---------------------------------------------------------- |
| 路径       | `/api/v1/admin/usage/monthly-billing`   | `/api/v1/team/admin/usage/monthly-billing`                 |
| `user_id`  | `int64`                                 | `string`（UUID）                                           |
| 额外字段   | 无                                      | `name`、`enterprise_ids`                                   |
| 受限密钥   | 管理员访问密钥勾选 `usage.billing.read` | 环境变量 `TEAM_BILLING_API_KEY`，只能读本接口              |
| 时区设置   | 服务端全局时区                          | `TEAM_BILLING_TIMEZONE`                                    |
| 费用口径   | `usage_logs.total_cost`（不乘分组倍率） | 按模型价格（含模型倍率）算出的金额；本平台没有用户分组倍率 |
| 金额精度   | 最多 8 位小数                           | 最多 6 位小数                                              |
| 已删除用户 | 软删除，保留邮箱                        | 删除即移除账号资料，只保留 `user_id` 和花销                |
