<template>
  <div class="chat-container page-card">
    <div class="chat-header">
      <div>
        <h2 class="chat-title">企业知识库流式问答测试台</h2>
        <p class="chat-sub">
          后端自动基于当前登录 JWT 解析所属部门并执行检索前过滤（Pre-filtering）：
          <el-tag
            v-for="dept in auth.user?.departments || []"
            :key="dept.id"
            size="small"
            type="primary"
            effect="plain"
            style="margin-left: 6px"
          >
            {{ dept.name }} (#{{ dept.id }})
          </el-tag>
          <el-tag v-if="!(auth.user?.departments?.length)" size="small" type="danger" style="margin-left: 6px">
            未分配部门（将拒绝召回）
          </el-tag>
        </p>
      </div>
      <el-button size="small" @click="messages = []">清空会话</el-button>
    </div>

    <div ref="scrollRef" class="chat-messages">
      <div v-if="!messages.length" class="empty-state">
        <el-icon :size="36" color="#93c5fd"><ChatDotRound /></el-icon>
        <p>输入问题测试当前账号的部门级隔离检索与引用溯源效果</p>
      </div>

      <div v-for="msg in messages" :key="msg.id" :class="['msg-row', msg.role]">
        <div class="msg-bubble">
          <div class="msg-text">{{ msg.content || (msg.streaming ? '正在检索并生成回答...' : '') }}</div>

          <div v-if="msg.sources?.length" class="msg-sources">
            <span class="source-label">命中引用：</span>
            <el-tag v-for="src in msg.sources" :key="src" size="small" type="success" effect="light">
              {{ src }}
            </el-tag>
          </div>

          <div v-if="msg.role === 'assistant' && !msg.streaming && msg.logId" class="msg-actions">
            <el-button
              size="small"
              :type="msg.feedback === 1 ? 'success' : 'default'"
              text
              @click="sendFeedback(msg, 1)"
            >
              👍 有帮助
            </el-button>
            <el-button
              size="small"
              :type="msg.feedback === -1 ? 'danger' : 'default'"
              text
              @click="sendFeedback(msg, -1)"
            >
              👎 待改进
            </el-button>
          </div>
        </div>
      </div>
    </div>

    <form class="chat-input-bar" @submit.prevent="handleSend">
      <el-input
        v-model="question"
        placeholder="请输入你想查询的知识库问题，按 Enter 发送..."
        :disabled="streaming"
        size="large"
      />
      <el-button v-if="!streaming" type="primary" size="large" native-type="submit">发送</el-button>
      <el-button v-else type="warning" size="large" @click="stopStreaming">停止</el-button>
    </form>
  </div>
</template>

<script setup lang="ts">
import { nextTick, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { qaApi, streamChatQuestion } from '@/api'
import { useAuthStore } from '@/stores/auth'

interface ChatMessage {
  id: number
  role: 'user' | 'assistant'
  content: string
  streaming?: boolean
  sources?: string[]
  logId?: number | null
  feedback?: 1 | -1 | null
}

const auth = useAuthStore()
const question = ref('')
const streaming = ref(false)
const messages = ref<ChatMessage[]>([])
const scrollRef = ref<HTMLElement>()
let abortController: AbortController | null = null
let seq = 1

async function scrollToBottom() {
  await nextTick()
  if (scrollRef.value) {
    scrollRef.value.scrollTop = scrollRef.value.scrollHeight
  }
}

async function handleSend() {
  const q = question.value.trim()
  if (!q || streaming.value) return

  messages.value.push({ id: seq++, role: 'user', content: q })
  const assistantMsg: ChatMessage = {
    id: seq++,
    role: 'assistant',
    content: '',
    streaming: true,
    sources: [],
    logId: null,
    feedback: null,
  }
  messages.value.push(assistantMsg)
  question.value = ''
  streaming.value = true
  abortController = new AbortController()
  await scrollToBottom()

  try {
    await streamChatQuestion(
      q,
      {
        onToken: (text) => {
          assistantMsg.content += text
          scrollToBottom()
        },
        onDone: (meta) => {
          assistantMsg.sources = meta.sources || []
          assistantMsg.logId = meta.log_id ?? null
          assistantMsg.streaming = false
        },
        onError: (msg) => {
          assistantMsg.content = assistantMsg.content || msg
          assistantMsg.streaming = false
          ElMessage.error(msg)
        },
      },
      abortController.signal,
    )
  } catch (err) {
    if ((err as Error).name !== 'AbortError') {
      assistantMsg.content = assistantMsg.content || '请求中断，请重试'
    }
  } finally {
    assistantMsg.streaming = false
    streaming.value = false
    abortController = null
    await scrollToBottom()
  }
}

function stopStreaming() {
  abortController?.abort()
}

async function sendFeedback(msg: ChatMessage, value: 1 | -1) {
  if (!msg.logId) return
  await qaApi.feedback(msg.logId, value)
  msg.feedback = value
  ElMessage.success('感谢您的反馈')
}
</script>

<style scoped>
.chat-container {
  height: calc(100vh - 98px);
  display: flex;
  flex-direction: column;
}

.chat-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  padding-bottom: 14px;
  border-bottom: 1px solid #e5e7eb;
}

.chat-title {
  margin: 0 0 6px;
  font-size: 16px;
}

.chat-sub {
  margin: 0;
  font-size: 13px;
  color: #6b7280;
}

.chat-messages {
  flex: 1;
  overflow-y: auto;
  padding: 16px 4px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.empty-state {
  margin: auto;
  text-align: center;
  color: #6b7280;
  font-size: 14px;
}

.msg-row {
  display: flex;
}

.msg-row.user {
  justify-content: flex-end;
}

.msg-row.assistant {
  justify-content: flex-start;
}

.msg-bubble {
  max-width: 78%;
  padding: 12px 16px;
  border-radius: 12px;
  line-height: 1.65;
  white-space: pre-wrap;
  word-break: break-word;
}

.msg-row.user .msg-bubble {
  background: #2563eb;
  color: #ffffff;
}

.msg-row.assistant .msg-bubble {
  background: #f3f4f6;
  color: #111827;
}

.msg-sources {
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px dashed #d1d5db;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.source-label {
  font-size: 12px;
  color: #4b5563;
}

.msg-actions {
  margin-top: 6px;
  display: flex;
  gap: 4px;
}

.chat-input-bar {
  display: flex;
  gap: 10px;
  padding-top: 12px;
  border-top: 1px solid #e5e7eb;
}
</style>
