<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { api } from './api'
import type { Library, Playlist, PlaylistSummary, Task, Track } from './types'

type Tab = 'search' | 'playlist' | 'tasks' | 'library'

const tab = ref<Tab>('search')
const error = ref('')
const notice = ref('')

// ---- 搜索 ----
const keyword = ref('')
const searching = ref(false)
const results = ref<Track[]>([])

// ---- 歌单 ----
const playlistInput = ref('')
const playlistLoading = ref(false)
const playlist = ref<Playlist | null>(null)
const selected = ref<Set<string>>(new Set())
const userId = ref('')
const userPlaylists = ref<PlaylistSummary[]>([])
const userLoading = ref(false)

// ---- 任务 ----
const tasks = ref<Task[]>([])
const activeTask = ref<Task | null>(null)
let timer: number | undefined

// ---- 曲库状态 ----
const library = ref<Library | null>(null)
const libraryLoading = ref(false)
const libraryError = ref('')
const showFormatTable = ref(false)

const STATUS_LABEL: Record<string, string> = {
  saved: '已保存',
  existing: '曲库已有',
  matched: '已匹配',
  not_found: '未找到',
  needs_review: '待确认',
  search_failed: '搜索失败',
  download_failed: '下载失败',
  upload_failed: '上传失败',
  paused_auth: '授权暂停',
  pending: '等待中',
}

// 任务页过滤：状态维度
type TaskFilter = 'all' | 'running' | 'done' | 'todo' | 'failed'
const TASK_FILTERS: { key: TaskFilter; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'running', label: '进行中' },
  { key: 'todo', label: '未完成' },
  { key: 'done', label: '已完成' },
  { key: 'failed', label: '失败' },
]

const configured = ref(true)

function flash(message: string) {
  notice.value = message
  setTimeout(() => {
    if (notice.value === message) notice.value = ''
  }, 4000)
}

function fail(e: unknown) {
  error.value = e instanceof Error ? e.message : String(e)
  setTimeout(() => {
    error.value = ''
  }, 6000)
}

async function doSearch() {
  if (!keyword.value.trim()) return
  searching.value = true
  error.value = ''
  try {
    const data = await api<{ tracks: Track[] }>('api/search?keyword=' + encodeURIComponent(keyword.value))
    results.value = data.tracks
    if (!data.tracks.length) flash('没有搜到匹配的歌曲')
  } catch (e) {
    fail(e)
  } finally {
    searching.value = false
  }
}

async function loadPlaylist() {
  if (!playlistInput.value.trim()) return
  playlistLoading.value = true
  error.value = ''
  selected.value = new Set()
  try {
    playlist.value = await api<Playlist>('api/playlist?playlist=' + encodeURIComponent(playlistInput.value))
  } catch (e) {
    fail(e)
    playlist.value = null
  } finally {
    playlistLoading.value = false
  }
}

async function loadUserPlaylists() {
  if (!userId.value.trim()) return
  userLoading.value = true
  error.value = ''
  try {
    const data = await api<{ playlists: PlaylistSummary[] }>('api/userlist?user_id=' + encodeURIComponent(userId.value))
    userPlaylists.value = data.playlists
    if (!data.playlists.length) flash('该用户没有可读取的歌单')
  } catch (e) {
    fail(e)
  } finally {
    userLoading.value = false
  }
}

function openPlaylist(id: string) {
  playlistInput.value = id
  tab.value = 'playlist'
  loadPlaylist()
}

function toggle(id: string) {
  const next = new Set(selected.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  selected.value = next
}

function toggleAll() {
  if (!playlist.value) return
  selected.value = selected.value.size === playlist.value.tracks.length
    ? new Set()
    : new Set(playlist.value.tracks.map((t) => t.id))
}

async function downloadTrack(track: Track) {
  try {
    const data = await api<{ id: string }>('api/download/track', {
      method: 'POST',
      body: JSON.stringify({ track }),
    })
    flash(`已加入下载队列：${data.id.slice(0, 8)}`)
    tab.value = 'tasks'
    await refreshTasks()
  } catch (e) {
    fail(e)
  }
}

async function downloadSelected() {
  if (!playlist.value || !selected.value.size) return
  error.value = ''
  try {
    // 勾选的多首合成一个任务：任务列表不被刷屏，曲库只生成一份歌单。
    const tracks = playlist.value.tracks.filter((t) => selected.value.has(t.id))
    const data = await api<{ id: string }>('api/download/tracks', {
      method: 'POST',
      body: JSON.stringify({ tracks, name: playlist.value.name }),
    })
    flash(`已加入 ${selected.value.size} 首到下载队列：${data.id.slice(0, 8)}`)
    tab.value = 'tasks'
    await refreshTasks()
  } catch (e) {
    fail(e)
  }
}

async function downloadWholePlaylist() {
  if (!playlist.value) return
  error.value = ''
  try {
    const data = await api<{ id: string }>('api/download/playlist', {
      method: 'POST',
      body: JSON.stringify({ playlist: playlist.value.id }),
    })
    flash(`整单已加入下载队列：${data.id.slice(0, 8)}`)
    tab.value = 'tasks'
    await refreshTasks()
  } catch (e) {
    fail(e)
  }
}

async function refreshTasks() {
  try {
    const data = await api<{ tasks: Task[] }>('api/tasks')
    tasks.value = data.tasks
    if (activeTask.value) {
      const found = data.tasks.find((t) => t.id === activeTask.value!.id)
      if (found) activeTask.value = found
    }
  } catch (e) {
    fail(e)
  }
}

// 自动刷新后，若当前页码因过滤/总数变化而越界，回到最后一页。
watch([() => filteredTasks.value.length, () => totalTaskPages.value], () => {
  if (taskPage.value > totalTaskPages.value) {
    taskPage.value = Math.max(1, totalTaskPages.value)
  }
})

async function openTask(id: string) {
  try {
    activeTask.value = await api<Task>('api/tasks/' + id)
  } catch (e) {
    fail(e)
  }
}

async function loadLibrary() {
  libraryLoading.value = true
  libraryError.value = ''
  try {
    library.value = await api<Library>('api/library')
  } catch (e) {
    libraryError.value = e instanceof Error ? e.message : String(e)
  } finally {
    libraryLoading.value = false
  }
}

// 曲库状态只读，进入页面时取一次即可；曲库变动由下载任务反映。
const taskFilter = ref<TaskFilter>('all')
const taskPage = ref(1)
const PAGE_SIZE = 20

function isTerminal(status: string) {
  return status === 'saved' || status === 'existing' || status === 'not_found' ||
         status === 'search_failed' || status === 'download_failed' || status === 'upload_failed'
}

function taskFailed(task: Task) {
  return Object.keys(task.states).some(s => s === 'download_failed' || s === 'upload_failed' || s === 'search_failed')
}

const filteredTasks = computed(() => {
  return tasks.value.filter((t) => {
    switch (taskFilter.value) {
      case 'running': return t.running
      case 'done': return !t.running && Object.keys(t.states).every(s => isTerminal(s))
      case 'todo': return !t.running && !Object.keys(t.states).every(s => isTerminal(s))
      case 'failed': return taskFailed(t)
      case 'all':
      default: return true
    }
  })
})

const pagedTasks = computed(() => {
  const start = (taskPage.value - 1) * PAGE_SIZE
  return filteredTasks.value.slice(start, start + PAGE_SIZE)
})

const totalTaskPages = computed(() => Math.max(1, Math.ceil(filteredTasks.value.length / PAGE_SIZE)))

const selectedCount = computed(() => selected.value.size)

// 格式分布条形图的宽度比例：最大的一项占满，其余按比例。
const formatBars = computed(() => {
  const list = library.value?.formats ?? []
  const max = Math.max(1, ...list.map((f) => f.count))
  return list.map((f) => ({ ...f, percent: (f.count / max) * 100 }))
})

// 音质分档：后端已按码率归档，这里只负责画条形。
const qualityBars = computed(() => {
  const list = library.value?.quality ?? []
  const max = Math.max(1, ...list.map((q) => q.count))
  return list.map((q, i) => ({ ...q, percent: (q.count / max) * 100, step: i }))
})

function formatTime(seconds?: number) {
  if (!seconds) return ''
  const d = new Date(seconds * 1000)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

function formatSize(bytes?: number) {
  if (!bytes) return ''
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

onMounted(async () => {
  try {
    const health = await api<{ configured: boolean }>('api/health')
    configured.value = health.configured
  } catch {
    configured.value = false
  }
  await refreshTasks()
  await loadLibrary()
  timer = window.setInterval(refreshTasks, 5000)
})

onUnmounted(() => {
  if (timer) window.clearInterval(timer)
})
</script>

<template>
  <div class="page">
    <header>
      <h1>music-bridge</h1>
      <p class="sub">GD 音乐台 · 网易云歌单 · 下载到本地曲库</p>
    </header>

    <nav>
      <button :class="{ active: tab === 'search' }" @click="tab = 'search'">搜索歌曲</button>
      <button :class="{ active: tab === 'playlist' }" @click="tab = 'playlist'">歌单</button>
      <button :class="{ active: tab === 'tasks' }" @click="tab = 'tasks'">
        任务<span v-if="tasks.length"> ({{ tasks.length }})</span>
      </button>
      <button :class="{ active: tab === 'library' }" @click="tab = 'library'; loadLibrary()">曲库</button>
    </nav>

    <p v-if="!configured" class="banner warn">
      尚未配置曲库目录，下载不可用。容器部署请设置 MUSIC_BRIDGE_LIBRARY_ROOT；
      手动部署请先执行 <code>music-bridge configure --storage local --library-root ...</code>
    </p>
    <p v-if="error" class="banner error">{{ error }}</p>
    <p v-if="notice" class="banner ok">{{ notice }}</p>

    <!-- 搜索 -->
    <section v-if="tab === 'search'">
      <form class="row" @submit.prevent="doSearch">
        <input v-model="keyword" placeholder="歌名 / 歌手 / 专辑关键词" />
        <button type="submit" :disabled="searching">{{ searching ? '搜索中…' : '搜索' }}</button>
      </form>

      <ul v-if="results.length" class="list">
        <li v-for="t in results" :key="t.source + t.id">
          <div class="meta">
            <span class="name">{{ t.name }}</span>
            <span class="artist">{{ t.artist.join(' / ') }}</span>
            <span class="album">{{ t.album }}</span>
            <span class="badge">{{ t.source }}</span>
          </div>
          <button @click="downloadTrack(t)">下载</button>
        </li>
      </ul>
      <p v-else-if="!searching" class="hint">输入关键词开始搜索。</p>
    </section>

    <!-- 歌单 -->
    <section v-if="tab === 'playlist'">
      <form class="row" @submit.prevent="loadPlaylist">
        <input v-model="playlistInput" placeholder="网易云歌单 ID 或分享链接" />
        <button type="submit" :disabled="playlistLoading">{{ playlistLoading ? '读取中…' : '读取歌单' }}</button>
      </form>

      <form class="row" @submit.prevent="loadUserPlaylists">
        <input v-model="userId" placeholder="网易云用户 ID（读取其全部歌单）" />
        <button type="submit" :disabled="userLoading">{{ userLoading ? '读取中…' : '读取我的歌单' }}</button>
      </form>

      <ul v-if="userPlaylists.length" class="list compact">
        <li v-for="p in userPlaylists" :key="p.id">
          <div class="meta">
            <span class="name">{{ p.name }}</span>
            <span class="artist">{{ p.count }} 首</span>
          </div>
          <button @click="openPlaylist(p.id)">打开</button>
        </li>
      </ul>

      <div v-if="playlist" class="playlist">
        <div class="playlist-head">
          <h2>{{ playlist.name }}</h2>
          <span class="artist">{{ playlist.count }} 首</span>
        </div>
        <div class="row actions">
          <button @click="toggleAll">
            {{ selectedCount === playlist.tracks.length ? '取消全选' : '全选' }}
          </button>
          <button :disabled="!selectedCount" @click="downloadSelected">
            下载选中（{{ selectedCount }}）
          </button>
          <button @click="downloadWholePlaylist">下载整单</button>
        </div>
        <ul class="list">
          <li v-for="t in playlist.tracks" :key="t.id" :class="{ picked: selected.has(t.id) }" @click="toggle(t.id)">
            <input type="checkbox" :checked="selected.has(t.id)" @click.stop="toggle(t.id)" />
            <div class="meta">
              <span class="name">{{ t.name }}</span>
              <span class="artist">{{ t.artist.join(' / ') }}</span>
              <span class="album">{{ t.album }}</span>
            </div>
          </li>
        </ul>
      </div>
    </section>

    <!-- 任务 -->
    <section v-if="tab === 'tasks'">
      <div class="row actions">
        <button
          v-for="f in TASK_FILTERS"
          :key="f.key"
          :class="{ active: taskFilter === f.key }"
          @click="taskFilter = f.key; taskPage = 1"
        >
          {{ f.label }}
          <span v-if="f.key === 'all' && tasks.length" class="badge">{{ tasks.length }}</span>
        </button>
      </div>

      <p v-if="!tasks.length" class="hint">还没有下载任务。</p>
      <p v-else-if="!filteredTasks.length" class="hint">当前筛选下没有任务。</p>
      <ul v-else class="list">
        <li v-for="t in pagedTasks" :key="t.id" @click="openTask(t.id)">
          <div class="meta">
            <span class="name">{{ t.name || t.id.slice(0, 8) }}</span>
            <span class="artist">{{ t.total }} 首</span>
            <span v-if="t.running" class="badge run">运行中</span>
            <span v-for="(count, status) in t.states" :key="status" class="badge">
              {{ STATUS_LABEL[status] || status }} {{ count }}
            </span>
          </div>
        </li>
      </ul>

      <nav v-if="totalTaskPages > 1" class="pagination">
        <button :disabled="taskPage <= 1" @click="taskPage--">上一页</button>
        <span class="page-info">{{ taskPage }} / {{ totalTaskPages }}</span>
        <button :disabled="taskPage >= totalTaskPages" @click="taskPage++">下一页</button>
      </nav>

      <div v-if="activeTask" class="playlist">
        <div class="playlist-head">
          <h2>{{ activeTask.name || activeTask.id.slice(0, 8) }}</h2>
          <button @click="activeTask = null">关闭</button>
        </div>
        <ul class="list">
          <li v-for="item in activeTask.items || []" :key="item.position">
            <div class="meta">
              <span class="name">{{ item.name }}</span>
              <span class="artist">{{ item.artists.join(' / ') }}</span>
              <span class="badge">{{ STATUS_LABEL[item.status] || item.status }}</span>
              <span v-if="item.path" class="path">{{ item.path }}</span>
              <span v-if="item.error" class="err">{{ item.error }}</span>
            </div>
          </li>
        </ul>
      </div>
    </section>

    <!-- 曲库 -->
    <section v-if="tab === 'library'" class="viz-root">
      <p v-if="libraryError" class="banner error">{{ libraryError }}</p>
      <p v-if="libraryLoading && !library" class="hint">正在读取曲库状态…</p>

      <template v-if="library">
        <!-- 关键指标：每个数字都是曲库规模的一个侧面 -->
        <div class="kpi-row">
          <div class="kpi">
            <span class="kpi-label">曲目</span>
            <span class="kpi-value">{{ library.tracks.toLocaleString() }}</span>
          </div>
          <div class="kpi">
            <span class="kpi-label">歌手</span>
            <span class="kpi-value">{{ library.artists.toLocaleString() }}</span>
          </div>
          <div class="kpi">
            <span class="kpi-label">专辑</span>
            <span class="kpi-value">{{ library.albums.toLocaleString() }}</span>
          </div>
          <div class="kpi">
            <span class="kpi-label">占用空间</span>
            <span class="kpi-value">{{ library.total_bytes_human }}</span>
          </div>
          <div class="kpi">
            <span class="kpi-label">总时长</span>
            <span class="kpi-value">{{ library.total_duration_human }}</span>
          </div>
          <div class="kpi">
            <span class="kpi-label">歌单</span>
            <span class="kpi-value">{{ library.playlists.toLocaleString() }}</span>
          </div>
        </div>

        <!-- 一致性核对：索引与磁盘对不上时要显眼 -->
        <div
          class="banner"
          :class="library.consistency.missing_count || library.consistency.unindexed_count ? 'warn' : 'ok'"
        >
          <template v-if="library.consistency.missing_count || library.consistency.unindexed_count">
            索引与磁盘不一致：索引 {{ library.consistency.indexed }} 首，磁盘
            {{ library.consistency.on_disk }} 个文件，缺失
            {{ library.consistency.missing_count }} 个，未入索引
            {{ library.consistency.unindexed_count }} 个。
          </template>
          <template v-else>
            索引与磁盘一致：{{ library.consistency.on_disk }} 个音频文件全部登记在册。
          </template>
          <span v-if="library.staging_files" class="err">
            暂存目录残留 {{ library.staging_files }} 个文件，说明有任务中途失败。
          </span>
        </div>

        <!-- 音频格式分布：单系列量值比较，用同一色相的长度表达 -->
        <figure class="chart">
          <figcaption>
            <h2>音频格式分布</h2>
            <p class="sub">按曲库中已登记曲目的实际编码统计，共 {{ library.tracks }} 首。</p>
          </figcaption>
          <div v-if="formatBars.length" class="bars">
            <div v-for="f in formatBars" :key="f.codec" class="bar-row">
              <span class="bar-label">{{ f.codec.toUpperCase() }}</span>
              <div class="bar-track">
                <div class="bar-fill" :style="{ width: f.percent + '%' }"></div>
              </div>
              <span class="bar-value">{{ f.count }}</span>
            </div>
          </div>
          <p v-else class="hint">曲库里还没有曲目。</p>
          <!-- 表格视图：图表的无障碍等价物 -->
          <details class="table-view">
            <summary @click="showFormatTable = !showFormatTable">
              {{ showFormatTable ? '收起数据表' : '查看数据表' }}
            </summary>
            <table>
              <thead>
                <tr><th>格式</th><th>曲目数</th></tr>
              </thead>
              <tbody>
                <tr v-for="f in library.formats" :key="f.codec">
                  <td>{{ f.codec.toUpperCase() }}</td>
                  <td>{{ f.count }}</td>
                </tr>
              </tbody>
            </table>
          </details>
        </figure>

        <!-- 音质分档：有序档位，用同一色相的深浅表示 -->
        <figure class="chart">
          <figcaption>
            <h2>音质分布</h2>
            <p class="sub">按上游返回的实际码率归档，缺失码率的曲目不计入。</p>
          </figcaption>
          <div v-if="qualityBars.length" class="bars">
            <div v-for="q in qualityBars" :key="q.label" class="bar-row">
              <span class="bar-label">{{ q.label }}</span>
              <div class="bar-track">
                <div
                  class="bar-fill"
                  :class="'q' + q.step"
                  :style="{ width: q.percent + '%' }"
                ></div>
              </div>
              <span class="bar-value">{{ q.count }}</span>
            </div>
          </div>
          <p v-else class="hint">曲库里还没有可统计码率的曲目。</p>
        </figure>

        <!-- 最近添加 -->
        <figure class="chart">
          <figcaption>
            <h2>最近添加</h2>
            <p class="sub">按入库时间倒序，最多显示 12 首。</p>
          </figcaption>
          <ul v-if="library.recent.length" class="list">
            <li v-for="r in library.recent" :key="r.path">
              <div class="meta">
                <span class="name">{{ r.name }}</span>
                <span class="artist">{{ (r.artists || []).join(' / ') }}</span>
                <span class="album">{{ r.album }}</span>
                <span class="badge">{{ r.codec }}</span>
                <span class="path">{{ formatTime(r.added_at) }} · {{ formatSize(r.size) }}</span>
              </div>
            </li>
          </ul>
          <p v-else class="hint">还没有记录到入库时间（升级前的曲目没有该字段）。</p>
        </figure>
      </template>
    </section>

    <footer>
      <p>
        音源来自 <a href="https://music.gdstudio.xyz" target="_blank" rel="noreferrer">GD音乐台</a>（CC BY-NC 4.0），
        仅供个人学习参考，请勿传播或商用。请仅保存你有权保存的资源。
      </p>
    </footer>
  </div>
</template>
