export interface Track {
  id: string
  name: string
  artist: string[]
  album: string
  source: string
  pic_id?: string
  lyric_id?: string
  duration?: number
}

export interface Playlist {
  id: string
  name: string
  cover: string
  count: number
  declared_count: number | null
  tracks: Track[]
}

export interface PlaylistSummary {
  id: string
  name: string
  count: number | null
  cover: string
}

export interface TaskItem {
  position: number
  name: string
  artists: string[]
  status: string
  error?: string
  path?: string
}

export interface Task {
  id: string
  name: string
  total: number
  states: Record<string, number>
  running: boolean
  warnings: string[]
  report?: string
  items?: TaskItem[]
}
