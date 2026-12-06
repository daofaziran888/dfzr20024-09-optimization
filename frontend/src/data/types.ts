/** 工作台的记录、分页结果与操作回执。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  hold?: { action: string; source: string; match_field: string; source_status: string; message: string } | null
  metrics: string[]
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
  entry?: EntryRow | null
  duplicated?: boolean
  available?: boolean
  conflicted?: boolean
  conflicts?: Occupancy[]
}

/** 同册占用：预约窗口、实际借出、工序占用。 */
export type Occupancy = {
  类型: '调阅' | '工序' | string
  id: number
  古籍编号: string
  占用开始: string
  占用结束: string
  实际: boolean
  状态: string
  经办人: string
  说明: string
  来源: string
  申请键: string
  预约编号: string
  回执编号: string
  受理状态: string
  说明文字?: string
  冲突?: boolean
  核对说明?: string
}

export type Receipt = {
  回执编号: string
  申请键: string
  古籍编号: string
  调阅人: string
  调阅目的: string
  窗口开始: string
  窗口结束: string
  申请期间: string
  受理状态: string
  实际借出: boolean
  确认实际借出: boolean
  工序安排: Occupancy[]
  原占用: Occupancy[]
  冲突: Occupancy[]
  可办理: boolean
  核对: ScheduleCheck
}

export type ScheduleCheck = {
  ok?: boolean
  古籍编号?: string
  预约窗口?: {
    开始: string
    结束: string
    日期: string
    时段: string
    显示: string
  }
  available: boolean
  可办理?: boolean
  冲突: Occupancy[]
  占用: Occupancy[]
  忽略的已撤回预约?: Occupancy[]
  free_windows: { 开始: string; 结束: string }[]
  工序?: Occupancy[]
  实际借出情况?: Occupancy[]
  message: string
  回执?: Receipt | null
}

export type WindowReservationResult = {
  ok: boolean
  message: string
  duplicated?: boolean
  entry?: EntryRow
  receipt?: Receipt
  回执?: Receipt
  occupancies?: Occupancy[]
}

export type TimelineRow = {
  id: number
  古籍编号: string
  调阅人?: string
  修复师?: string
  调阅目的?: string
  损坏描述?: string
  借出日期?: string
  预计归还?: string
  开始时间?: string
  结束时间?: string
  窗口?: string
  占用开始?: string
  占用结束?: string
  占用?: string
  状态?: string
  记录状态?: string
  当前进度?: string
  实际借出?: boolean
  已借出?: boolean
  在库?: boolean
  实际开工?: boolean
  实际开工时间?: string
  在库可开工?: boolean
  预约编号?: string
  回执编号?: string
  回执?: Receipt | null
  关联回执?: string
  [field: string]: unknown
}

export type ConflictBoardItem = {
  古籍编号: string
  调阅单: {
    id: number
    调阅人: string
    占用开始: string
    占用结束: string
    实际借出: boolean
    状态: string
    回执编号: string
    说明文字: string
  }
  修复单: {
    id: number
    修复师: string
    占用开始: string
    占用结束: string
    实际开工: boolean
    状态: string
    说明文字: string
  }
  冲突说明: string
  处理建议: string
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}
