<template>
  <div class="page-card">
    <div class="page-toolbar">
      <div class="toolbar-filters">
        <el-input
          v-model="filters.keyword"
          placeholder="搜索文档标题或文件名"
          clearable
          style="width: 220px"
          @keyup.enter="loadDocuments"
        />
        <el-select
          v-model="filters.status"
          placeholder="解析状态"
          clearable
          style="width: 140px"
          @change="loadDocuments"
        >
          <el-option label="排队中" value="pending" />
          <el-option label="解析中" value="processing" />
          <el-option label="已完成" value="completed" />
          <el-option label="失败" value="failed" />
        </el-select>
        <el-select
          v-model="filters.department_id"
          placeholder="按授权部门筛选"
          clearable
          style="width: 180px"
          @change="loadDocuments"
        >
          <el-option v-for="d in departments" :key="d.id" :label="d.name" :value="d.id" />
        </el-select>
        <el-button @click="loadDocuments">刷新</el-button>
      </div>

      <el-button v-if="auth.isAdmin" type="primary" @click="openUploadDialog">
        上传知识文档
      </el-button>
    </div>

    <el-table v-loading="loading" :data="documents" stripe empty-text="暂无文档">
      <el-table-column prop="id" label="ID" width="70" />
      <el-table-column prop="title" label="文档标题" min-width="200" show-overflow-tooltip />
      <el-table-column prop="file_name" label="原文件名" min-width="180" show-overflow-tooltip />
      <el-table-column label="大小" width="100">
        <template #default="{ row }">{{ formatSize(row.file_size) }}</template>
      </el-table-column>
      <el-table-column label="解析状态" width="110">
        <template #default="{ row }">
          <el-tooltip v-if="row.error_message" :content="row.error_message" placement="top">
            <el-tag size="small" :type="statusType(row.status)">{{ statusLabel(row.status) }}</el-tag>
          </el-tooltip>
          <el-tag v-else size="small" :type="statusType(row.status)">{{ statusLabel(row.status) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="chunk_count" label="分块数" width="85" />
      <el-table-column label="授权可见部门" min-width="200">
        <template #default="{ row }">
          <el-space wrap :size="4">
            <el-tag v-for="dept in row.departments" :key="dept.id" size="small" type="primary" effect="plain">
              {{ dept.name }}
            </el-tag>
          </el-space>
        </template>
      </el-table-column>
      <el-table-column prop="permission_version" label="权限版本" width="90">
        <template #default="{ row }">v{{ row.permission_version }}</template>
      </el-table-column>
      <el-table-column v-if="auth.isAdmin" label="操作" width="160" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openPermDialog(row)">调整权限</el-button>
          <el-popconfirm title="确认删除文档并清理向量库数据？" @confirm="handleDelete(row.id)">
            <template #reference>
              <el-button link type="danger">删除</el-button>
            </template>
          </el-popconfirm>
        </template>
      </el-table-column>
    </el-table>

    <div class="pagination-wrap">
      <el-pagination
        v-model:current-page="page"
        v-model:page-size="pageSize"
        :total="total"
        layout="total, prev, pager, next"
        @current-change="loadDocuments"
      />
    </div>

    <!-- Upload Document Dialog -->
    <el-dialog v-model="uploadVisible" title="上传企业知识文档" width="520px" destroy-on-close>
      <el-form label-position="top">
        <el-form-item label="选择文件（支持 PDF / DOCX / MD / TXT）" required>
          <input
            type="file"
            accept=".pdf,.docx,.md,.markdown,.txt"
            @change="handleFileChange"
          />
          <div v-if="uploadForm.file" class="file-hint">
            已选择：{{ uploadForm.file.name }}（{{ formatSize(uploadForm.file.size) }}）
          </div>
        </el-form-item>
        <el-form-item label="文档展示标题（留空默认取文件名）">
          <el-input v-model="uploadForm.title" placeholder="例如：2026年研发部架构规范" />
        </el-form-item>
        <el-form-item label="授权可见部门（写入 Qdrant allowed_depts 预过滤）" required>
          <el-select
            v-model="uploadForm.departmentIds"
            multiple
            placeholder="请选择至少一个部门"
            style="width: 100%"
          >
            <el-option v-for="d in selectableDepts" :key="d.id" :label="`${d.name} (${d.code})`" :value="d.id" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="uploadVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="handleUpload">
          上传并异步向量化
        </el-button>
      </template>
    </el-dialog>

    <!-- Edit Permissions Dialog -->
    <el-dialog v-model="permVisible" title="调整文档部门可见范围" width="480px" destroy-on-close>
      <p class="perm-tip">
        修改后系统将递增权限版本，并异步同步更新 Qdrant 中该文档所有分块的 <code>allowed_depts</code>。
      </p>
      <el-select
        v-model="permForm.departmentIds"
        multiple
        placeholder="请选择授权部门"
        style="width: 100%"
      >
        <el-option v-for="d in selectableDepts" :key="d.id" :label="`${d.name} (${d.code})`" :value="d.id" />
      </el-select>
      <template #footer>
        <el-button @click="permVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="handleUpdatePermissions">
          保存并同步向量库
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { departmentApi, documentApi } from '@/api'
import { useAuthStore } from '@/stores/auth'
import type { DepartmentItem, DocumentItem } from '@/types'

const auth = useAuthStore()
const loading = ref(false)
const submitting = ref(false)
const documents = ref<DocumentItem[]>([])
const departments = ref<DepartmentItem[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(15)

const filters = reactive({
  keyword: '',
  status: '',
  department_id: undefined as number | undefined,
})

const uploadVisible = ref(false)
const uploadForm = reactive<{ file: File | null; title: string; departmentIds: number[] }>({
  file: null,
  title: '',
  departmentIds: [],
})

const permVisible = ref(false)
const permForm = reactive<{ docId: number; departmentIds: number[] }>({
  docId: 0,
  departmentIds: [],
})

const selectableDepts = computed(() => {
  if (auth.isSuperAdmin) return departments.value
  const mine = new Set(auth.user?.dept_ids || [])
  return departments.value.filter((d) => mine.has(d.id))
})

let pollTimer: number | null = null

function statusType(status: string) {
  if (status === 'completed') return 'success'
  if (status === 'failed') return 'danger'
  return 'warning'
}

function statusLabel(status: string) {
  const map: Record<string, string> = {
    pending: '排队中',
    processing: '解析中',
    completed: '已完成',
    failed: '失败',
  }
  return map[status] || status
}

function formatSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

async function loadDocuments() {
  loading.value = true
  try {
    const res = await documentApi.list({
      page: page.value,
      page_size: pageSize.value,
      keyword: filters.keyword || undefined,
      status: filters.status || undefined,
      department_id: filters.department_id,
    })
    documents.value = res.items
    total.value = res.total
    schedulePollingIfNeeded()
  } finally {
    loading.value = false
  }
}

function schedulePollingIfNeeded() {
  if (pollTimer) {
    window.clearTimeout(pollTimer)
    pollTimer = null
  }
  const hasRunning = documents.value.some((d) => d.status === 'pending' || d.status === 'processing')
  if (hasRunning) {
    pollTimer = window.setTimeout(() => loadDocuments(), 5000)
  }
}

function openUploadDialog() {
  uploadForm.file = null
  uploadForm.title = ''
  uploadForm.departmentIds = auth.user?.dept_ids?.length ? [...auth.user.dept_ids] : []
  uploadVisible.value = true
}

function handleFileChange(event: Event) {
  const input = event.target as HTMLInputElement
  const selected = input.files?.[0] || null
  uploadForm.file = selected
  if (selected && !uploadForm.title) {
    uploadForm.title = selected.name.replace(/\.[^.]+$/, '')
  }
}

async function handleUpload() {
  if (!uploadForm.file) {
    ElMessage.warning('请选择要上传的文档文件')
    return
  }
  if (!uploadForm.departmentIds.length) {
    ElMessage.warning('请至少选择一个授权部门')
    return
  }
  submitting.value = true
  try {
    await documentApi.upload(uploadForm.file, uploadForm.departmentIds, uploadForm.title)
    ElMessage.success('文档已上传并进入异步向量化队列')
    uploadVisible.value = false
    await loadDocuments()
  } finally {
    submitting.value = false
  }
}

function openPermDialog(doc: DocumentItem) {
  permForm.docId = doc.id
  permForm.departmentIds = [...doc.allowed_dept_ids]
  permVisible.value = true
}

async function handleUpdatePermissions() {
  if (!permForm.departmentIds.length) {
    ElMessage.warning('至少保留一个授权部门')
    return
  }
  submitting.value = true
  try {
    await documentApi.updatePermissions(permForm.docId, permForm.departmentIds)
    ElMessage.success('权限已更新并触发向量库同步')
    permVisible.value = false
    await loadDocuments()
  } finally {
    submitting.value = false
  }
}

async function handleDelete(id: number) {
  await documentApi.remove(id)
  ElMessage.success('文档已删除')
  await loadDocuments()
}

onMounted(async () => {
  departments.value = await departmentApi.list()
  await loadDocuments()
})

onBeforeUnmount(() => {
  if (pollTimer) window.clearTimeout(pollTimer)
})
</script>

<style scoped>
.pagination-wrap {
  margin-top: 16px;
  display: flex;
  justify-content: flex-end;
}

.file-hint {
  margin-top: 6px;
  font-size: 12px;
  color: #4b5563;
}

.perm-tip {
  margin: 0 0 12px;
  font-size: 13px;
  color: #4b5563;
}
</style>
