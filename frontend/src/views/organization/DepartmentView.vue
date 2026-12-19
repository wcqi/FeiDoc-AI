<template>
  <div class="page-card">
    <div class="page-toolbar">
      <div class="toolbar-filters">
        <el-button @click="loadDepartments">刷新部门树</el-button>
      </div>
      <el-button type="primary" @click="openCreate(null)">新建顶级部门</el-button>
    </div>

    <el-table
      v-loading="loading"
      :data="deptTree"
      row-key="id"
      default-expand-all
      :tree-props="{ children: 'children' }"
      stripe
      empty-text="暂无部门"
    >
      <el-table-column prop="name" label="部门名称" min-width="200" />
      <el-table-column prop="code" label="部门编码" width="140" />
      <el-table-column prop="id" label="部门 ID" width="90" />
      <el-table-column prop="feishu_dept_id" label="飞书部门 ID" width="160">
        <template #default="{ row }">{{ row.feishu_dept_id || '-' }}</template>
      </el-table-column>
      <el-table-column prop="description" label="描述" show-overflow-tooltip />
      <el-table-column prop="is_active" label="状态" width="90">
        <template #default="{ row }">
          <el-tag size="small" :type="row.is_active ? 'success' : 'info'">
            {{ row.is_active ? '启用' : '停用' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="210" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openCreate(row.id)">加子部门</el-button>
          <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
          <el-popconfirm
            v-if="auth.isSuperAdmin"
            title="确认删除该部门？"
            @confirm="handleDelete(row.id)"
          >
            <template #reference>
              <el-button link type="danger">删除</el-button>
            </template>
          </el-popconfirm>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog
      v-model="dialogVisible"
      :title="editingId ? '编辑部门' : '新建部门'"
      width="480px"
      destroy-on-close
    >
      <el-form label-position="top">
        <el-form-item label="部门名称" required>
          <el-input v-model="form.name" placeholder="例如：研发部" />
        </el-form-item>
        <el-form-item label="部门编码（字母/数字/下划线）" required>
          <el-input v-model="form.code" placeholder="例如：RD" />
        </el-form-item>
        <el-form-item label="上级部门">
          <el-select v-model="form.parent_id" clearable placeholder="留空表示顶级部门" style="width: 100%">
            <el-option
              v-for="d in flatDepts.filter((x) => x.id !== editingId)"
              :key="d.id"
              :label="`${d.name} (${d.code})`"
              :value="d.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="飞书部门 ID（可选）">
          <el-input v-model="form.feishu_dept_id" placeholder="例如：od-xxxx" />
        </el-form-item>
        <el-form-item label="排序权重">
          <el-input-number v-model="form.sort_order" :min="0" />
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="form.description" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="handleSubmit">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { departmentApi } from '@/api'
import { useAuthStore } from '@/stores/auth'
import type { DepartmentItem } from '@/types'

const auth = useAuthStore()
const loading = ref(false)
const submitting = ref(false)
const deptTree = ref<DepartmentItem[]>([])
const flatDepts = ref<DepartmentItem[]>([])
const dialogVisible = ref(false)
const editingId = ref<number | null>(null)

const form = reactive({
  name: '',
  code: '',
  parent_id: null as number | null,
  feishu_dept_id: '',
  description: '',
  sort_order: 0,
})

async function loadDepartments() {
  loading.value = true
  try {
    const [tree, flat] = await Promise.all([
      departmentApi.list({ tree: true, include_inactive: true }),
      departmentApi.list({ tree: false, include_inactive: true }),
    ])
    deptTree.value = tree
    flatDepts.value = flat
  } finally {
    loading.value = false
  }
}

function openCreate(parentId: number | null) {
  editingId.value = null
  form.name = ''
  form.code = ''
  form.parent_id = parentId
  form.feishu_dept_id = ''
  form.description = ''
  form.sort_order = 0
  dialogVisible.value = true
}

function openEdit(dept: DepartmentItem) {
  editingId.value = dept.id
  form.name = dept.name
  form.code = dept.code
  form.parent_id = dept.parent_id
  form.feishu_dept_id = dept.feishu_dept_id || ''
  form.description = dept.description || ''
  form.sort_order = dept.sort_order
  dialogVisible.value = true
}

async function handleSubmit() {
  if (!form.name.trim() || !form.code.trim()) {
    ElMessage.warning('请填写部门名称和编码')
    return
  }
  submitting.value = true
  try {
    const payload = {
      name: form.name.trim(),
      code: form.code.trim(),
      parent_id: form.parent_id,
      feishu_dept_id: form.feishu_dept_id.trim() || null,
      description: form.description.trim() || null,
      sort_order: form.sort_order,
    }
    if (editingId.value) {
      await departmentApi.update(editingId.value, payload)
      ElMessage.success('部门已更新')
    } else {
      await departmentApi.create(payload)
      ElMessage.success('部门已创建')
    }
    dialogVisible.value = false
    await loadDepartments()
  } finally {
    submitting.value = false
  }
}

async function handleDelete(id: number) {
  await departmentApi.remove(id)
  ElMessage.success('部门已删除')
  await loadDepartments()
}

onMounted(loadDepartments)
</script>
