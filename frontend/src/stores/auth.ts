import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { authApi } from '@/api'
import { clearStoredToken, getStoredToken, setStoredToken } from '@/api/request'
import type { LoginPayload, UserMe } from '@/types'

export const useAuthStore = defineStore('auth', () => {
  const token = ref<string>(getStoredToken())
  const user = ref<UserMe | null>(null)
  const initialized = ref(false)

  const isAuthenticated = computed(() => Boolean(token.value))
  const isAdmin = computed(
    () => user.value?.role === 'super_admin' || user.value?.role === 'dept_admin',
  )
  const isSuperAdmin = computed(() => user.value?.role === 'super_admin')

  async function login(payload: LoginPayload): Promise<void> {
    const res = await authApi.login(payload)
    token.value = res.access_token
    user.value = res.user
    initialized.value = true
    setStoredToken(res.access_token)
  }

  async function fetchMe(): Promise<UserMe | null> {
    if (!token.value) {
      user.value = null
      initialized.value = true
      return null
    }
    try {
      user.value = await authApi.me()
    } catch {
      logout()
    } finally {
      initialized.value = true
    }
    return user.value
  }

  function logout(): void {
    token.value = ''
    user.value = null
    clearStoredToken()
  }

  return {
    token,
    user,
    initialized,
    isAuthenticated,
    isAdmin,
    isSuperAdmin,
    login,
    fetchMe,
    logout,
  }
})
