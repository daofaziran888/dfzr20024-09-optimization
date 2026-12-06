<template>
  <section class="timeline-panel" data-testid="restore-timeline-panel">
    <header class="panel-head">
      <h3>工序时间线</h3>
      <p class="panel-hint">在工序列表对照原占用，再确认能否开始办理；延期与同册已受理的调阅预约冲突时会保留双方原申请与原回执。</p>
    </header>

    <form class="filter-bar" @submit.prevent="queryTimeline">
      <label class="filter-item">
        <span>古籍编号</span>
        <input v-model="filters['古籍编号']" data-testid="restore-filter-book" placeholder="如 BK-0001" />
      </label>
      <label class="filter-item">
        <span>修复师</span>
        <input v-model="filters['修复师']" data-testid="restore-filter-repairer" placeholder="如 张师傅" />
      </label>
      <button class="btn" data-testid="restore-query" type="submit">查询</button>
      <button class="btn ghost" type="button" @click="reset">重置</button>
    </form>

    <p v-if="!timeline.length" class="empty-state" data-testid="restore-timeline-empty">该条件下没有工序记录。</p>
    <div v-else class="timeline-wrap" data-testid="restore-timeline">
      <div
        v-for="row in timeline"
        :key="String(row.id)"
        class="timeline-row"
        :data-testid="`restore-timeline-row-${row.id}`"
      >
        <div class="timeline-label">
          <strong>{{ row['古籍编号'] }}</strong>
          <span class="timeline-sub">{{ row['修复师'] }}</span>
        </div>
        <div class="timeline-track">
          <button
            class="timeline-bar"
            :class="barClass(row)"
            type="button"
            :title="row['占用'] || ''"
            @click="selectRow(row)"
          >
            {{ row['占用'] || '未定排期' }} · {{ workLabel(row) }}
          </button>
        </div>
        <div class="timeline-meta">
          <span>{{ row['状态'] }}</span>
          <span v-if="row['关联回执']" class="tag">回执 {{ row['关联回执'] }}</span>
        </div>
      </div>
    </div>

    <article v-if="selected" class="window-card" data-testid="restore-window-card">
      <h4>选定工序：{{ selected['占用'] || '未定排期' }}</h4>
      <p>
        {{ selected['古籍编号'] }} · {{ selected['修复师'] }} ·
        <span data-testid="restore-selected-work-state">{{ workLabel(selected) }}</span>
      </p>
      <div class="inline-actions">
        <button class="btn" type="button" data-testid="restore-check-occupancy" @click="doCheck">对照原占用</button>
        <button
          v-if="!selected['实际开工']"
          class="btn"
          type="button"
          data-testid="restore-start-work"
          @click="confirmStart"
        >
          确认实际开工
        </button>
      </div>

      <div v-if="check" class="check-result" data-testid="restore-check-result">
        <p data-testid="restore-check-availability">
          {{ check.available ? '占用量可用，可继续核对' : '原占用存在冲突' }}：{{ check.message }}
        </p>
        <ul v-if="check.冲突?.length" class="conflict-list" data-testid="restore-check-conflicts">
          <li v-for="item in check.冲突" :key="`${item.类型}-${item.id}`">{{ item.说明文字 }}</li>
        </ul>
        <p v-if="check.实际借出情况?.length" class="error-text" data-testid="restore-check-borrowed">
          该册已实际借出，不能显示已在库开工：
          <span v-for="item in check.实际借出情况" :key="String(item.id)">{{ item.占用开始 }}~{{ item.占用结束 }}</span>
        </p>
      </div>
    </article>

    <form class="reserve-form" @submit.prevent="submitExtend" data-testid="restore-extend-form">
      <h4>提交延长工序安排</h4>
      <label class="filter-item">
        <span>修复单编号</span>
        <input v-model="extendForm['修复单id']" data-testid="restore-extend-id" placeholder="如 4" />
      </label>
      <label class="filter-item">
        <span>延长后的结束时间</span>
        <input v-model="extendForm['占用结束']" data-testid="restore-extend-end" placeholder="2026-12-06 10:00" />
      </label>
      <label class="filter-item">
        <span>关联回执编号（可选）</span>
        <input v-model="extendForm['回执编号']" data-testid="restore-extend-receipt" placeholder="RV-0001" />
      </label>
      <button class="btn primary" data-testid="restore-extend-submit" type="submit" :disabled="extending">
        {{ extending ? '提交中…' : '提交延长安排' }}
      </button>
    </form>

    <p v-if="message" class="error-text" data-testid="restore-timeline-message">{{ message }}</p>

    <article v-if="conflictBoard.length" class="receipt-card" data-testid="conflict-board">
      <h4>同册待办冲突（按原回执核对，不能仅删除其中原申请）</h4>
      <ul>
        <li v-for="item in conflictBoard" :key="`${item.古籍编号}-${item.调阅单.id}-${item.修复单.id}`">
          {{ item.古籍编号 }}：{{ item.冲突说明 }}。
          <span class="tag">调阅单 {{ item.调阅单.id }}</span>
          <span class="tag">修复单 {{ item.修复单.id }}</span>
          {{ item.处理建议 }}
        </li>
      </ul>
    </article>
  </section>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref, watch } from 'vue'

import {
  checkOccupancy,
  extendSchedule,
  loadConflicts,
  loadRestoreTimeline,
  runAction,
} from '@/api/backend-service'
import type { ConflictBoardItem, ScheduleCheck, TimelineRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const timeline = ref<TimelineRow[]>([])
const selected = ref<TimelineRow | null>(null)
const check = ref<ScheduleCheck | null>(null)
const conflictBoard = ref<ConflictBoardItem[]>([])
const message = ref('')
const extending = ref(false)
const filters = reactive<Record<string, string>>({})
const extendForm = reactive<Record<string, string>>({
  '修复单id': '', '占用结束': '', '回执编号': '',
})

function barClass(row: TimelineRow) {
  if (row['实际开工']) return 'status-运行中'
  if (row['状态'] === '已撤回') return 'status-失败'
  return 'status-待执行'
}

function workLabel(row: TimelineRow) {
  if (row['实际开工']) return '已实际开工'
  return '待实际开工'
}

function reset() {
  for (const key of Object.keys(filters)) filters[key] = ''
  selected.value = null
  check.value = null
  message.value = ''
  void queryTimeline()
}

async function queryTimeline() {
  message.value = ''
  try {
    const query = Object.fromEntries(
      Object.entries(filters).filter(([, value]) => value.trim()),
    )
    timeline.value = await loadRestoreTimeline(query)
    conflictBoard.value = await loadConflicts()
    if (selected.value) {
      selected.value = timeline.value.find((row) => row.id === selected.value?.id) ?? null
    }
  } catch (error) {
    message.value = error instanceof Error ? error.message : '修复工序时间线读取失败'
  }
}

function selectRow(row: TimelineRow) {
  selected.value = row
  check.value = null
  extendForm['修复单id'] = String(row.id)
  extendForm['回执编号'] = String(row['关联回执'] || '')
}

async function doCheck() {
  if (!selected.value) return
  message.value = ''
  try {
    check.value = await checkOccupancy({
      '古籍编号': String(selected.value['古籍编号']),
      '开始': String(selected.value['占用开始'] || ''),
      '结束': String(selected.value['占用结束'] || ''),
      '修复单id': String(selected.value.id),
    })
  } catch (error) {
    message.value = error instanceof Error ? error.message : '工序占用核对失败'
  }
}

async function confirmStart() {
  if (!selected.value) return
  message.value = ''
  try {
    const result = await runAction(
      'restore', Number(selected.value.id), '确认实际开工',
    )
    message.value = result.message
    await queryTimeline()
  } catch (error) {
    message.value = error instanceof Error ? error.message : '确认实际开工失败'
  }
}

async function submitExtend() {
  extending.value = true
  message.value = ''
  try {
    const result = await extendSchedule({ ...extendForm })
    message.value = result.message
    await queryTimeline()
  } catch (error) {
    message.value = error instanceof Error ? error.message : '提交延长安排失败'
  } finally {
    extending.value = false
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
