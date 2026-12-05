// API 前缀按页面所在路径推导，服务挂在 /music/ 等子路径下时也能正确调用。
const path = window.location.pathname
const prefix = path.endsWith('/') ? path : path.slice(0, path.lastIndexOf('/') + 1)

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(prefix + path.replace(/^\//, ''), {
    ...init,
    headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) },
  })
  const text = await response.text()
  let data: any = null
  try {
    data = text ? JSON.parse(text) : null
  } catch {
    data = { error: text }
  }
  if (!response.ok) {
    throw new Error(data?.error || data?.detail || `请求失败（HTTP ${response.status}）`)
  }
  return data as T
}
