<template>
  <section class="timeline-panel" data-testid="lend-timeline-panel">
    <header class="panel-head">
      <h3>调阅时间线</h3>
      <p class="panel-hint">按古籍与申请期间定位可约窗口；按借出时间降序排列，边界相接且无交叠的申请会同时显示。</p>
    </header>

    <form class="filter-bar" @submit.prevent="queryTimeline">
      <label class="filter-item">
        <span>古籍编号</span>
        <input v-model="filters['古籍编号']" data-testid="lend-filter-book" placeholder="如 BK-0001" />
      </label>
      <label class="filter-item">
        <span>申请期间（开始）</span>
        <input v-model="filters['开始']" data-testid="lend-filter-start" placeholder="2026-12-06 09:00" />
      </label>
      <label class="filter-item">
        <span>申请期间（结束）</span>
        <input v-model="filters['结束']" data-testid="lend-filter-end" placeholder="2026-12-06 11:00" />
      </label>
      <button class="btn" data-testid="lend-query" type="submit">查询</button>
      <button class="btn ghost" type="button" data-testid="lend-locate-windows" @click="locateWindows">
        定位可约窗口
      </button>
      <button class="btn ghost" type="button" @click="reset">重置</button>
    </form>

    <article v-if="located" class="check-result" data-testid="lend-located-windows">
      <p>
        {{ located['古籍编号'] }} · {{ located['预约窗口']?.['显示'] || '申请期间' }}：
        {{ located.available ? '有可约空档' : '该期间已被占用' }}
      </p>
      <p v-if="located.free_windows?.length" class="free-windows">
        可约空档：
        <span v-for="w in located.free_windows" :key="w.开始" class="tag">{{ w.开始 }}~{{ w.结束 }}</span>
      </p>
      <ul v-if="located.冲突?.length" class="conflict-list">
        <li v-for="item in located.冲突" :key="`${item.类型}-${item.id}`">{{ item.说明文字 }}</li>
      </ul>
    </article>

    <p v-if="!timeline.length" class="empty-state" data-testid="lend-timeline-empty">该条件下没有调阅记录。</p>
    <div v-else class="timeline-wrap" data-testid="lend-timeline">
      <div
        v-for="row in timeline"
        :key="String(row.id)"
        class="timeline-row"
        :data-testid="`lend-timeline-row-${row.id}`"
        :data-selected="selected?.id === row.id"
      >
        <div class="timeline-label">
          <strong>{{ row['古籍编号'] }}</strong>
          <span class="timeline-sub">{{ row['调阅人'] }}</span>
        </div>
        <div class="timeline-track">
          <button
            class="timeline-bar"
            :class="barClass(row)"
            type="button"
            :title="row['窗口'] || ''"
            @click="selectRow(row)"
          >
            {{ row['窗口'] || '未定窗口' }} · {{ borrowLabel(row) }}
          </button>
        </div>
        <div class="timeline-meta">
          <span>{{ row['记录状态'] || row['状态'] }}</span>
          <span v-if="row['回执编号']" class="tag">回执 {{ row['回执编号'] }}</span>
        </div>
      </div>
    </div>

    <p class="panel-hint">
      说明：预约受理后仅表示窗口已预留；只有确认实际借出后才显示为已借出，未办理的预约不会显示为已借出。
    </p>

    <article v-if="selected" class="window-card" data-testid="lend-window-card">
      <h4>选定区间：{{ selected['窗口'] || '未定' }}</h4>
      <p>
        {{ selected['古籍编号'] }} · {{ selected['调阅人'] }} ·
        <span data-testid="lend-selected-borrow-state">{{ borrowLabel(selected) }}</span>
        <template v-if="selected['回执编号']"> · 回执 <span data-testid="lend-selected-receipt">{{ selected['回执编号'] }}</span></template>
      </p>
      <div class="inline-actions">
        <button class="btn" type="button" data-testid="lend-check-window" @click="doCheck">核对窗口</button>
        <button
          v-if="!selected['实际借出']"
          class="btn"
          type="button"
          data-testid="lend-confirm-borrow"
          @click="confirmBorrow"
        >
          确认实际借出
        </button>
      </div>

      <div v-if="check" class="check-result" data-testid="lend-check-result">
        <p data-testid="lend-check-availability">
          {{ check.available ? '窗口可用，可继续核对' : '窗口存在冲突' }}：{{ check.message }}
        </p>
        <ul v-if="check.冲突?.length" class="conflict-list" data-testid="lend-check-conflicts">
          <li v-for="item in check.冲突" :key="`${item.类型}-${item.id}`">{{ item.说明文字 }}</li>
        </ul>
        <p v-if="check.free_windows?.length" class="free-windows">
          该册可约空档：
          <span v-for="w in check.free_windows" :key="w.开始" class="tag">{{ w.开始 }}~{{ w.结束 }}</span>
        </p>
        <div v-if="check.工序?.length" class="job-list" data-testid="lend-check-jobs">
          <p>影响办理的工序安排：</p>
          <ul>
            <li v-for="job in check.工序" :key="String(job.id)">
              {{ job.占用开始 }}~{{ job.占用结束 }} · {{ job.经办人 }}
              <span v-if="job.冲突" class="tag danger">与窗口冲突</span>
            </li>
          </ul>
        </div>
      </div>
    </article>

    <form class="reserve-form" @submit.prevent="submitReservation" data-testid="lend-reserve-form">
      <h4>从选定区间生成预约窗口回执</h4>
      <label class="filter-item">
        <span>古籍编号</span>
        <input v-model="reserveForm['古籍编号']" data-testid="lend-reserve-book" placeholder="如 BK-0001" />
      </label>
      <label class="filter-item">
        <span>调阅人</span>
        <input v-model="reserveForm['调阅人']" data-testid="lend-reserve-person" placeholder="申请人" />
      </label>
      <label class="filter-item">
        <span>调阅目的</span>
        <input v-model="reserveForm['调阅目的']" data-testid="lend-reserve-purpose" placeholder="调阅目的" />
      </label>
      <label class="filter-item">
        <span>开始</span>
        <input v-model="reserveForm['开始时间']" data-testid="lend-reserve-start" placeholder="2026-12-06 09:00" />
      </label>
      <label class="filter-item">
        <span>结束</span>
        <input v-model="reserveForm['结束时间']" data-testid="lend-reserve-end" placeholder="2026-12-06 11:00" />
      </label>
      <label class="filter-item">
        <span>申请编号（可选，用于重试幂等）</span>
        <input v-model="reserveForm['申请编号']" data-testid="lend-reserve-request" placeholder="REQ-001" />
      </label>
      <button class="btn primary" data-testid="lend-reserve-submit" type="submit" :disabled="reserving">
        {{ reserving ? '提交中…' : '提交预约窗口' }}
      </button>
    </form>

    <p v-if="message" class="error-text" data-testid="lend-timeline-message">{{ message }}</p>

    <article v-if="receipt" class="receipt-card" data-testid="lend-receipt">
      <h4>预约窗口回执 {{ receipt.回执编号 }}</h4>
      <dl>
        <dt>古籍编号</dt><dd>{{ receipt.古籍编号 }}</dd>
        <dt>申请期间</dt><dd>{{ receipt.申请期间 }}</dd>
        <dt>受理状态</dt><dd data-testid="lend-receipt-status">{{ receipt.受理状态 }}</dd>
        <dt>实际借出</dt><dd data-testid="lend-receipt-borrow">{{ receipt.实际借出 ? '已实际借出' : '尚未实际借出' }}</dd>
      </dl>
      <div v-if="receipt.工序安排?.length" data-testid="lend-receipt-jobs">
        <p>影响办理的工序安排：</p>
        <ul>
          <li v-for="job in receipt.工序安排" :key="String(job.id)">
            {{ job.占用开始 }}~{{ job.占用结束 }} · {{ job.经办人 }}
          </li>
        </ul>
      </div>
      <p v-if="receipt.冲突?.length" class="error-text" data-testid="lend-receipt-conflicts">
        该窗口与同册占用冲突：{{ receipt.核对?.message }}
      </p>
    </article>
  </section>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref, watch } from 'vue'

import {
  checkWindow,
  loadAvailableWindows,
  loadLendTimeline,
  reserveWindow,
  runAction,
} from '@/api/backend-service'
import type { Receipt, ScheduleCheck, TimelineRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const timeline = ref<TimelineRow[]>([])
const selected = ref<TimelineRow | null>(null)
const check = ref<ScheduleCheck | null>(null)
const located = ref<ScheduleCheck | null>(null)
const receipt = ref<Receipt | null>(null)
const message = ref('')
const reserving = ref(false)
const filters = reactive<Record<string, string>>({})
const reserveForm = reactive<Record<string, string>>({
  '古籍编号': '', '调阅人': '', '调阅目的': '',
  '开始时间': '', '结束时间': '', '申请编号': '',
})

function barClass(row: TimelineRow) {
  if (row['实际借出']) return 'status-运行中'
  if (row['记录状态'] === '已撤回') return 'status-失败'
  return 'status-待执行'
}

function borrowLabel(row: TimelineRow) {
  if (row['实际借出']) return '已借出'
  return '预约待办理'
}

function reset() {
  for (const key of Object.keys(filters)) filters[key] = ''
  selected.value = null
  check.value = null
  located.value = null
  receipt.value = null
  message.value = ''
  void queryTimeline()
}

async function locateWindows() {
  const book = (filters['古籍编号'] || '').trim()
  if (!book) {
    message.value = '请先填写古籍编号'
    return
  }
  message.value = ''
  try {
    const query: Record<string, string> = {}
    if (filters['开始']) query['开始'] = filters['开始']
    if (filters['结束']) query['结束'] = filters['结束']
    located.value = await loadAvailableWindows(book, query)
  } catch (error) {
    message.value = error instanceof Error ? error.message : '可约窗口定位失败'
  }
}

async function queryTimeline() {
  message.value = ''
  try {
    const query = Object.fromEntries(
      Object.entries(filters).filter(([, value]) => value.trim()),
    )
    timeline.value = await loadLendTimeline(query)
    if (selected.value) {
      selected.value = timeline.value.find((row) => row.id === selected.value?.id) ?? null
    }
  } catch (error) {
    message.value = error instanceof Error ? error.message : '调阅时间线读取失败'
  }
}

function selectRow(row: TimelineRow) {
  selected.value = row
  check.value = null
  reserveForm['古籍编号'] = String(row['古籍编号'] || '')
  reserveForm['调阅人'] = String(row['调阅人'] || '')
  reserveForm['调阅目的'] = String(row['调阅目的'] || '')
  reserveForm['开始时间'] = String(row['开始时间'] || '')
  reserveForm['结束时间'] = String(row['结束时间'] || '')
}

async function doCheck() {
  if (!selected.value) return
  message.value = ''
  try {
    check.value = await checkWindow({
      '古籍编号': String(selected.value['古籍编号']),
      '开始': String(selected.value['开始时间'] || ''),
      '结束': String(selected.value['结束时间'] || ''),
    })
  } catch (error) {
    message.value = error instanceof Error ? error.message : '窗口核对失败'
  }
}

async function confirmBorrow() {
  if (!selected.value) return
  message.value = ''
  try {
    const result = await runAction(
      'lend', Number(selected.value.id), '确认实际借出',
    )
    message.value = result.message
    await queryTimeline()
    if (result.ok) {
      selected.value = timeline.value.find((row) => row.id === Number(selected.value?.id)) ?? selected.value
    }
  } catch (error) {
    message.value = error instanceof Error ? error.message : '确认实际借出失败'
  }
}

async function submitReservation() {
  reserving.value = true
  message.value = ''
  try {
    const result = await reserveWindow({ ...reserveForm })
    message.value = result.message
    if (result.receipt) receipt.value = result.receipt
    await queryTimeline()
  } catch (error) {
    message.value = error instanceof Error ? error.message : '提交预约窗口失败'
  } finally {
    reserving.value = false
  }
}

watch(
  () => props.moduleKey,
  () => {
    void queryTimeline()
  },
)

onMounted(queryTimeline)
</script>
