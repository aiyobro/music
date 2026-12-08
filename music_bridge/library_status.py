"""曲库状态汇总：读既有索引与曲库目录，算出页面要展示的统计。

只读，不修改曲库。索引是权威来源（每首曲目一条记录），
磁盘扫描用于核对「索引里有、文件却不在」这类不一致。
"""
import collections
import os
from pathlib import Path

from .core import BridgeError

# 曲库里的音频扩展名。附属文件（歌词、封面）单独统计。
AUDIO_SUFFIXES = (".mp3", ".flac", ".m4a", ".ogg", ".opus", ".wav")

# 音质档位：按上游返回的实际码率归档，从高到低匹配第一个命中的档。
# 原始码率有上百种（如 2948、1873），直接展示既不可读也占载荷。
QUALITY_TIERS = (
    {"label": "无损 FLAC", "min": 700},
    {"label": "高 320k", "min": 256},
    {"label": "中 192k", "min": 160},
    {"label": "低 128k", "min": 0},
)


def _human_bytes(value):
    """字节数转人类可读。"""
    size = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def _human_duration(seconds):
    """秒数转「N 小时 M 分」。"""
    total = int(round(seconds or 0))
    hours, minutes = divmod(total // 60, 60)
    if hours:
        return f"{hours} 小时 {minutes} 分"
    return f"{minutes} 分"


class LibraryStatus:
    """汇总曲库状态。所有统计都来自索引与磁盘的只读遍历。"""

    def __init__(self, engine):
        self.engine = engine

    @property
    def nas(self):
        return self.engine.nas

    def index(self):
        return self.engine.index()

    def scan_disk(self):
        """遍历曲库目录，返回磁盘上的实际文件。

        只统计音频与附属文件，路径统一为相对曲库根的相对路径，
        与索引里的 path 字段同口径，便于核对一致性。
        """
        root = self.engine.root
        library = root + "/曲库"
        audio, extras = [], []
        if not self.nas.exists(library):
            return {"audio": [], "extras": [], "missing": True}
        for dirpath, dirnames, filenames in os.walk(self.nas.path(library)):
            for name in filenames:
                full = Path(dirpath) / name
                rel = str(full.relative_to(self.nas.directory)).replace(os.sep, "/")
                if Path(name).suffix.lower() in AUDIO_SUFFIXES:
                    audio.append(rel)
                else:
                    extras.append(rel)
        return {"audio": audio, "extras": extras, "missing": False}

    def summary(self):
        """曲库概览：规模、格式分布、音质分布、最近添加、一致性核对。"""
        index = self.index()
        tracks = index.get("tracks", {})
        disk = self.scan_disk()

        formats = collections.Counter()
        quality = collections.Counter()
        artists = set()
        albums = set()
        total_bytes = 0
        total_duration = 0.0
        for record in tracks.values():
            media = record.get("media") or {}
            codec = (media.get("codec") or media.get("extension") or "unknown").lower()
            formats[codec] += 1
            total_bytes += int(record.get("size") or 0)
            total_duration += float(media.get("duration") or 0)
            for artist in record.get("artists") or []:
                artists.add(artist)
            album = record.get("album")
            if album:
                albums.add(album)
            br = record.get("actual_br")
            # actual_br 是上游给的码率（kbps）；缺失时不计入音质分布。
            if br:
                quality[self._tier(int(br))] += 1

        indexed_paths = {r.get("path") for r in tracks.values() if r.get("path")}
        disk_audio = set(disk["audio"])
        # 索引里有、磁盘上找不到：文件被外部删掉了。
        missing_files = sorted(indexed_paths - disk_audio)
        # 磁盘上有、索引里没有：绕过程序放进来的音频，不参与去重与统计。
        unindexed_files = sorted(disk_audio - indexed_paths)

        recent = sorted(
            ({"name": r.get("name"), "artists": r.get("artists") or [],
              "album": r.get("album"), "path": r.get("path"),
              "added_at": r.get("added_at"), "size": r.get("size"),
              "codec": (r.get("media") or {}).get("codec")}
             for r in tracks.values() if r.get("added_at")),
            key=lambda r: r["added_at"], reverse=True)

        return {
            "tracks": len(tracks),
            "artists": len(artists),
            "albums": len(albums),
            "playlists": self.count_playlists(),
            "total_bytes": total_bytes,
            "total_bytes_human": _human_bytes(total_bytes),
            "total_duration": total_duration,
            "total_duration_human": _human_duration(total_duration),
            "formats": [{"codec": k, "count": v} for k, v in formats.most_common()],
            "quality": [{"label": k, "count": v} for k, v in self._tier_order(quality)],
            "recent": recent[:12],
            "extras": len(disk["extras"]),
            "snapshots": self.count_snapshots(),
            "staging_files": self.count_staging(),
            "consistency": {
                "indexed": len(indexed_paths),
                "on_disk": len(disk_audio),
                "missing_files": missing_files[:20],
                "missing_count": len(missing_files),
                "unindexed_count": len(unindexed_files),
            },
        }

    @staticmethod
    def _tier(br):
        """码率归档。"""
        for tier in QUALITY_TIERS:
            if br >= tier["min"]:
                return tier["label"]
        return QUALITY_TIERS[-1]["label"]

    @staticmethod
    def _tier_order(counter):
        """按档位从高到低输出，档位固定不随数量变化。"""
        order = [tier["label"] for tier in QUALITY_TIERS]
        return [(label, counter[label]) for label in order if counter.get(label)]

    def count_playlists(self):
        """曲库「歌单」目录里的 M3U8 数量。"""
        folder = self.engine.root + "/歌单"
        if not self.nas.exists(folder):
            return 0
        try:
            entries = self.nas.entries(folder)
        except (BridgeError, OSError):
            return 0
        return sum(1 for e in entries if e.get("name", "").endswith(".m3u8"))

    def count_snapshots(self):
        """索引提交快照数量。快照数持续增长说明保留策略没生效。"""
        history = self.engine.root + "/.music-bridge/index-history"
        if not self.nas.exists(history):
            return 0
        try:
            entries = self.nas.entries(history)
        except (BridgeError, OSError):
            return 0
        return sum(1 for e in entries if e.get("name", "").endswith(".json"))

    def count_staging(self):
        """暂存目录里残留的文件数。

        正常提交后暂存应为空；残留说明有任务中途失败。
        """
        staging = self.engine.root + "/.music-bridge/staging"
        if not self.nas.exists(staging):
            return 0
        total = 0
        stack = [staging]
        while stack:
            current = stack.pop()
            try:
                entries = self.nas.entries(current)
            except (BridgeError, OSError):
                continue
            for entry in entries:
                if entry.get("dir"):
                    stack.append(current + "/" + entry["name"])
                else:
                    total += 1
        return total
