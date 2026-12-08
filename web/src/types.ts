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
  created_at?: number
}

export interface LibraryFormat {
  codec: string
  count: number
}

export interface LibraryQuality {
  label: string
  count: number
}

export interface LibraryRecent {
  name: string
  artists: string[]
  album?: string
  path?: string
  added_at?: number
  size?: number
  codec?: string
}

export interface LibraryConsistency {
  indexed: number
  on_disk: number
  missing_files: string[]
  missing_count: number
  unindexed_count: number
}

export interface Library {
  tracks: number
  artists: number
  albums: number
  playlists: number
  total_bytes: number
  total_bytes_human: string
  total_duration: number
  total_duration_human: string
  formats: LibraryFormat[]
  quality: LibraryQuality[]
  recent: LibraryRecent[]
  extras: number
  snapshots: number
  staging_files: number
  consistency: LibraryConsistency
}
