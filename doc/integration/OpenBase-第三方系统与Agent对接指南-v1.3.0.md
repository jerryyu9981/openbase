# OpenBase 第三方系统与 Agent 对接指南 - v1.3.0

| 项目 | 内容 |
|------|------|
| 项目名称 | OpenBase（开放底座） |
| 适用版本 | OpenBase v1.x / OpenLLM / OpenRAG / OpenMemory / DPS |
| 文档版本 | v1.3.0 |
| 状态 | [Draft] |
| 作者 | AD-OpenBase-Dev |
| 日期 | 2026-11-26 |
| 存放 | doc/integration/ |
| 适用对象 | 第三方业务系统、外部 Agent、集成开发者 |

> 本文档描述**外部系统/Agent 通过 HTTP API 对接** OpenBase 全栈（OpenLLM / OpenRAG / OpenMemory / DPS）的完整方法。
> 若需了解四系统**内部灰度迁移到 openbase 底座**的代码级兼容方案，请见 `doc/guides/OpenBase-四系统接入指南-v1.1.0.md`。

---

## 1. 架构与两种对接方式

OpenBase 全栈由四类能力服务 + 一个统一底座组成：

| 服务 | 默认端口 | 职责 | 对外前缀（经 OpenBase 网关） | 对外前缀（直连服务） |
|------|---------|------|------------------------------|----------------------|
| OpenBase 网关/底座 | 8000 | 认证、租户、权限、审计、统一代理 | `/api/v1/...` | — |
| OpenLLM | 8001 | 大模型对话、流式、Embedding | `/api/v1/llm-proxy` | `/v1` |
| OpenRAG | 8010 | 知识库、文档、检索、RAG 问答 | `/api/v1/rag-proxy` | `/collections` 等 |
| OpenMemory | 8020 | 记忆写入/召回、会话、图谱 | `/api/v1/memory-proxy` | `/remember` 等 |
| DPS | 8030 | 用户画像、标签、报表、数据管道 | `/api/v1/dps-proxy` | `/api/v2`（兼容 `/api/v1`） |
| OIDC IdP（可选） | 8090 | 统一身份认证 | 经 OpenBase `/api/v1/auth/*` | — |

### 1.1 两种对接方式如何选择

| 方式 | 入口 | 优点 | 适用场景 |
|------|------|------|----------|
| **A. 经 OpenBase 统一网关（推荐）** | `http://<openbase-host>:8000/api/v1/<service>-proxy/...` | 统一认证与租户隔离、统一错误码、统一审计与限流、无需分别暴露下游端口 | 第三方业务系统、生产环境、需要权限/审计的场景 |
| **B. 直连各服务** | `http://<service-host>:<port>/...` | 延迟最低、协议最原生（OpenAI 兼容） | 内网可信调用、Agent 本地编排、快速验证 |

> **推荐**：生产对接一律走方式 A；方式 B 仅用于内网调试与对延迟极敏感的 Agent 侧直连。两种方式的请求体/响应体字段一致，网关只做鉴权、身份头注入与透传。

### 1.2 统一代理前缀（方式 A 的通用形态）

除各模块专用代理外，网关还提供通用透传前缀：

```
GET|POST|PUT|PATCH|DELETE  http://<openbase-host>:8000/api/v1/proxy/<service>/<upstream-path>
```

例如访问 OpenLLM 的监控面板：`GET /api/v1/proxy/openllm/api/v1/monitoring/dashboard`。
优先使用专用代理（语义清晰、参数校验完整），通用代理用于尚未封装的新端点。

---

## 2. 通用约定

### 2.1 基础地址

- OpenBase 网关：`http://<openbase-host>:8000`
- 所有网关业务接口以 `/api/v1` 开头
- 请求/响应均为 `application/json; charset=utf-8`（文件上传为 `multipart/form-data`，SSE 为 `text/event-stream`）

### 2.2 认证

#### 2.2.1 账号密码登录（交互式）

```http
POST /api/v1/auth/login
Content-Type: application/json

{ "username": "admin", "password": "******" }
```

响应：

```json
{
  "access_token": "eyJhbGciOi...",
  "token_type": "bearer",
  "expires_in": 3600,
  "refresh_token": "eyJhbGciOi...",
  "refresh_expires_in": 604800
}
```

后续所有请求携带：

```http
Authorization: Bearer <access_token>
```

刷新：`POST /api/v1/auth/refresh`，body `{ "refresh_token": "..." }`。
当前用户：`GET /api/v1/auth/me`（返回 `id`/`username`/`tenant_id`/`permissions` 等，可用于连通性与权限自检）。

> Agent 主体**不能**使用交互式登录（服务端返回 `AUTH_403` / "agent subjects cannot use interactive login"）。Agent 请使用 API Key 或 OIDC 客户端凭据。

#### 2.2.2 OIDC 授权码流（浏览器/前端）

| 步骤 | 端点 |
|------|------|
| 发起授权 | `GET /api/v1/auth/authorize` |
| 回调换取 Token | `GET /api/v1/auth/callback` |
| 登出 | `POST /api/v1/auth/logout` |
| 令牌自省 | `POST /api/v1/auth/introspect` |
| 公钥 | `GET /api/v1/auth/.well-known/jwks.json` |

#### 2.2.3 服务 API Key（推荐用于第三方系统/Agent）

```http
X-API-Key: ob_k_<your-key>
```

- Key 无效 → `401 AUTH_API_KEY_INVALID`
- Key 越权（scope 不匹配）→ `403 PERM_API_KEY_SCOPE`

#### 2.2.4 身份/租户头（网关向下游注入）

经网关调用时，网关会基于 Token 解析并向上下游注入身份与租户信息（下游据此做多租户隔离）。第三方**不必**手工构造，但需知晓：

| Header | 含义 |
|--------|------|
| `X-Tenant-ID` | 租户标识 |
| `X-Org-ID` | 组织标识（与租户别名强校验，冲突 → `BIZ_ORG_ALIAS_MISMATCH`） |
| `X-User-ID` / `X-Agent-ID` | 主体标识 |

> 非受信来源伪造身份头将被拒绝：`403 PERM_UNTRUSTED_IDENTITY_HEADER`。

### 2.3 统一错误响应

**OpenBase 自身产生**的错误统一结构（AGENTS.md 约定）：

```json
{
  "code": "PARAM_400",
  "message": "参数校验失败",
  "detail": { "field": "query" },
  "request_id": "01HX..."
}
```

**网关透传上游**时保留上游语义（如 OpenLLM 的 `{code: 2001, message, data, timestamp}`），此时以对应服务章节说明为准。**DPS** 使用 `{code, message, data, request_id}`。

#### 2.3.1 错误码表（OpenBase）

| 分类 | 错误码 | HTTP | 含义 |
|------|--------|------|------|
| 成功 | `0` | 200 | OK |
| 鉴权 | `AUTH_401` | 401 | 未认证/缺少 Bearer |
| 鉴权 | `AUTH_401_EXPIRED` | 401 | Token 过期 |
| 鉴权 | `AUTH_401_INVALID` | 401 | Token 非法 |
| 鉴权 | `AUTH_401_DISABLED` | 401 | 主体被禁用 |
| 鉴权 | `AUTH_403` | 403 | 禁止访问 |
| 鉴权 | `AUTH_429` | 429 | 限流 |
| 鉴权 | `AUTH_API_KEY_INVALID` | 401 | API Key 无效 |
| 权限 | `PERM_403` / `PERM_FORBIDDEN` | 403 | 权限不足 |
| 权限 | `PERM_API_KEY_SCOPE` | 403 | API Key 越 scope |
| 权限 | `PERM_DUTY_CONFLICT` | 409 | 职责互斥 |
| 权限 | `PERM_UNTRUSTED_IDENTITY_HEADER` | 403 | 非受信身份头 |
| 权限 | `PERM_GATEWAY_*` | 403 | 网关注册/聚合/查看权限 |
| 参数 | `PARAM_400` | 400 | 参数校验失败/越界/导出超限 |
| 参数 | `PARAM_404` | 404 | 资源不存在 |
| 参数 | `PARAM_INVALID` | 400 | 参数非法 |
| 参数 | `PARAM_HEADER_FORMAT_INVALID` | 400 | 头格式非法 |
| 业务 | `BIZ_404` | 404 | 业务对象不存在 |
| 业务 | `BIZ_CONFLICT` | 409 | 业务冲突 |
| 业务 | `BIZ_MODEL_QUOTA` | 402 | 模型配额不足 |
| 业务 | `BIZ_AGGREGATE_PARTIAL_FAILURE` | 200 | 聚合部分失败（HTTP 200，body 标记） |
| 业务 | `BIZ_STATE_TRANSITION_INVALID` | 400 | 状态流转非法 |
| 存储 | `STORAGE_404` | 404 | 文件不存在 |
| 系统 | `SYS_500` | 500 | 内部错误 |
| 系统 | `SYS_502` | 502 | 上游不可达（如 openllm unreachable） |
| 系统 | `SYS_503` | 503 | 数据源不可用（不静默降级） |
| 系统 | `SYS_TIMEOUT` | 503 | 超时 |

### 2.4 幂等、重试与限流

| 项 | 建议 |
|----|------|
| 幂等 | 写操作（记忆写入、画像计算）支持幂等键，重复提交不应产生重复数据；对 `409 BIZ_CONFLICT` 做幂等处理 |
| 重试 | 仅对 `429`、`502`、`503`、`SYS_TIMEOUT` 做指数退避重试；`4xx` 参数/权限错误不重试 |
| 限流 | 命中 `429 AUTH_429` 时按 `Retry-After` 退避 |
| 超时 | 普通接口 20s 预算；**流式接口不设短超时**，按 SSE 空闲心跳判定 |
| 追踪 | 响应含 `request_id`，排障时提供该值 |

### 2.5 SSE 流式通用规则

- 请求头 `Accept: text/event-stream`
- 响应头应包含 `Content-Type: text/event-stream`、`Cache-Control: no-cache`、`X-Accel-Buffering: no`
- 每条消息形如：

```
event: <事件类型>
data: {"...":"..."}

```

- 客户端须**按 `event` 类型分派**，遇到 `done` 终止读取，遇到 `error` 抛错。
- 不要对 SSE 使用会缓冲整包的中转（网关已设 `X-Accel-Buffering: no`）。

---

## 3. OpenLLM 对接（大模型）

### 3.1 能力概览

- 模型清单与详情
- 非流式对话（OpenAI 兼容聚合）
- 流式对话（SSE）
- Embedding 向量
- 会话历史管理（经网关）
- Prompt 组装预览/对比（经网关）

### 3.2 经网关（推荐）

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/api/v1/llm-proxy/models` | 模型列表 |
| GET | `/api/v1/llm-proxy/models/{model_id}` | 模型详情 |
| POST | `/api/v1/llm-proxy/chat` | 非流式对话 |
| POST | `/api/v1/llm-proxy/chat/stream` | 流式对话（SSE） |
| GET | `/api/v1/llm-proxy/health` | 健康检查 |
| GET | `/api/v1/llm-proxy/conversations` | 会话列表 |
| POST | `/api/v1/llm-proxy/conversations` | 创建会话 |
| GET | `/api/v1/llm-proxy/conversations/{conversation_id}` | 会话详情 |
| DELETE | `/api/v1/llm-proxy/conversations/{conversation_id}` | 删除会话 |
| POST | `/api/v1/llm-proxy/conversations/{conversation_id}/archive` | 归档会话 |
| GET | `/api/v1/llm-proxy/prompt-assembly/template` | 获取 Prompt 组装模板 |
| POST | `/api/v1/llm-proxy/prompt-assembly/preview` | 预览组装结果 |
| GET | `/api/v1/llm-proxy/prompt-assembly/compare` | 组装对比 |

#### 3.2.1 非流式对话示例

```bash
curl -X POST http://<openbase-host>:8000/api/v1/llm-proxy/chat \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "qwen2.5:0.5b",
    "messages": [
      {"role": "system", "content": "你是一个严谨的助手"},
      {"role": "user", "content": "用一句话解释向量数据库"}
    ],
    "temperature": 0.7,
    "max_tokens": 512
  }'
```

响应（上游 OpenLLM 语义透传）：

```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "id": "chatcmpl-...",
    "model": "qwen2.5:0.5b",
    "choices": [
      { "index": 0, "message": { "role": "assistant", "content": "..." }, "finish_reason": "stop" }
    ],
    "usage": { "prompt_tokens": 20, "completion_tokens": 30, "total_tokens": 50 }
  },
  "timestamp": "2026-11-26T10:00:00Z"
}
```

#### 3.2.2 流式对话（SSE）示例

```bash
curl -N -X POST http://<openbase-host>:8000/api/v1/llm-proxy/chat/stream \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -H "Accept: text/event-stream" \
  -d '{"model":"qwen2.5:0.5b","messages":[{"role":"user","content":"你好"}],"stream":true}'
```

事件序列（网关完整透传 OpenLLM 的 SSE，不包装、不改写）：

```
event: routing
data: {"context_meta":{...}}

event: chunk
data: {"delta":{"content":"你"}}

event: chunk
data: {"delta":{"content":"好！"}}

event: done
data: {"usage":{"prompt_tokens":8,"completion_tokens":5,"total_tokens":13}}
```

前端消费（原生 fetch，避免使用会缓冲整包的库）：

```ts
const resp = await fetch('/api/v1/llm-proxy/chat/stream', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream',
             Authorization: `Bearer ${token}` },
  body: JSON.stringify({ model, messages, stream: true }),
})
const reader = resp.body!.getReader()
const decoder = new TextDecoder()
let buffer = ''
while (true) {
  const { value, done } = await reader.read()
  if (done) break
  buffer += decoder.decode(value, { stream: true })
  // 按 \n\n 切分事件，解析 event:/data: 行
}
```

> 注：SSE 必须用原生 `fetch` + `ReadableStream` 消费；不要经 axios 的 `responseType:'stream'` 适配层（其内部 signal/timeout 会绑定 body，导致浏览器侧 `BodyStreamBuffer was aborted`）。

### 3.3 直连 OpenLLM（OpenAI 兼容）

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/v1/models` | OpenAI 兼容模型列表 |
| POST | `/v1/chat/completions` | OpenAI 兼容对话（`stream:true` 时为 SSE） |
| POST | `/v1/embeddings` | 文本向量 |
| GET | `/chat-stream/stream` | OpenLLM 原生统一 SSE（GET + query 参数，事件更丰富） |

鉴权：`Authorization: Bearer <key>`（OpenLLM 侧 API Key）。

`/v1/chat/completions`（OpenAI 兼容）：

```bash
curl -X POST http://<openllm-host>:8001/v1/chat/completions \
  -H "Authorization: Bearer $OPENLLM_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"qwen2.5:0.5b","messages":[{"role":"user","content":"hi"}],"stream":false}'
```

OpenLLM 原生 SSE 事件类型（`/chat-stream/stream`）：`token`、`done`、`error`、`function_call`、`usage`、`metadata`。

### 3.4 关键请求字段

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `model` | string | 是 | 模型标识，需在可用模型白名单内 |
| `messages` | array | 是 | `[{role, content}]`，role ∈ system/user/assistant/tool |
| `temperature` | number | 否 | 采样温度 |
| `max_tokens` | int | 否 | 最大生成 token |
| `stream` | bool | 否 | 是否流式，默认 false |
| `tools` | array | 否 | 工具调用定义（支持 function call） |

### 3.5 OpenLLM 完整报文样例

以下样例均为**直连 OpenLLM**（`/v1/*` 为 OpenAI 兼容层）；经网关调用时把路径前缀换成 `/api/v1/llm-proxy`（`/chat`、`/chat/stream`）即可，字段一致。

#### 3.5.1 模型列表

请求：
```http
GET /v1/models HTTP/1.1
Authorization: Bearer <OPENLLM_KEY>
```

响应 `200`：
```json
{
  "object": "list",
  "data": [
    { "id": "qwen2.5:0.5b", "object": "model", "created": 1700000000, "owned_by": "openllm" },
    { "id": "qwen2.5:7b",   "object": "model", "created": 1700000000, "owned_by": "openllm" }
  ]
}
```

#### 3.5.2 非流式对话

请求：
```http
POST /v1/chat/completions HTTP/1.1
Authorization: Bearer <OPENLLM_KEY>
Content-Type: application/json

{
  "model": "qwen2.5:0.5b",
  "messages": [
    { "role": "system", "content": "你是一个严谨的助手" },
    { "role": "user", "content": "用一句话解释向量数据库" }
  ],
  "temperature": 0.7,
  "max_tokens": 512,
  "top_p": 1.0,
  "n": 1,
  "stream": false,
  "stop": null,
  "presence_penalty": 0,
  "frequency_penalty": 0,
  "user": "u-1001"
}
```

响应 `200`（`ChatCompletionResponse`）：
```json
{
  "id": "chatcmpl-8f2c1d0e9a",
  "object": "chat.completion",
  "created": 1700000123,
  "model": "qwen2.5:0.5b",
  "choices": [
    {
      "index": 0,
      "message": { "role": "assistant", "content": "向量数据库是一种把文本等数据编码为向量并支持相似度检索的数据库。", "name": null, "tool_calls": null, "tool_call_id": null },
      "finish_reason": "stop",
      "logprobs": null
    }
  ],
  "usage": { "prompt_tokens": 26, "completion_tokens": 30, "total_tokens": 56 },
  "system_fingerprint": null,
  "openllm_meta": { "provider": "ollama", "latency_ms": 850 }
}
```

#### 3.5.3 流式对话（OpenAI 兼容 SSE）

请求：与 3.5.2 相同，仅把 `"stream"` 置为 `true`。

响应头：
```http
HTTP/1.1 200 OK
Content-Type: text/event-stream
Cache-Control: no-cache
X-Accel-Buffering: no
Connection: keep-alive
```

响应事件流（`ChatCompletionStreamResponse`，以 `data: [DONE]` 结束）：
```text
data: {"id":"chatcmpl-8f2c","object":"chat.completion.chunk","created":1700000123,"model":"qwen2.5:0.5b","choices":[{"index":0,"delta":{"role":"assistant"},"finish_reason":null}]}

data: {"id":"chatcmpl-8f2c","object":"chat.completion.chunk","created":1700000123,"model":"qwen2.5:0.5b","choices":[{"index":0,"delta":{"content":"向量"},"finish_reason":null}]}

data: {"id":"chatcmpl-8f2c","object":"chat.completion.chunk","created":1700000123,"model":"qwen2.5:0.5b","choices":[{"index":0,"delta":{"content":"数据库"},"finish_reason":null}]}

data: {"id":"chatcmpl-8f2c","object":"chat.completion.chunk","created":1700000123,"model":"qwen2.5:0.5b","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}

data: [DONE]
```

#### 3.5.4 Embedding

请求：
```http
POST /v1/embeddings HTTP/1.1
Authorization: Bearer <OPENLLM_KEY>
Content-Type: application/json

{ "input": ["退款政策", "退货流程"], "model": "bge-m3", "encoding_format": "float" }
```

响应 `200`（`EmbeddingResponse`）：
```json
{
  "object": "list",
  "data": [
    { "object": "embedding", "index": 0, "embedding": [0.0123, -0.0456, 0.0789] },
    { "object": "embedding", "index": 1, "embedding": [0.0234, -0.0567, 0.0891] }
  ],
  "model": "bge-m3",
  "usage": { "prompt_tokens": 8, "completion_tokens": 0, "total_tokens": 8 }
}
```

#### 3.5.5 原生统一 SSE（GET /chat-stream/stream）

> 该接口为 **GET + query 参数**（`messages` 为 JSON 字符串），采用 OpenLLM 统一事件格式（`SSEEvent`：`event_type`/`data`/`trace_id`/`timestamp`）。

请求：
```http
GET /chat-stream/stream?model=qwen2.5:0.5b&messages=%5B%7B%22role%22%3A%22user%22%2C%22content%22%3A%22%E4%BD%A0%E5%A5%BD%22%7D%5D&temperature=0.7 HTTP/1.1
Authorization: Bearer <OPENLLM_KEY>
```

（`messages` 解码后为 `[{"role":"user","content":"你好"}]`）

响应事件流（事件类型：`token` / `usage` / `function_call` / `metadata` / `done` / `error`）：
```text
event: token
data: {"event_type":"token","data":{"content":"你"},"trace_id":"5f0c...","timestamp":1700000123.45}

event: token
data: {"event_type":"token","data":{"content":"好！"},"trace_id":"5f0c...","timestamp":1700000123.52}

event: usage
data: {"event_type":"usage","data":{"prompt_tokens":8,"completion_tokens":5,"total_tokens":13},"trace_id":"5f0c...","timestamp":1700000123.60}

event: done
data: {"event_type":"done","data":{"finish_reason":"stop"},"trace_id":"5f0c...","timestamp":1700000123.61}
```

#### 3.5.6 错误响应（OpenAI 风格）

```json
{
  "error": {
    "message": "模型 'gpt-4' 未授权访问",
    "type": "permission_error",
    "param": null,
    "code": null
  }
}
```

| HTTP | 场景 |
|------|------|
| 401 | 缺失/无效 API Key |
| 403 | 模型不在白名单（`模型 'x' 未授权访问`） |
| 422 | 请求体校验失败 |
| 500 | 上游 Provider 异常 |

### 3.6 OpenLLM 其余端点报文（模型详情/会话/提示词组装）

> 会话与提示词组装为 OpenLLM 原生接口（直连 `http://<openllm-host>:8001`）；经网关时前缀为 `/api/v1/llm-proxy`。

#### 3.6.1 模型详情

```http
GET /v1/models/qwen2.5:0.5b HTTP/1.1
Authorization: Bearer <OPENLLM_KEY>
```

响应 `200`（经网关时同样包装）：

```json
{
  "code": 0,
  "message": "success",
  "data": { "id": "qwen2.5:0.5b", "object": "model", "created": 1700000000, "owned_by": "openllm" },
  "timestamp": "2026-11-26T10:00:00Z"
}
```

未找到（网关）：`404`
```json
{ "code": 2001, "message": "model not found", "data": null, "timestamp": "2026-11-26T10:00:00Z" }
```

#### 3.6.2 创建会话

```http
POST /conversations HTTP/1.1
Content-Type: application/json

{ "title": "退款咨询", "model_name": "qwen2.5:0.5b", "template_id": null, "metadata": { "source": "web" } }
```

响应 `200`（`ConversationResponse`）：
```json
{
  "id": "3f2a1b4c-0000-4000-8000-000000000001",
  "tenant_id": "00000000-0000-4000-8000-000000000010",
  "user_id": "00000000-0000-4000-8000-000000000020",
  "title": "退款咨询",
  "model_name": "qwen2.5:0.5b",
  "status": "active",
  "template_id": null,
  "metadata": { "source": "web" },
  "created_at": "2026-11-26T10:00:00",
  "updated_at": "2026-11-26T10:00:00"
}
```

`ConversationCreate` 字段：`title`（默认"新对话"，≤256）、`model_name`（默认"default"）、`template_id`（UUID，可选）、`metadata`（可选）。

#### 3.6.3 会话列表

```http
GET /conversations?status=active&skip=0&limit=20 HTTP/1.1
```

响应（`ConversationListResponse[]`）：
```json
[
  {
    "id": "3f2a1b4c-0000-4000-8000-000000000001",
    "title": "退款咨询",
    "model_name": "qwen2.5:0.5b",
    "status": "active",
    "created_at": "2026-11-26T10:00:00",
    "updated_at": "2026-11-26T10:05:00"
  }
]
```

统计（`ConversationStats`）：
```json
{
  "total_conversations": 12,
  "active_conversations": 8,
  "archived_conversations": 4,
  "total_messages": 240,
  "total_tokens": 52000
}
```

#### 3.6.4 会话详情 / 归档 / 删除

| 方法 | 路径 | 响应 |
|------|------|------|
| GET | `/conversations/{conversation_id}` | `ConversationResponse`（同 3.6.2） |
| POST | `/conversations/{conversation_id}/archive` | 归档后的 `ConversationResponse`（`status: "archived"`） |
| DELETE | `/conversations/{conversation_id}` | 删除成功（`204` 或 `{"message":"deleted"}`） |

#### 3.6.5 会话消息（可选）

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/conversations/{conversation_id}/messages` | 追加消息，body `{role, content, model_name, metadata, session_id}` |
| GET | `/conversations/{conversation_id}/messages` | 获取历史 |

`MessageResponse`：
```json
{
  "id": "msg-0000-4000-8000-000000000001",
  "conversation_id": "3f2a1b4c-0000-4000-8000-000000000001",
  "role": "assistant",
  "content": "订单签收后 7 天内可无理由退货。",
  "model_name": "qwen2.5:0.5b",
  "token_count": 24,
  "metadata": {},
  "created_at": "2026-11-26T10:01:00"
}
```

#### 3.6.6 提示词组装

> **路径差异**：直连 OpenLLM 为 `/prompt/assembly/...`（斜杠）；经 OpenBase 网关为 `/api/v1/llm-proxy/prompt-assembly/...`（连字符）。

**读取模板现状**：
```http
GET /prompt/assembly/template HTTP/1.1
```
响应 data：模板状态快照（`template`、段标记、开关、system 段）+ `remote_edit_enabled`（是否允许远程编辑，默认 `false`）。

**试装配预览（不调 LLM）**：
```http
POST /prompt/assembly/preview HTTP/1.1
Content-Type: application/json

{
  "query": "退款政策是什么？",
  "system_prompt": "你是严谨的客服助手",
  "profile_ctx": { "tags": ["VIP"] },
  "memory_ctx": { "preferences": ["中文回复"] },
  "rag_ctx": { "chunks": ["订单签收后 7 天内可无理由退货……"] },
  "history_ctx": [ { "role": "user", "content": "你好" } ],
  "model": "qwen2.5:0.5b"
}
```

响应 data：
```json
{
  "prompt": "<system>你是严谨的客服助手</system>\n<profile>...</profile>\n<rag>...</rag>\n<query>退款政策是什么？</query>",
  "segment_chars": { "system": 12, "profile": 20, "memory": 18, "rag": 500, "history": 12, "query": 9 },
  "segment_tokens": { "system": 8, "profile": 14, "memory": 12, "rag": 340, "history": 9, "query": 7 },
  "prompt_total_tokens": 390,
  "budget": 8192,
  "truncated": false,
  "refine": {}
}
```

**装配对比**：`GET /prompt/assembly/compare`（当前对比）、`GET /prompt/assembly/compare/records`（历史记录）——用于提示词调优与回溯，返回对比结果列表，具体字段以源码 `openllm_gateway.py` 与 `/docs` 为准。

---

## 4. OpenRAG 对接（知识库/RAG）

### 4.1 经网关（推荐）

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/api/v1/rag-proxy/collections` | 知识库列表 |
| POST | `/api/v1/rag-proxy/collections` | 创建知识库 |
| GET | `/api/v1/rag-proxy/collections/{collection_id}` | 知识库详情 |
| PUT | `/api/v1/rag-proxy/collections/{collection_id}` | 更新知识库 |
| DELETE | `/api/v1/rag-proxy/collections/{collection_id}` | 删除知识库 |
| POST | `/api/v1/rag-proxy/collections/{collection_id}/documents` | 上传文档（multipart） |
| GET | `/api/v1/rag-proxy/collections/{collection_id}/documents` | 文档列表 |
| GET | `/api/v1/rag-proxy/collections/{collection_id}/documents/{document_id}` | 文档详情 |
| POST | `/api/v1/rag-proxy/collections/{collection_id}/documents/{document_id}/reindex` | 重新索引 |
| DELETE | `/api/v1/rag-proxy/collections/{collection_id}/documents/{document_id}` | 删除文档 |
| POST | `/api/v1/rag-proxy/collections/{collection_id}/query` | RAG 问答（非流式） |
| POST | `/api/v1/rag-proxy/collections/{collection_id}/query/stream` | RAG 问答（SSE） |
| POST | `/api/v1/rag-proxy/collections/{collection_id}/query/retrieve` | 纯检索（不生成） |
| GET | `/api/v1/rag-proxy/health` | 健康检查 |

### 4.2 请求/响应字段

查询请求（`QueryRequest`）：

| 字段 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| `query` | string | 是 | — | 查询问题 |
| `top_k` | int | 否 | 服务默认 | 召回条数 |
| `filters` | object | 否 | null | 元数据过滤条件 |
| `collection_ids` | array | 否 | null | 多知识库联合检索 |
| `stream` | bool | 否 | false | 是否流式 |

RAG 问答示例：

```bash
curl -X POST http://<openbase-host>:8000/api/v1/rag-proxy/collections/$CID/query \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"query":"产品的退款政策是什么？","top_k":5}'
```

响应（`RAGResult` 语义）：包含 `answer`（生成答案）与 `sources`/`chunks`（引用片段、`score`、`metadata`）。

纯检索（`/query/retrieve`）只返回 `RetrievalResult`（`chunks` + `score` + `source`），不调用大模型，适合 Agent 自行组装上下文。

流式（`/query/stream`）返回 SSE，事件包含检索阶段与逐 token 生成；以 `done` 结束。具体事件名以 OpenRAG `api/routes/query.py` 与 `/docs` 为准。

### 4.3 文档上传

```bash
curl -X POST http://<openbase-host>:8000/api/v1/rag-proxy/collections/$CID/documents \
  -H "Authorization: Bearer $TOKEN" \
  -F "file=@./manual.pdf"
```

上传后为**后台解析索引**，通过文档详情查询索引状态；`/reindex` 可重建。

### 4.4 直连 OpenRAG

直连时路径去掉 `/api/v1/rag-proxy` 前缀，直接以 `/collections/...` 访问 `http://<openrag-host>:8010`；系统级只读接口 `GET /system/health`、`GET /system/stats`、`GET /system/config`。

### 4.5 OpenRAG 完整报文样例

> **统一响应包装**：OpenRAG 所有 JSON 接口返回
> `{ "code": 0, "message": "success", "data": <业务对象>, "timestamp": "2026-11-26T10:00:00" }`；
> 用 `code == 0` 判成功，`code != 0` 判失败。以下为**直连** `/collections/...` 的报文；经网关时前缀换成 `/api/v1/rag-proxy`，data 结构不变。

#### 4.5.1 创建知识库

请求：
```http
POST /collections HTTP/1.1
Content-Type: application/json

{ "name": "客服知识库", "description": "售后与退款政策文档" }
```

响应 `200`：
```json
{
  "code": 0,
  "message": "success",
  "data": {
    "id": "col-7f3a1b2c",
    "name": "客服知识库",
    "description": "售后与退款政策文档",
    "created_at": "2026-11-26T10:00:00"
  },
  "timestamp": "2026-11-26T10:00:00"
}
```

> `data` 的具体字段以 OpenRAG `/docs` 的 collection schema 为准；`id` 为后续所有文档/查询接口所需的 `collection_id`。

#### 4.5.2 文档上传

请求（multipart）：
```http
POST /collections/col-7f3a1b2c/documents HTTP/1.1
Content-Type: multipart/form-data; boundary=----b

------b
Content-Disposition: form-data; name="file"; filename="refund.pdf"
Content-Type: application/pdf

<二进制内容>
------b--
```

响应 `200`（`data` 为 `IndexResult`）：
```json
{
  "code": 0,
  "message": "success",
  "data": {
    "document_id": "doc-9a8b7c6d",
    "collection_id": "col-7f3a1b2c",
    "chunk_count": 42,
    "status": "completed",
    "latency_ms": 1830.5,
    "error_message": null,
    "created_at": "2026-11-26T10:01:12"
  },
  "timestamp": "2026-11-26T10:01:12"
}
```

> 解析索引可为后台异步：若 `status` 非 `completed`，用 `GET /collections/{cid}/documents/{doc_id}` 轮询状态；失败可用 `POST .../reindex` 重建。

#### 4.5.3 RAG 查询（非流式）

请求（`QueryRequest`）：
```http
POST /collections/col-7f3a1b2c/query HTTP/1.1
Content-Type: application/json

{
  "query": "退款政策是什么？",
  "collection_ids": ["col-7f3a1b2c"],
  "top_k": 5,
  "retrieval_strategy": "auto",
  "rerank": true,
  "agent_mode": "standard",
  "with_sources": true,
  "stream": false,
  "memory_context": { "user_id": "u-1001", "session_id": "s-01", "max_memory_tokens": 500 },
  "options": {}
}
```

> 注意：路径已指定 `collection_id`，服务端以路径为准（`collection_ids = [collection_id]`）；但原生 `QueryRequest` 的 `collection_ids` 为**必填**（`min_length=1`），缺失将返回 `422`，请至少传一个（通常与路径一致）。经 OpenBase 网关时由 `rag-proxy` 代为填充，可不传。

`QueryRequest` 字段：

| 字段 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| `query` | string | 是 | — | 1–4096 字符 |
| `collection_ids` | string[] | 是 | — | 目标知识库，至少 1 个 |
| `top_k` | int | 否 | 10 | 1–100 |
| `retrieval_strategy` | enum | 否 | `auto` | 检索策略 |
| `rerank` | bool | 否 | `true` | 是否重排序 |
| `agent_mode` | enum | 否 | `standard` | Agent 模式 |
| `with_sources` | bool | 否 | `true` | 是否返回来源 |
| `stream` | bool | 否 | `false` | 是否流式 |
| `memory_context` | object | 否 | null | `{user_id,session_id,max_memory_tokens}` |
| `options` | object | 否 | `{}` | 扩展选项 |

响应 `200`（`data` 为 `RAGResult`）：
```json
{
  "code": 0,
  "message": "success",
  "data": {
    "query": "退款政策是什么？",
    "answer": "根据知识库，订单签收后 7 天内可无理由退货，退款在审核通过后 3 个工作日内原路退回。",
    "sources": [
      {
        "chunk_id": "ch-001",
        "document_id": "doc-9a8b7c6d",
        "collection_id": "col-7f3a1b2c",
        "content": "订单签收后 7 天内可无理由退货……",
        "score": 0.92,
        "retrieval_channel": "dense",
        "filename": "refund.pdf",
        "heading_path": ["售后政策", "退货"],
        "highlights": ["7 天内可无理由退货"]
      }
    ],
    "confidence": 0.88,
    "retrieval_metrics": {
      "total_retrieved": 5,
      "retrieval_channels_used": ["dense", "keyword"],
      "retrieval_latency_ms": 42.3,
      "rerank_latency_ms": 18.1,
      "cache_hit": false,
      "dense_results": 4,
      "keyword_results": 1,
      "sparse_results": 0
    },
    "generation_metrics": {
      "total_tokens": 120,
      "prompt_tokens": 80,
      "completion_tokens": 40,
      "generation_latency_ms": 900.2,
      "llm_model": "qwen2.5:0.5b"
    },
    "agent_trace": {
      "mode": "standard",
      "steps": [
        { "step_type": "retrieve", "description": "混合检索", "latency_ms": 60.4, "result": null },
        { "step_type": "generate", "description": "基于上下文生成", "latency_ms": 900.2, "result": null }
      ],
      "total_steps": 2,
      "total_latency_ms": 960.6
    },
    "metadata": {}
  },
  "timestamp": "2026-11-26T10:02:00"
}
```

#### 4.5.4 纯检索（不生成）

请求（`RetrieveRequest`）：
```http
POST /collections/col-7f3a1b2c/query/retrieve HTTP/1.1
Content-Type: application/json

{ "query": "退款政策", "top_k": 5, "retrieval_strategy": "auto", "rerank": true, "filters": null }
```

响应 `200`（`data` 为 `RetrievalResultResponse[]`）：
```json
{
  "code": 0,
  "message": "success",
  "data": [
    {
      "chunk_id": "ch-001",
      "document_id": "doc-9a8b7c6d",
      "collection_id": "col-7f3a1b2c",
      "content": "订单签收后 7 天内可无理由退货……",
      "score": 0.92,
      "retrieval_channel": "dense",
      "heading_path": ["售后政策", "退货"],
      "parent_content": null,
      "metadata": {}
    }
  ],
  "timestamp": "2026-11-26T10:02:30"
}
```

> Agent 场景推荐用纯检索：自行拼装上下文与提示词，避免重复生成。

#### 4.5.5 流式查询（SSE）

请求：与 4.5.3 相同路径 `/query/stream`，body 中 `"stream": true`。

响应事件流（源码 `api/routes/query.py` 定义）：
```text
event: start
data: {"query": "退款政策是什么？"}

event: token
data: {"token": "根据"}

event: token
data: {"token": "知识库，"}

event: done
data: {"query":"退款政策是什么？","answer":"根据知识库，……","sources":[...],"confidence":0.88,"retrieval_metrics":{...},"generation_metrics":{...},"agent_trace":{...},"metadata":{}}

（异常时）
event: error
data: {"error": "查询失败: ..."}
```

> `event: token` 仅在 `stream=true` 且服务端配置了可用 LLM 时逐字推送；否则事件序列为 `start → done`（`done` 直接携带完整 `RAGResult`）。客户端应以 `done` 为终止信号。

### 4.6 OpenRAG 其余端点报文（集合/文档/系统）

> 除 `/system/health` 外，以下响应均为统一包装 `{code, message, data, timestamp}`。

#### 4.6.1 知识库详情

```http
GET /collections/col-7f3a1b2c HTTP/1.1
```

响应 `200`（`data` 为 `CollectionResponse`）：
```json
{
  "code": 0,
  "message": "success",
  "data": {
    "id": "col-7f3a1b2c",
    "name": "客服知识库",
    "description": "售后与退款政策文档",
    "embedding_model": "bge-m3",
    "embedding_dimension": 1024,
    "chunk_strategy": "fixed",
    "chunk_size": 512,
    "chunk_overlap": 50,
    "reranker": "bge-reranker",
    "retrieval_strategy": "auto",
    "metadata": {},
    "document_count": 3
  },
  "timestamp": "2026-11-26T10:00:00"
}
```

#### 4.6.2 更新知识库

```http
PUT /collections/col-7f3a1b2c HTTP/1.1
Content-Type: application/json

{
  "name": "客服知识库-v2",
  "description": "新增发票政策",
  "chunk_size": 800,
  "chunk_overlap": 80,
  "reranker": "bge-reranker-v2",
  "metadata": { "owner": "cs-team" }
}
```

`CollectionUpdate` 全部字段可选：`name`、`description`、`chunk_strategy`、`chunk_size`（100–8192）、`chunk_overlap`（0–1024）、`reranker`、`retrieval_strategy`、`metadata`。响应 `data` 为更新后的 `CollectionResponse`（同 4.6.1）。

#### 4.6.3 删除知识库

```http
DELETE /collections/col-7f3a1b2c HTTP/1.1
```

响应 `200`：
```json
{ "code": 0, "message": "success", "data": { "deleted": true }, "timestamp": "2026-11-26T10:00:00" }
```

#### 4.6.4 文档列表

```http
GET /collections/col-7f3a1b2c/documents?page=1&page_size=20&status_filter=completed HTTP/1.1
```

响应 `200`（`data` 含分页）：
```json
{
  "code": 0,
  "message": "success",
  "data": {
    "items": [
      {
        "id": "doc-9a8b7c6d",
        "collection_id": "col-7f3a1b2c",
        "filename": "refund.pdf",
        "file_type": "application/pdf",
        "file_size": 102400,
        "chunk_count": 42,
        "status": "completed",
        "created_at": "2026-11-26T10:01:12"
      }
    ],
    "total": 12,
    "page": 1,
    "total_pages": 1
  },
  "timestamp": "2026-11-26T10:02:00"
}
```

#### 4.6.5 文档详情

```http
GET /collections/col-7f3a1b2c/documents/doc-9a8b7c6d HTTP/1.1
```

响应 `200`（`data` 为 `DocumentResponse`）：
```json
{
  "code": 0,
  "message": "success",
  "data": {
    "id": "doc-9a8b7c6d",
    "collection_id": "col-7f3a1b2c",
    "filename": "refund.pdf",
    "file_type": "application/pdf",
    "file_size": 102400,
    "file_hash": "sha256:6f1c...",
    "storage_path": "storage/col-7f3a1b2c/refund.pdf",
    "chunk_count": 42,
    "status": "completed",
    "error_message": null,
    "metadata": {},
    "created_at": "2026-11-26T10:01:12"
  },
  "timestamp": "2026-11-26T10:02:00"
}
```

`status` 取值（`DocumentStatus`）：`pending` / `processing` / `completed` / `failed`。

#### 4.6.6 重新索引

```http
POST /collections/col-7f3a1b2c/documents/doc-9a8b7c6d/reindex HTTP/1.1
```

响应 `200`：`data` 为重建索引结果（`chunk_count`、`status` 等，形同 `IndexResult` / `DocumentResponse`）。重索引会按当前分块策略重建该文档的向量。

#### 4.6.7 删除文档

```http
DELETE /collections/col-7f3a1b2c/documents/doc-9a8b7c6d HTTP/1.1
```

响应 `200`：
```json
{ "code": 0, "message": "success", "data": { "deleted": true }, "timestamp": "2026-11-26T10:02:00" }
```

#### 4.6.8 系统接口

`GET /system/health`（**无统一包装**，直接返回）：
```json
{
  "status": "healthy",
  "components": {
    "database": { "status": "healthy", "type": "postgresql" },
    "vector_store": { "status": "healthy", "type": "qdrant" }
  },
  "timestamp": "2026-11-26T10:00:00"
}
```

`GET /system/stats`（统一包装）：
```json
{
  "code": 0,
  "message": "success",
  "data": {
    "collections": { "total": 5 },
    "documents": { "total": 120 },
    "chunks": { "total": 8400 },
    "vector_stats": {}
  },
  "timestamp": "2026-11-26T10:00:00"
}
```

`GET /system/config`（统一包装，敏感信息已脱敏）：
```json
{
  "code": 0,
  "message": "success",
  "data": {
    "env": "dev",
    "debug": false,
    "log_level": "INFO",
    "embedding": { "model": "bge-m3", "dimension": 1024, "device": "cpu" },
    "llm": { "provider": "openai", "model": "qwen2.5:0.5b", "max_tokens": 2048 },
    "retrieval": { "top_k": 10, "strategy": "auto", "rrf_k": 60 },
    "chunk": { "strategy": "fixed", "size": 512, "overlap": 50 },
    "context": { "max_tokens": 8192 }
  },
  "timestamp": "2026-11-26T10:00:00"
}
```

---

## 5. OpenMemory 对接（记忆）

### 5.1 经网关（推荐）

| 方法 | 路径 | 用途 |
|------|------|------|
| POST | `/api/v1/memory-proxy/remember` | 写入记忆 |
| POST | `/api/v1/memory-proxy/recall` | 召回/检索记忆 |
| POST | `/api/v1/memory-proxy/forget` | 遗忘/删除记忆 |
| GET | `/api/v1/memory-proxy/memories` | 记忆列表 |
| GET | `/api/v1/memory-proxy/memories/{memory_id}` | 记忆详情 |
| PATCH | `/api/v1/memory-proxy/memories/{memory_id}` | 更新记忆 |
| GET | `/api/v1/memory-proxy/graph/overview` | 记忆图谱概览 |
| POST | `/api/v1/memory-proxy/improve` | 记忆优化 |
| GET | `/api/v1/memory-proxy/sessions` | 会话列表 |
| GET | `/api/v1/memory-proxy/sessions/{session_id}` | 会话详情 |
| POST | `/api/v1/memory-proxy/sessions/{session_id}/terminate` | 结束会话 |
| GET/PUT | `/api/v1/memory-proxy/decay/config` | 记忆衰减配置 |
| GET | `/api/v1/memory-proxy/recall/traces/{trace_id}` | 召回链路追踪 |

### 5.2 写入记忆

```bash
curl -X POST http://<openbase-host>:8000/api/v1/memory-proxy/remember \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "content": "用户偏好中文回复，关注成本优化",
    "memory_type": "preference",
    "user_id": "u-1001",
    "session_id": "s-2026-11-26",
    "agent_id": "agent-sales",
    "metadata": {"source": "crm"}
  }'
```

`RememberRequest` 字段：

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `content` | string | 是 | 记忆内容 |
| `memory_type` | string | 否 | 记忆类型（如 preference/fact/episode） |
| `user_id` | string | 是 | 用户维度 |
| `session_id` | string | 否 | 会话维度 |
| `agent_id` | string | 否 | Agent 维度 |
| `metadata` | object | 否 | 附加元数据 |

### 5.3 召回记忆

```bash
curl -X POST http://<openbase-host>:8000/api/v1/memory-proxy/recall \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"query":"用户对回复语言的偏好","user_id":"u-1001","strategy":"hybrid","top_k":5}'
```

`RecallRequest` 字段：`query`（必填）、`user_id`、`agent_id`、`strategy`（检索策略）、`top_k`。

返回记忆条目包含 `id`、`content`、`score`、`metadata` 等。底层由 Qdrant（向量）+ PostgreSQL（元数据）+ Redis（会话缓存）+ Neo4j（图谱）支撑；第三方无需感知，但需保证 `user_id`/租户一致以正确隔离。

### 5.4 直连 OpenMemory

直连 `http://<openmemory-host>:8020`，路径为 `/remember`、`/recall`、`/memories` 等（无 `/api/v1/memory-proxy` 前缀）。健康检查：`GET /health`（另有 `/health/readiness` 就绪探针、`/health/liveness` 存活探针）。

### 5.5 OpenMemory 完整报文样例

> OpenMemory 原生接口**无统一 code 包装**，成功时直接返回业务对象；失败时返回 `{ "error": "...", "message": "...", "details": {...} }`。经网关时前缀换成 `/api/v1/memory-proxy`，结构不变。

#### 5.5.1 写入记忆（POST /remember）

请求（`RememberRequest`）：
```http
POST /remember HTTP/1.1
Content-Type: application/json

{
  "content": "用户偏好中文回复，关注成本优化",
  "memory_type": "persistent",
  "user_id": "u-1001",
  "session_id": "s-2026-11-26",
  "agent_id": "agent-sales",
  "metadata": { "source": "crm" }
}
```

`memory_type` 取值：`auto`（默认）| `session` | `persistent` | `episode`。

响应 `200`（`MemoryResult`）：
```json
{
  "memory_id": "mem-3f2a1b4c",
  "status": "success",
  "message": null,
  "memory": {
    "id": "mem-3f2a1b4c",
    "content": "用户偏好中文回复，关注成本优化",
    "memory_type": "persistent",
    "user_id": "u-1001",
    "session_id": "s-2026-11-26",
    "agent_id": "agent-sales",
    "tenant_code": "t-default",
    "owner": "u-1001",
    "metadata": { "source": "crm" },
    "score": 0.0,
    "embedding": null,
    "entities": [],
    "created_at": "2026-11-26T10:00:00Z",
    "updated_at": "2026-11-26T10:00:00Z"
  },
  "created_at": "2026-11-26T10:00:00Z",
  "embedding_status": "pending"
}
```

> `embedding_status: "pending"` 表示向量异步生成（outbox 消费后转 `done`），写入接口不阻塞等待向量化。

#### 5.5.2 召回记忆（POST /recall）

请求（`RecallRequest`）：
```http
POST /recall HTTP/1.1
Content-Type: application/json

{
  "query": "用户对回复语言的偏好",
  "strategy": "hybrid",
  "user_id": "u-1001",
  "session_id": "s-2026-11-26",
  "agent_id": "agent-sales",
  "top_k": 5,
  "include_waypoints": false
}
```

`strategy` 取值：`auto`（默认）| `semantic` | `keyword` | `hybrid` | `graph` | `temporal` | `decay` | `fusion`；`top_k` 范围 1–1000（默认 10）。

响应 `200`（`RecallResponse`）：
```json
{
  "results": [
    {
      "memory_id": "mem-3f2a1b4c",
      "content": "用户偏好中文回复，关注成本优化",
      "score": 0.87,
      "memory_type": "persistent",
      "metadata": { "source": "crm" },
      "entities": [],
      "highlights": ["中文回复"],
      "source": "semantic",
      "decayed_weight": 0.95
    }
  ],
  "trace_id": "tr-9c1d2e",
  "waypoints": []
}
```

| 字段 | 说明 |
|------|------|
| `results[].score` | 相关性得分（-1.0 ~ 1.0） |
| `results[].source` | 命中通道：semantic/keyword/graph/hybrid |
| `results[].decayed_weight` | 时间衰减权重 |
| `trace_id` | 召回链路追踪 ID（可配 `/recall/traces/{trace_id}` 排查） |
| `waypoints` | 检索路径（`include_waypoints=true` 时返回） |

#### 5.5.3 遗忘（POST /forget）

`memory_id` / `query` / `session_id` **三选一且互斥**（同时传会 422）：

```json
{ "memory_id": "mem-3f2a1b4c", "mode": "soft" }
```
```json
{ "query": "成本优化", "user_id": "u-1001", "mode": "hard" }
```
```json
{ "session_id": "s-2026-11-26", "mode": "soft" }
```

`mode`：`soft`（默认，逻辑删除）| `hard`（物理删除）。响应为 `ForgetResult`（含被删除的 `memory_ids`）。

#### 5.5.4 记忆列表 / 详情

```http
GET /memories?user_id=u-1001&limit=20&offset=0 HTTP/1.1
```

响应：
```json
{
  "data": {
    "items": [
      { "memory_id": "mem-3f2a1b4c", "content": "用户偏好中文回复，关注成本优化", "tags": [] }
    ],
    "total": 1,
    "offset": 0,
    "limit": 20
  }
}
```

`GET /memories/{memory_id}` 直接返回 `Memory` 对象（字段同 5.5.1 的 `memory`）。

#### 5.5.5 错误响应

```json
{ "error": "INTERNAL_ERROR", "message": "An internal error occurred", "details": null }
```

| HTTP | `error` | 场景 |
|------|---------|------|
| 400 | `ServiceError.to_dict()` | 业务校验失败 |
| 409 | `SESSION_NAMESPACE_CONFLICT` | 会话命名空间冲突 |
| 500 | `INTERNAL_ERROR` | 内部错误 |
| 404 | `NOT_FOUND` | 记忆/会话不存在 |

---

## 6. DPS 对接（用户画像/数据平台）

### 6.1 经网关（推荐，前缀 `/api/v1/dps-proxy`）

| 分组 | 方法 | 路径 | 用途 |
|------|------|------|------|
| 画像 | GET | `/portraits` | 画像列表 |
| 画像 | GET | `/portraits/export` | 导出画像 |
| 画像 | GET | `/portraits/by-external/{external_id}` | 按外部 ID 查画像 |
| 画像 | GET | `/portraits/{person_id}` | 画像详情 |
| 画像 | POST | `/portraits/calculate` | 触发画像计算（同步/异步） |
| 画像 | GET | `/portraits/tasks` | 计算任务列表 |
| 画像 | GET | `/portraits/tasks/{task_id}` | 任务状态 |
| 画像 | POST | `/portraits/tasks/{task_id}/retry` | 重试任务 |
| 画像 | PUT/PATCH/DELETE | `/portraits/{person_id}` | 更新/补丁/删除 |
| 画像 | GET | `/portraits/{person_id}/anomaly-alerts` | 异常告警 |
| 画像 | GET | `/portraits/{person_id}/dimension-details` | 维度明细 |
| 标签 | GET | `/tags` | 标签检索 |
| 标签 | GET/POST | `/tags/categories` | 标签分类 |
| 标签 | PUT/DELETE | `/tags/categories/{category_id}` | 分类维护 |
| 报表 | GET | `/reports/overview` | 总览报表 |
| 批量 | GET | `/batch/tasks/{task_id}` | 批量任务状态 |
| 审计 | GET | `/audit/logs`、`/audit` | 审计日志/时间线 |
| 标注 | GET/POST | `/annotation-candidates`、`/annotations/export` | 标注候选与导出 |
| 治理 | GET | `/governance/scoring-consistency`、`/governance/orphan-annotation-templates` | 治理检查 |
| 组织 | GET | `/orgs`、`/orgs/tree`、`/orgs/{code}/members` | 组织架构 |
| 数据 | POST | `/ingest/preview` | 数据接入预览 |
| 运维 | GET | `/health`、`/metrics`、`/rate-limits/status`、`/error-codes`、`/api-registry` | 健康/指标/限流/错误码/接口注册 |

### 6.2 画像计算

```bash
# 经 OpenBase 网关（复数 portraits）
curl -X POST http://<openbase-host>:8000/api/v1/dps-proxy/portraits/calculate \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"person_id":"p-1001","template_code":"default"}'

# 直连 DPS（单数 portrait，异步用 query 参数 ?async=true）
curl -X POST "http://<dps-host>:8030/api/v2/portrait/calculate?async=true" \
  -H "Content-Type: application/json" \
  -d '{"person_id":"p-1001","template_code":"default"}'
```

- `person_id` 必填；`template_code` 可选（缺省走默认模板六维全量计算）。
- 同步：直接返回 `data` 为画像结果（`PortraitResult`）。
- 异步：`?async=true` 返回 `{code:202, data:{task_id, status:"pending"}}`，用 `/portraits/tasks/{task_id}`（网关）或 `/portrait/tasks/{task_id}`（直连）轮询。
- **幂等由服务端保证**：按 `sha256(tenant:person:template:data_version)` 自动生成幂等键，同参数的非 failed 任务直接复用，客户端**无需**传 `idempotency_key`。

### 6.3 DPS 统一响应

```json
{ "code": "0", "message": "ok", "data": { }, "request_id": "..." }
```

错误映射：`400/401/403/404/422` 等按 `src/rest_api/error_handlers.py` 转为统一 `{code,message,data,request_id}`。

### 6.4 直连 DPS

直连 `http://<dps-host>:8030`，业务路径前缀为 `/api/v2`（兼容 `/api/v1`），健康检查 `GET /health`。

> **路径命名差异**：经网关为复数（`/portraits/calculate`、`/portraits/tasks/{id}`），直连 DPS 为单数（`/portrait/calculate`、`/portrait/tasks/{id}`）。

### 6.5 DPS 完整报文样例

> **注意**：DPS 响应的 `code` 使用 **HTTP 语义**（`200`/`202`/`400`/`404`），**不是** OpenBase 的 `0`。以下为直连 `/api/v2`。

#### 6.5.1 同步计算画像

请求：
```http
POST /api/v2/portrait/calculate HTTP/1.1
Content-Type: application/json
X-Tenant-ID: t-default

{ "person_id": "p-1001", "template_code": "default" }
```

响应 `200`：
```json
{
  "code": 200,
  "message": "success",
  "data": {
    "person_id": "p-1001",
    "dimensions": {
      "ability": {
        "dimension": "ability",
        "score": 82.5,
        "tags": { "skill": "高", "growth": "快" },
        "confidence": 0.90,
        "description": "能力维度"
      },
      "stability": {
        "dimension": "stability",
        "score": 75.0,
        "tags": {},
        "confidence": 0.85,
        "description": null
      }
    },
    "overall_score": 78.7,
    "confidence": 0.88,
    "data_completeness": 0.92,
    "calculated_at": "2026-11-26T10:00:00+00:00",
    "calculation_time_ms": 132.4,
    "template_code": "default",
    "template_version": 3,
    "result_namespace": "attributes_json[default]"
  }
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `person_id` | string | 人员 ID |
| `dimensions` | object | 维度 code → `DimensionResult` |
| `dimensions[].dimension` | string | 维度名称 |
| `dimensions[].score` | float | 维度分数（0–100） |
| `dimensions[].tags` | object | 维度标签字典 |
| `dimensions[].confidence` | float | 维度置信度（0–1） |
| `dimensions[].description` | string? | 维度描述 |
| `overall_score` | float | 综合评分（0–100） |
| `confidence` | float | 综合置信度（0–1） |
| `data_completeness` | float | 数据完整度（0–1） |
| `calculated_at` | string | 计算时间（ISO 8601） |
| `calculation_time_ms` | float | 计算耗时 |

> 指定 `template_code` 时额外返回 `template_code`/`template_version`/`result_namespace`（非默认模板结果落在 `attributes_json[模板]` 命名空间），可能附带 `source_precedence`、`storage`。

#### 6.5.2 异步计算 + 任务查询

请求：
```http
POST /api/v2/portrait/calculate?async=true HTTP/1.1
Content-Type: application/json

{ "person_id": "p-1001", "template_code": "default" }
```

响应 `202`：
```json
{ "code": 202, "message": "accepted", "data": { "task_id": "a1b2c3d4", "status": "pending" } }
```

查询任务：
```http
GET /api/v2/portrait/tasks/a1b2c3d4 HTTP/1.1
```

响应 `200`：
```json
{
  "code": 200,
  "message": "success",
  "data": {
    "task_id": "a1b2c3d4",
    "person_id": "p-1001",
    "tenant_id": "t-default",
    "template_code": "default",
    "status": "succeeded",
    "data_version": 5,
    "error": null,
    "result": { "person_id": "p-1001", "overall_score": 78.7, "dimensions": {}, "confidence": 0.88, "data_completeness": 0.92, "calculated_at": "2026-11-26T10:00:05+00:00", "calculation_time_ms": 130.1 },
    "created_at": "2026-11-26T10:00:00+00:00",
    "started_at": "2026-11-26T10:00:01+00:00",
    "finished_at": "2026-11-26T10:00:05+00:00"
  }
}
```

`status` 取值：`pending` | `running` | `succeeded` | `failed`（失败时 `error` 为错误摘要，支持 `/portrait/tasks/{id}/retry` 重试）。

#### 6.5.3 画像列表 / 详情（经网关）

```http
GET /api/v1/dps-proxy/portraits?page=1&page_size=20 HTTP/1.1
GET /api/v1/dps-proxy/portraits/p-1001 HTTP/1.1
GET /api/v1/dps-proxy/portraits/by-external/crm-888 HTTP/1.1
```

响应均为 `{ "code": 200, "message": "success", "data": ... }`（列表 `data` 含 `items`/`total`；字段以 DPS portrait 查询模型为准）。

#### 6.5.4 错误响应

```json
{ "code": 404, "message": "人员不存在: person_id=p-9999", "data": null }
```

| HTTP / `code` | 场景 |
|---------------|------|
| 400 | `person_id` 为空、模板不存在/未激活、模板未声明维度 |
| 401/403 | 未认证/无权限 |
| 404 | 人员或任务不存在 |
| 422 | 请求体校验失败 |

> 经网关时由 OpenBase 统一转为 `{code, message, detail, request_id}`；直连 DPS 为 `{code, message, data}`（`code` 为 HTTP 状态码）。

---

## 7. Agent 组合对接最佳实践

一个典型 Agent 一轮对话的组合调用顺序：

```
1) OpenRAG  /query/retrieve        检索相关片段（只取 chunks，不生成）
2) OpenMemory /recall              召回用户长期记忆
3) OpenLLM  /chat/stream           携带 [系统提示 + 检索片段 + 记忆] 流式生成
4) OpenMemory /remember            写入本轮重要结论
5) DPS      /portraits/calculate   按需触发画像更新（异步）
```

要点：

| 主题 | 建议 |
|------|------|
| 上下文拼装 | 检索片段放 system/context，记忆作为偏好注入；避免超长导致截断 |
| 流式优先 | 用户可感知场景用 `/chat/stream`；批量离线任务用非流式 |
| 记忆一致性 | `user_id`/`tenant_id` 全链路一致，否则召回为空或串租户 |
| 画像异步 | 画像计算较重，用 `async` + 轮询，勿阻塞对话主链路 |
| 降级 | OpenRAG/OpenMemory 不可用时降级为纯 LLM 对话，并记录告警 |
| 错误处理 | `SYS_502`（上游 unreachable）重试；`4xx` 不重试；保留 `request_id` 排障 |

### 7.1 端到端 Python 示例（经网关）

```python
import httpx

BASE = "http://<openbase-host>:8000/api/v1"
H = {"Authorization": f"Bearer {TOKEN}"}

with httpx.Client(timeout=60) as c:
    # 1) 检索
    chunks = c.post(f"{BASE}/rag-proxy/collections/{cid}/query/retrieve",
                    headers=H, json={"query": "退款政策", "top_k": 5}).json()["data"]
    # 2) 召回记忆
    mem = c.post(f"{BASE}/memory-proxy/recall", headers=H,
                 json={"query": "用户偏好", "user_id": uid, "top_k": 3}).json()["data"]
    # 3) 流式生成
    context = "\n".join(x["content"] for x in chunks)
    with c.stream("POST", f"{BASE}/llm-proxy/chat/stream", headers=H,
                  json={"model": "qwen2.5:0.5b", "stream": True,
                        "messages": [{"role": "system", "content": f"参考资料:\n{context}"},
                                     {"role": "user", "content": "退款政策是什么？"}]}) as r:
        for line in r.iter_lines():
            if line.startswith("data:"):
                print(line[5:])
    # 4) 写入记忆（结论）
    c.post(f"{BASE}/memory-proxy/remember", headers=H,
           json={"content": "用户咨询退款政策", "user_id": uid, "session_id": sid})
```

---

## 8. 健康检查与运维对接

| 服务 | 经网关 | 直连 |
|------|--------|------|
| OpenLLM | `GET /api/v1/llm-proxy/health` | `GET /v1/health` 或 `/health` |
| OpenRAG | `GET /api/v1/rag-proxy/health` | `GET /system/health` |
| OpenMemory | `GET /api/v1/memory-proxy/health` | `GET /health`（+ `/health/readiness`、`/health/liveness`） |
| DPS | `GET /api/v1/dps-proxy/health` | `GET /health` |
| OpenBase 底座 | `GET /api/v1/auth/me`（连通性/权限自检） | `GET /health` |

建议外部系统做**分层健康探测**：先探 OpenBase 网关，再探各 `-proxy/health`；任一 `502/503` 触发降级。

---

## 9. 安全与合规

| 要求 | 说明 |
|------|------|
| 凭证保护 | Token/API Key 仅服务端持有，禁止写入前端或日志；`.env` 不入 Git |
| 租户隔离 | 所有读写带租户上下文，禁止跨租户查询 |
| 最小权限 | API Key 按 scope 授权，遵循最小可用原则 |
| 数据脱敏 | 记忆/画像含个人数据，落库与传输遵循脱敏规范；日志不记录完整请求体与隐私字段 |
| 审计 | 关键写操作（画像计算、记忆写入）经网关自动留痕 |

---

## 10. 常见问题

| 现象 | 排查 |
|------|------|
| `SYS_502 upstream openllm unreachable` | OpenLLM(8001) 未启动或端口不通；按编排器检查 |
| 召回为空 | `user_id`/租户不一致，或记忆尚未写入 |
| 401 `AUTH_401_EXPIRED` | Token 过期，调用 `/auth/refresh` |
| 403 `AUTH_API_KEY_INVALID` | Key 无效或未绑定服务账号 |
| 浏览器 `BodyStreamBuffer was aborted` | 用原生 fetch 消费 SSE，勿用 axios stream 适配 |
| 流式不逐字（一次性返回） | 中间层启用了压缩/缓冲；确保 `X-Accel-Buffering: no`、无 gzip |
| `PARAM_400` 导出超限 | 命中数 > 10000，缩小时间窗或分页 |

---

## 11. 附录

### 11.1 端口一览

| 服务 | 默认端口 |
|------|---------|
| OpenBase | 8000 |
| OpenLLM | 8001 |
| OpenRAG | 8010 |
| OpenMemory | 8020 |
| DPS | 8030 |
| OIDC IdP（可选） | 8090 |

### 11.2 术语

| 术语 | 含义 |
|------|------|
| 网关代理（`*-proxy`） | OpenBase 对外统一入口，做鉴权/租户注入/透传 |
| 直连 | 绕过网关直接访问下游服务端口 |
| SSE | Server-Sent Events，服务端推送流式事件 |
| 画像（Portrait） | DPS 基于用户数据生成的标签化画像 |

---

## 12. 修订历史

| 版本 | 日期 | 修改人 | 摘要 |
|------|------|--------|------|
| v1.3.0 | 2026-11-26 | AD-OpenBase-Dev | 补齐剩余端点报文：**OpenLLM 3.6**（模型详情、会话 CRUD/归档/消息、提示词组装 template/preview/compare，含 `/prompt/assembly` 与网关 `/prompt-assembly` 路径差异）；**OpenRAG 4.6**（集合详情/更新/删除、文档列表/详情/重索引/删除、system health/stats/config，含 `DocumentResponse`/`CollectionResponse` 字段与 `DocumentStatus`） |
| v1.2.0 | 2026-11-26 | AD-OpenBase-Dev | 补充 **OpenMemory 完整报文样例**（remember/recall/forget/memories，含 `MemoryResult`、`RecallResponse`、错误响应）与 **DPS 完整报文样例**（同步/异步画像计算、任务查询、画像列表/详情、错误响应）；修正 DPS 画像计算真实路径（直连单数 `/portrait/calculate`、`async` 为 query 参数、幂等键服务端自动生成） |
| v1.1.0 | 2026-11-26 | AD-OpenBase-Dev | 补充 **OpenLLM 完整报文样例**（模型列表/非流式对话/流式 SSE/Embedding/原生 `/chat-stream/stream`/错误响应）与 **OpenRAG 完整报文样例**（建库/文档上传/RAG 查询/纯检索/流式 SSE，含 `{code,message,data,timestamp}` 统一包装与 `start/token/done/error` 事件）；修正 `/chat-stream/stream` 方法为 GET |
| v1.0.0 | 2026-11-26 | AD-OpenBase-Dev | 初始创建：架构与两种对接方式、通用认证/错误码/SSE、OpenLLM/OpenRAG/OpenMemory/DPS 详细接口、Agent 组合最佳实践、运维与安全 |
