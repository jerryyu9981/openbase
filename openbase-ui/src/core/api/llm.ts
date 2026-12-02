/**
 * OpenLLM llm-proxy API 封装（v1.4.3 R-379）
 * 全部走 OpenBase /api/v1/llm-proxy/*，前端零密钥接触（OpenLLM 密钥由 OpenBase 持有）。
 * 对齐《OpenBase-API接口设计文档-v1.4.3》§1（12 端点）
 *
 * v1.4.8 D2 / R-396：请求体新增**可选** `session_id`（会话标识），由 `@/core/session`
 * 统一注入（缺省取当前会话标识，显式传入优先），使编排侧会话轴与回写记账按会话对齐。
 */
import { http, resolveTestCaseHeaders, tokenStore } from '@/core/api/http'
import { withSessionId } from '@/core/session'
import type { ContextMeta, ContextPolicy } from '@/core/contextPolicy'

export interface LlmModel {
  id: string
  object?: string
  created?: number
  owned_by?: string
  name?: string
  provider?: string
  type?: string
  capabilities?: string[]
  status?: string
  [key: string]: unknown
}

export interface Conversation {
  id: string
  title?: string
  model?: string
  messages?: number
  started_at?: string
  tokens?: number
  archived?: boolean
  [key: string]: unknown
}

export interface ChatMessage {
  role: 'user' | 'assistant' | 'system'
  content: string
}

export interface ChatChunk {
  model?: string
  choices?: Array<{ delta?: { content?: string }; message?: { content?: string } }>
  usage?: { total_tokens?: number }
  /** 批次 4 R7：上游回显的上下文裁剪结果（同步响应的 data 内） */
  context_meta?: ContextMeta
  [key: string]: unknown
}

export interface SseEvent {
  event: string
  data: string
}

/**
 * 对话流式请求体（双通道）
 *
 * - 直连（缺省）：`model + messages`，OpenLLM 归一化为单 llm 组件（通道 A，不经编排）；
 * - 自动编排：`mode: 'auto' + query`，由 OpenLLM 组件路由器决定是否装配
 *   画像（DPS）/记忆（OpenMemory）/知识库（OpenRAG）（通道 B）。
 *   两者不可同时生效：同时携带 `model + messages` 时按直连处理。
 */
export interface ChatStreamPayload extends Record<string, unknown> {
  model?: string
  messages?: ChatMessage[]
  session_id?: string
  /** 通道选择：auto=统一编排；explicit=显式 pipeline；缺省=直连模型 */
  mode?: 'auto' | 'explicit'
  /** 编排模式的用户查询（mode 非空时必填） */
  query?: string
  /** 编排模式组件开关：enable_memory / enable_rag / kb_id / model / user_id */
  options?: Record<string, unknown>
  /** 输出模式：llm_response / raw_results（流式仅支持 llm_response） */
  output_mode?: 'llm_response' | 'raw_results'
  /** 批次 4 R7：上下文裁剪策略（来自「推理设置」本地配置），后端原样透传 */
  context_policy?: ContextPolicy
}

/** 解析 SSE ReadableStream，按事件分发（event: routing/chunk/done/error/usage） */
export async function parseSseStream(
  stream: ReadableStream<Uint8Array>,
  onEvent: (evt: SseEvent) => void,
): Promise<void> {
  const reader = stream.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let eventName = 'message'
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const lines = buffer.split('\n')
      buffer = lines.pop() || ''
      for (const line of lines) {
        const trimmed = line.replace(/\r$/, '')
        if (trimmed === '') {
          // 空行 = 事件结束
          if (eventName || buffer === '') {
            onEvent({ event: eventName, data: '' })
          }
          eventName = 'message'
          continue
        }
        if (trimmed.startsWith('event:')) {
          eventName = trimmed.slice(6).trim()
        } else if (trimmed.startsWith('data:')) {
          onEvent({ event: eventName, data: trimmed.slice(5).trim() })
        }
      }
    }
  } finally {
    reader.releaseLock()
  }
}

export const llmApi = {
  /** 模型列表（GET /api/v1/llm-proxy/models） */
  async fetchModels(): Promise<{ models: LlmModel[] }> {
    const { data } = await http.get<{ code: number; data: { models: LlmModel[] } }>('/llm-proxy/models')
    return data.data
  },

  /** 模型详情（GET /api/v1/llm-proxy/models/{id}） */
  async fetchModelDetail(modelId: string): Promise<LlmModel> {
    const { data } = await http.get<{ code: number; data: LlmModel }>(`/llm-proxy/models/${encodeURIComponent(modelId)}`)
    return data.data
  },

  /** 对话（非流式，POST /api/v1/llm-proxy/chat） */
  async sendChat(payload: { model: string; messages: ChatMessage[]; session_id?: string }): Promise<{ choices: ChatChunk['choices'] }> {
    const { data } = await http.post<{ code: number; data: { choices: ChatChunk['choices'] } }>('/llm-proxy/chat', { ...withSessionId(payload), stream: false })
    return data.data
  },

  /**
   * 对话流式（POST /api/v1/llm-proxy/chat/stream）
   * SSE 逐事件透传：event: routing → chunk×N → done
   * adapter: 'fetch'：浏览器端 XHR 不支持 responseType 'stream'，
   * fetch adapter 返回真实 ReadableStream 供 SSE 逐事件消费（TD-新增-011 偿还，v1.4.5）
   */
  async sendChatStream(
    payload: ChatStreamPayload,
    onEvent: (evt: SseEvent) => void,
  ): Promise<void> {
    // 直连 fetch 消费 SSE：规避 axios fetch adapter 在 stream 模式下
    // 因内部 signal/timeout 绑定 response.body 而在浏览器侧抛 `BodyStreamBuffer was aborted`
    const headers: Record<string, string> = {
      'Content-Type': 'application/json',
      Accept: 'text/event-stream',
      ...resolveTestCaseHeaders(typeof window !== 'undefined' ? window.location.search : ''),
    }
    const accessToken = tokenStore.access
    if (accessToken) headers.Authorization = `Bearer ${accessToken}`
    const response = await fetch('/api/v1/llm-proxy/chat/stream', {
      method: 'POST',
      headers,
      body: JSON.stringify({ ...withSessionId(payload), stream: true }),
    })
    if (!response.ok) {
      let detail = ''
      try {
        detail = (await response.text()).slice(0, 200)
      } catch {
        // 响应体不可读时仅保留状态码
      }
      throw new Error(`HTTP ${response.status}${detail ? `: ${detail}` : ''}`)
    }
    if (response.body) {
      await parseSseStream(response.body, onEvent)
      return
    }
    // 非流式兜底（上游降级非流式时）
    onEvent({ event: 'done', data: JSON.stringify({}) })
  },

  /** 上游健康（GET /api/v1/llm-proxy/health） */
  async getLlmHealth(): Promise<{ status: string; version?: string }> {
    const { data } = await http.get<{ code: number; data: { status: string; version?: string } }>('/llm-proxy/health')
    return data.data
  },

  /** 会话列表（GET /api/v1/llm-proxy/conversations） */
  async listConversations(params?: { status?: string; skip?: number; limit?: number }): Promise<{ items: Conversation[]; total?: number }> {
    const { data } = await http.get<{ code: number; data: { items: Conversation[]; total?: number } }>('/llm-proxy/conversations', { params })
    return data.data
  },

  /** 新建会话（POST /api/v1/llm-proxy/conversations） */
  async createConversation(payload: { title?: string; model?: string; system_prompt?: string }): Promise<Conversation> {
    const { data } = await http.post<{ code: number; data: Conversation }>('/llm-proxy/conversations', payload)
    return data.data
  },

  /** 归档/取消归档（POST /api/v1/llm-proxy/conversations/{id}/archive） */
  async archiveConversation(conversationId: string, payload?: Record<string, unknown>): Promise<Conversation> {
    const { data } = await http.post<{ code: number; data: Conversation }>(
      `/llm-proxy/conversations/${encodeURIComponent(conversationId)}/archive`,
      payload || {},
    )
    return data.data
  },

  /** 删除会话（DELETE /api/v1/llm-proxy/conversations/{id}） */
  async deleteConversation(conversationId: string): Promise<unknown> {
    const { data } = await http.delete<{ code: number; data: unknown }>(`/llm-proxy/conversations/${encodeURIComponent(conversationId)}`)
    return data.data
  },

  /** 会话消息列表（GET /api/v1/llm-proxy/conversations/{id}/messages） */
  async listMessages(conversationId: string): Promise<ChatMessage[]> {
    const { data } = await http.get<{ code: number; data: ChatMessage[] }>(`/llm-proxy/conversations/${encodeURIComponent(conversationId)}/messages`)
    return data.data
  },
}
