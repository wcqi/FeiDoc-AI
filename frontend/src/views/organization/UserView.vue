<template>
  <div class="page-card">
    <div class="page-toolbar">
      <div class="toolbar-filters">
        <el-input
          v-model="filters.keyword"
          placeholder="搜索用户名 / 姓名 / 飞书 open_id"
          clearable
          style="width: 250px"
          @keyup.enter="loadUsers"
        />
        <el-select
          v-model="filters.department_id"
          placeholder="按部门筛选"
          clearable
          style="width: 180px"
          @change="loadUsers"
        >
          <el-option v-for="d in departments" :key="d.id" :label="d.name" :value="d.id" />
        </el-select>
        <el-button @click="loadUsers">搜索</el-button>
      </div>

      <el-button type="primary" @click="openCreate">新建用户</el-button>
    </div>

    <el-table v-loading="loading" :data="users" stripe empty-text="暂无用户">
      <el-table-column prop="id" label="ID" width="70" />
      <el-table-column prop="username" label="用户名" width="130" />
      <el-table-column prop="full_name" label="姓名" width="120" />
      <el-table-column prop="role" label="角色" width="110">
        <template #default="{ row }">
          <el-tag size="small" :type="roleTag(row.role)">{{ roleLabel(row.role) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="所属部门" min-width="180">
        <template #default="{ row }">
          <el-space wrap :size="4">
            <el-tag v-for="dept in row.departments" :key="dept.id" size="small" effect="plain">
              {{ dept.name }}
            </el-tag>
            <span v-if="!row.departments.length" class="muted">未分配</span>
          </el-space>
        </template>
      </el-table-column>
      <el-table-column prop="feishu_open_id" label="飞书 Open ID" min-width="180" show-overflow-tooltip>
        <template #default="{ row }">
          <el-tag v-if="row.feishu_open_id" size="small" type="success" effect="plain">
            {{ row.feishu_open_id }}
          </el-tag>
          <span v-else class="muted">未绑定</span>
        </template>
      </el-table-column>
      <el-table-column prop="is_active" label="状态" width="80">
        <template #default="{ row }">
          <el-tag size="small" :type="row.is_active ? 'success' : 'danger'">
            {{ row.is_active ? '启用' : '禁用' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="140" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
          <el-popconfirm
            v-if="auth.isSuperAdmin && row.id !== auth.user?.id"
            title="确认删除该用户？"
            @confirm="handleDelete(row.id)"
          >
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
        @current-change="loadUsers"
      />
    </div>

    <el-dialog
      v-model="dialogVisible"
      :title="editingId ? '编辑用户与权限' : '新建用户'"
      width="520px"
      destroy-on-close
    >
      <el-form label-position="top">
        <el-form-item v-if="!editingId" label="登录用户名" required>
          <el-input v-model="form.username" autocomplete="off" placeholder="例如：zhangsan" />
        </el-form-item>
        <el-form-item :label="editingId ? '重置密码（留空则不修改）' : '初始密码（至少 6 位）'" :required="!editingId">
          <el-input v-model="form.password" type="password" show-password autocomplete="new-password" />
        </el-form-item>
        <el-form-item label="姓名">
          <el-input v-model="form.full_name" placeholder="展示姓名" />
        </el-form-item>
        <el-form-item label="邮箱">
          <el-input v-model="form.email" autocomplete="email" placeholder="user@company.com" />
        </el-form-item>
        <el-form-item label="系统角色">
          <el-select v-model="form.role" style="width: 100%">
            <el-option label="普通成员" value="member" />
            <el-option label="部门管理员" value="dept_admin" />
            <el-option v-if="auth.isSuperAdmin" label="超级管理员" value="super_admin" />
          </el-select>
        </el-form-item>
        <el-form-item label="所属部门（决定检索可见范围）">
          <el-select v-model="form.department_ids" multiple placeholder="可选择多个部门" style="width: 100%">
            <el-option v-for="d in departments" :key="d.id" :label="`${d.name} (${d.code})`" :value="d.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="飞书 Open ID（用于飞书机器人身份识别与权限隔离）">
          <el-input v-model="form.feishu_open_id" placeholder="例如：ou_xxxxxxxxxxxxxxxx" />
        </el-form-item>
        <el-form-item label="账号状态">
          <el-switch v-model="form.is_active" active-text="启用" inactive-text="禁用" />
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
import { departmentApi, userApi } from '@/api'
import { useAuthStore } from '@/stores/auth'
import type { DepartmentItem, UserItem } from '@/types'

const auth = useAuthStore()
const loading = ref(false)
const submitting = ref(false)
const users = ref<UserItem[]>([])
const departments = ref<DepartmentItem[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(15)

const filters = reactive({
  keyword: '',
  department_id: undefined as number | undefined,
})

const dialogVisible = ref(false)
const editingId = ref<number | null>(null)
const form = reactive({
  username: '',
  password: '',
  full_name: '',
  email: '',
  role: 'member',
  feishu_open_id: '',
  department_ids: [] as number[],
  is_active: true,
})

function roleLabel(role: string) {
  const map: Record<string, string> = {
    super_admin: '超级管理员',
    dept_admin: '部门管理员',
    member: '普通成员',
  }
  return map[role] || role
}

function roleTag(role: string) {
  if (role === 'super_admin') return 'danger'
  if (role === 'dept_admin') return 'warning'
  return 'info'
}

async function loadUsers() {
  loading.value = true
  try {
    const res = await userApi.list({
      page: page.value,
      page_size: pageSize.value,
      keyword: filters.keyword || undefined,
      department_id: filters.department_id,
    })
    users.value = res.items
    total.value = res.total
  } finally {
    loading.value = false
  }
}

function openCreate() {
  editingId.value = null
  form.username = ''
  form.password = ''
  form.full_name = ''
  form.email = ''
  form.role = 'member'
  form.feishu_open_id = ''
  form.department_ids = []
  form.is_active = true
  dialogVisible.value = true
}

function openEdit(u: UserItem) {
  editingId.value = u.id
  form.username = u.username
  form.password = ''
  form.full_name = u.full_name
  form.email = u.email || ''
  form.role = u.role
  form.feishu_open_id = u.feishu_open_id || ''
  form.department_ids = [...u.dept_ids]
  form.is_active = u.is_active
  dialogVisible.value = true
}

async function handleSubmit() {
  submitting.value = true
  try {
    if (editingId.value) {
      await userApi.update(editingId.value, {
        full_name: form.full_name.trim(),
        email: form.email.trim() || null,
        role: form.role,
        password: form.password.trim() || undefined,
        feishu_open_id: form.feishu_open_id.trim() || null,
        department_ids: form.department_ids,
        is_active: form.is_active,
      })
      ElMessage.success('用户信息已更新')
    } else {
      if (!form.username.trim() || form.password.length < 6) {
        ElMessage.warning('请填写用户名和至少 6 位初始密码')
        return
      }
      await userApi.create({
        username: form.username.trim(),
        password: form.password,
        full_name: form.full_name.trim(),
        email: form.email.trim() || null,
        role: form.role,
        feishu_open_id: form.feishu_open_id.trim() || null,
        department_ids: form.department_ids,
        is_active: form.is_active,
      })
      ElMessage.success('用户已创建')
    }
    dialogVisible.value = false
    await loadUsers()
  } finally {
    submitting.value = false
  }
}

async function handleDelete(id: number) {
  await userApi.remove(id)
  ElMessage.success('用户已删除')
  await loadUsers()
}

onMounted(async () => {
  departments.value = await departmentApi.list()
  await loadUsers()
})
</script>

<style scoped>
.pagination-wrap {
  margin-top: 16px;
  display: flex;
  justify-content: flex-end;
}

.muted {
  color: #9ca3af;
  font-size: 12px;
}
</style>
