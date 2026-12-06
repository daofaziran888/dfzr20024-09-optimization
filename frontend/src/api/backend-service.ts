import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type {
  ActionResult,
  ConflictBoardItem,
  EntryRow,
  OverviewResult,
  PageResult,
  Receipt,
  ScheduleCheck,
  TimelineRow,
  WindowReservationResult,
} from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters)
  query.set('size', '200')
  const items: EntryRow[] = []
  for (let page = 1; ; page++) {
    query.set('page', String(page))
    const response = await request(`/api/${key}?${query}`)
    if (!response.ok) throw new Error('业务数据读取失败')
    const result: PageResult = await response.json()
    items.push(...result.items)
    if (!result.items.length || items.length >= result.total) {
      return { ...result, items, total: items.length }
    }
  }
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
  values: Record<string, string> = {},
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action, values }),
  })
  return await response.json()
}

export async function loadLendTimeline(
  filters: Record<string, string> = {},
): Promise<TimelineRow[]> {
  const query = new URLSearchParams(filters)
  const response = await request(`/api/timeline/lend?${query}`)
  if (!response.ok) throw new Error('调阅时间线读取失败')
  return await response.json()
}

export async function loadRestoreTimeline(
  filters: Record<string, string> = {},
): Promise<TimelineRow[]> {
  const query = new URLSearchParams(filters)
  const response = await request(`/api/timeline/restore?${query}`)
  if (!response.ok) throw new Error('修复工序时间线读取失败')
  return await response.json()
}

export async function loadAvailableWindows(
  bookId: string,
  values: Record<string, string>,
): Promise<ScheduleCheck> {
  const query = new URLSearchParams(values)
  const response = await request(
    `/api/timeline/lend/books/${encodeURIComponent(bookId)}/available?${query}`,
  )
  if (!response.ok) throw new Error('可约窗口定位失败')
  return await response.json()
}

export async function checkWindow(
  values: Record<string, string>,
): Promise<ScheduleCheck> {
  const query = new URLSearchParams(values)
  const response = await request(`/api/lend/windows/check?${query}`)
  if (!response.ok) throw new Error('窗口核对失败')
  return await response.json()
}

export async function reserveWindow(
  values: Record<string, string>,
): Promise<WindowReservationResult> {
  const response = await request('/api/lend/windows', {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function loadReceipt(receiptId: string): Promise<Receipt | null> {
  const response = await request(`/api/lend/windows/${encodeURIComponent(receiptId)}`)
  if (!response.ok) return null
  const payload = await response.json()
  return payload.ok ? payload.receipt : null
}

export async function checkOccupancy(
  values: Record<string, string>,
): Promise<ScheduleCheck> {
  const query = new URLSearchParams(values)
  const response = await request(`/api/restore/occupancy?${query}`)
  if (!response.ok) throw new Error('工序占用核对失败')
  return await response.json()
}

export async function startWork(
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request('/api/restore/start', {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function extendSchedule(
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request('/api/restore/extend', {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function loadConflicts(): Promise<ConflictBoardItem[]> {
  const response = await request('/api/conflicts')
  if (!response.ok) throw new Error('冲突待办读取失败')
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}
