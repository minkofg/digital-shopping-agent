# 数码导购与售后 Agent

一个基于 FastAPI + Python 业务执行层的数码导购与售后智能体，支持多轮商品推荐、商品详情与对比、售后政策混合检索（BM25 + 向量）以及模拟订单退款确认。

核心设计原则：**模型负责理解意图与选择工具，Python 执行层负责预算强约束、状态依赖、引用核验与高风险操作门禁**。

## 效果预览

**预算约束推荐、商品对比与工具执行记录**

![预算约束推荐与商品对比](docs/preview/recommend-compare.png)

**政策引用检索与模拟退款二次确认门禁**

![政策引用与模拟退款二次确认](docs/preview/policy-refund.png)

## 核心特性

- **执行层预算强约束**：会话保存用户购机预算，推荐工具执行前由 Python 再次校验参数，防止模型突破预算上限。
- **政策混合检索与防幻觉**：结合 BM25 与向量检索（Ollama `qwen3-embedding:0.6b`，不可用时自动降级为 BM25）召回规则原文；回答附带引用依据，资料未覆盖的主题明确提示资料不足。
- **高风险操作门禁（退款二次确认）**：模型没有直接确认退款的工具，仅能创建待确认申请；最终确认需用户通过独立接口完成，并在 SQLite 单事务中锁定订单与会话，防止重复受理。
- **库存降级与可观测执行记录**：库存查询支持故障注入、300 秒缓存降级与来源标注；页面可展开每次工具调用的输入、结果与耗时。
- **零依赖离线演示模式**：内置 `GADGET_OFFLINE_DEMO=1` 离线模式，无需模型密钥即可完整体验预算校验、商品对比、政策检索与退款确认流程。

## 快速开始

### 方式一：离线演示模式（推荐，无需 API Key）

Windows 下可直接双击 `start-demo.cmd`，启动后访问 `http://127.0.0.1:8001`（详见 [本地演示说明](DEMO.md)）。

### 方式二：真实模型模式

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8001 --workers 1
```

启动后访问：
- 网页端：`http://127.0.0.1:8001`
- 接口文档：`http://127.0.0.1:8001/docs`

**环境变量配置**（请通过环境变量注入，勿提交到代码）：

| 名称 | 用途 | 默认值 |
| --- | --- | --- |
| `DEEPSEEK_API_KEY` | 对话模型密钥（真实模型模式必填） | 无 |
| `CHAT_BASE_URL` | OpenAI 兼容服务地址 | `https://api.deepseek.com` |
| `CHAT_MODEL` | 对话模型名称 | `deepseek-flash` |
| `GADGET_OFFLINE_DEMO` | 设为 `1` 启用离线演示模式 | 无 |
| `GADGET_LIVE_DEMO` | 设为 `1` 启用联网固定日期演示模式 | 无 |

## 核心接口

| 接口 | 用途 |
| --- | --- |
| `GET /api/demo-users` | 获取可选演示用户列表 |
| `POST /api/sessions` | 创建会话（`{"user_id":"U01"}`），返回 `session_token` |
| `GET /api/session` | 查询当前用户、执行记录与待确认退款 |
| `POST /api/chat` | 多轮对话（`{"message":"找1500元以内的手机"}`） |
| `POST /api/refunds/confirm` | 独立确认待处理退款申请 |
| `POST /api/refunds/cancel` | 取消指定待确认退款申请 |
| `POST /api/session/reset` | 重置对话与任务状态，清除会话临时预算，恢复用户初始默认偏好 |

除 `/api/demo-users`、`/api/sessions` 和 `/health` 外，其余接口均需携带 `Authorization: Bearer <session_token>`。会话令牌与用户身份强绑定，模型或对话内容不可越权切换用户。

## 测试与验收

```powershell
# 单元测试（覆盖预算约束、政策问答、退款门禁、持久化回滚与离线演示）
.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider

# 真实模型业务场景评测（需配置模型密钥与本机 Ollama 嵌入服务）
.\.venv\Scripts\python.exe -B -X utf8 -m eval.run

# 浏览器端到端验收（需安装 playwright 与 Chrome）
.\.venv\Scripts\python.exe -B -X utf8 scripts/check_web.py
```

独立业务场景真实模型评测通过率为 12/12（共 18 次工具调用、27 次模型调用，7 次推荐预算核验无违规），详见 [评测说明](eval/README.md)。

## 数据边界说明

- 商品、用户、订单和政策均为 `data/` 下的模拟数据，模拟退款状态更新为 `refund_requested`，不涉及真实资金流转。
- 真实模型模式默认使用 SQLite 保存会话与订单状态，离线演示模式使用独立内存数据库，两种模式均按单 worker 运行。
