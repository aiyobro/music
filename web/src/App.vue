<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { api } from './api'
import type { Playlist, PlaylistSummary, Task, Track } from './types'

type Tab = 'search' | 'playlist' | 'tasks'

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
    // 逐首提交，后端按同一曲库写锁串行处理，避免并发写冲突。
    for (const track of playlist.value.tracks) {
      if (!selected.value.has(track.id)) continue
      await api<{ id: string }>('api/download/track', {
        method: 'POST',
        body: JSON.stringify({ track, name: playlist.value.name }),
      })
    }
    flash(`已加入 ${selected.value.size} 首到下载队列`)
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

async function openTask(id: string) {
  try {
    activeTask.value = await api<Task>('api/tasks/' + id)
  } catch (e) {
    fail(e)
  }
}

const selectedCount = computed(() => selected.value.size)

onMounted(async () => {
  try {
    const health = await api<{ configured: boolean }>('api/health')
    configured.value = health.configured
  } catch {
    configured.value = false
  }
  await refreshTasks()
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
      <ul v-if="tasks.length" class="list">
        <li v-for="t in tasks" :key="t.id" @click="openTask(t.id)">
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
      <p v-else class="hint">还没有下载任务。</p>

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

    <footer>
      <p>
        音源来自 <a href="https://music.gdstudio.xyz" target="_blank" rel="noreferrer">GD音乐台</a>（CC BY-NC 4.0），
        仅供个人学习参考，请勿传播或商用。请仅保存你有权保存的资源。
      </p>
    </footer>
  </div>
</template>
