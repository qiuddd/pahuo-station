export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function request<T>(method: string, url: string, body?: unknown): Promise<T> {
  const res = await fetch(url, {
    method,
    headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  })
  if (!res.ok) {
    let detail = `请求失败（${res.status}）`
    try {
      const data = await res.json()
      if (data?.detail) detail = String(data.detail)
    } catch {
      /* ignore parse error */
    }
    throw new ApiError(res.status, detail)
  }
  return res.json() as Promise<T>
}

async function upload<T>(url: string, file: File, fields?: Record<string, string>): Promise<T> {
  const form = new FormData()
  form.append('file', file)
  if (fields) for (const [k, v] of Object.entries(fields)) form.append(k, v)
  const res = await fetch(url, { method: 'POST', body: form })
  if (!res.ok) {
    let detail = `上传失败（${res.status}）`
    try {
      const data = await res.json()
      if (data?.detail) detail = String(data.detail)
    } catch {
      /* ignore */
    }
    throw new ApiError(res.status, detail)
  }
  return res.json() as Promise<T>
}

export const api = {
  get: <T,>(url: string) => request<T>('GET', url),
  post: <T,>(url: string, body?: unknown) => request<T>('POST', url, body ?? {}),
  put: <T,>(url: string, body?: unknown) => request<T>('PUT', url, body ?? {}),
  patch: <T,>(url: string, body?: unknown) => request<T>('PATCH', url, body ?? {}),
  del: <T,>(url: string) => request<T>('DELETE', url),
  upload,
}

export function qs(params: Record<string, string | number | boolean | undefined | null>): string {
  const search = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === '' || v === false) continue
    search.set(k, String(v))
  }
  const s = search.toString()
  return s ? `?${s}` : ''
}
