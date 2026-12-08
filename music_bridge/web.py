"""Web 层：搜索、歌单浏览与下载任务。复用既有匹配、校验和曲库协议。"""
import json
import os
import re
import threading
import uuid
from pathlib import Path
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from . import __version__
from .api import GD
from .core import BridgeError, State, dump
from .engine import Engine, summary
from .library_status import LibraryStatus
from .storage import storage


class Track(BaseModel):
    """GD 返回的单曲候选。"""

    id: str
    name: str
    artist: list[str] = Field(default_factory=list)
    album: str = ""
    source: str = "netease"
    pic_id: str = ""
    lyric_id: str = ""
    duration: int = 0


class PlaylistRequest(BaseModel):
    """网易云歌单 ID 或完整链接。"""

    playlist: str


class DownloadRequest(BaseModel):
    """单曲下载请求。"""

    track: Track
    name: str = ""


class DownloadBatchRequest(BaseModel):
    """批量下载请求：多首合并为一个任务。"""

    tracks: list[Track]
    name: str = ""


class Service:
    """把既有 CLI 能力暴露成 HTTP 接口。"""

    def __init__(self, home=None):
        self.home = home
        # SQLite 连接不能跨线程共享；每个线程各持一份，GD 限速仍靠同一数据库协调。
        self._local = threading.local()
        self.jobs = {}

    @property
    def state(self):
        s = getattr(self._local, "state", None)
        if s is None:
            s = State(self.home)
            self._local.state = s
        return s

    def close(self):
        s = getattr(self._local, "state", None)
        if s is not None:
            s.db.close()
            self._local.state = None

    def nas(self):
        return storage(self.state.config)

    def engine(self):
        return Engine(self.state, self.nas())

    def gd(self):
        return GD(self.state)

    def library_status(self):
        """曲库状态汇总，供页面展示。"""
        return LibraryStatus(self.engine()).summary()

    # ---- 查询 ----

    def search(self, keyword, source="netease", count=20):
        if not keyword.strip():
            raise BridgeError("搜索关键词不能为空")
        rows = self.gd().search(keyword, source)
        return [self._track(r) for r in rows[:count]]

    def playlist(self, value):
        """GD 的 playlist 返回网易云原生歌单结构，曲目 ID 可直接用于下载。"""
        pid = str(value).strip()
        if not pid.isdigit():
            pid = self._playlist_id_from_url(pid)
        if not pid:
            raise BridgeError("请提供网易云歌单 ID 或包含 ID 的分享链接")
        data = self.gd().call("playlist", "netease", id=pid)
        pl = data.get("playlist") if isinstance(data, dict) else None
        if not isinstance(pl, dict):
            raise BridgeError("歌单接口未返回歌单内容")
        tracks = []
        for row in pl.get("tracks") or []:
            if not isinstance(row, dict) or not row.get("id"):
                continue
            album = row.get("al") if isinstance(row.get("al"), dict) else {}
            tracks.append({
                "id": str(row["id"]),
                "name": row.get("name") or "",
                "artist": [a.get("name") for a in (row.get("ar") or []) if isinstance(a, dict) and a.get("name")],
                "album": album.get("name", "") if album else "",
                "source": "netease",
                # 网易云歌单里的封面 ID 放在专辑字段的 pic_str，用于取封面。
                "pic_id": str(album.get("pic_str") or ""),
                "lyric_id": str(row["id"]),
                "duration": int(row.get("dt") or 0),
            })
        return {"id": str(pl.get("id") or pid), "name": pl.get("name") or str(pid),
                "cover": pl.get("coverImgUrl") or "", "count": len(tracks),
                "declared_count": pl.get("trackCount"), "tracks": tracks}

    def userlist(self, user_id):
        """网易云用户歌单列表。"""
        if not str(user_id).strip().isdigit():
            raise BridgeError("请提供网易云用户 ID")
        data = self.gd().call("userlist", "netease", id=str(user_id).strip())
        rows = data.get("playlist") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise BridgeError("用户歌单接口未返回列表")
        return [{"id": str(p.get("id")), "name": p.get("name") or "",
                 "count": p.get("trackCount"), "cover": p.get("coverImgUrl") or ""}
                for p in rows if isinstance(p, dict) and p.get("id")]

    @staticmethod
    def _playlist_id_from_url(value):
        """从网易云分享链接里取歌单 ID。"""
        m = re.search(r"(?:playlist\?|id=|playlist/)(\d+)", value)
        return m.group(1) if m else ""

    @staticmethod
    def _track(row):
        return {"id": str(row.get("id")), "name": row.get("name") or "",
                "artist": row.get("artist") or [], "album": row.get("album") or "",
                "source": row.get("source") or "netease", "pic_id": str(row.get("pic_id") or ""),
                "lyric_id": str(row.get("lyric_id") or ""), "duration": 0}

    # ---- 下载任务 ----

    def _start(self, job):
        """把已准备好的任务交给后台线程执行。"""
        thread = threading.Thread(target=self._run, args=(job["id"],), daemon=True)
        self.jobs[job["id"]] = thread
        thread.start()
        return job["id"]

    def _run(self, jid):
        try:
            engine = self.engine()
            engine.run(engine.state.job(jid))
        except (BridgeError, OSError, ValueError, KeyError, TypeError) as e:
            # 早期实现把异常一律吞掉：任务停在「已匹配」，页面不报错，
            # 曲库里也没有文件。这里把失败原因写回任务，让前端能看到。
            self._mark_failed(jid, e)
        finally:
            # 线程结束即释放该线程的 SQLite 连接，避免长期运行累积。
            self.close()

    def _mark_failed(self, jid, exc):
        """把线程内异常写进任务状态。

        只标注还没落到终态的条目，已完成的条目保持原样。
        """
        try:
            job = self.state.job(jid)
        except BridgeError:
            return
        # 非 BridgeError 可能含外部接口响应细节，只公开自有错误信息。
        message = str(exc) if isinstance(exc, BridgeError) else "配置、文件或响应格式错误；请检查输入和依赖"
        changed = False
        for item in job["items"]:
            if item["status"] in ("saved", "existing", "not_found", "needs_review",
                                  "search_failed", "download_failed", "upload_failed", "paused_auth"):
                continue
            item["status"] = "download_failed"
            item["error"] = message
            changed = True
        if changed:
            self.state.save_job(job)

    def download_track(self, track, name=""):
        """下载用户明确选定的一首；候选已确定，不再二次搜索与人工确认。

        track 可能是 Pydantic 模型或普通 dict，统一按 dict 取值。
        """
        data = track if isinstance(track, dict) else track.model_dump()
        tid = str(data.get("id") or "")
        title = str(data.get("name") or "")
        if not tid or not title:
            raise BridgeError("曲目信息不完整")
        artists = list(data.get("artist") or [])
        # platform 用曲目真实来源（netease/joox/qq），与曲库去重键一致，
        # 歌单文件名才能和既有 M3U8 对得上。
        item = {"platform": data.get("source") or "netease", "source_id": tid, "name": title,
                "artists": artists or ["未知"], "album": data.get("album") or None,
                "url": None, "position": 1}
        candidate = {"id": tid, "name": title, "artist": artists,
                     "album": data.get("album") or None,
                     "source": data.get("source") or "netease",
                     "pic_id": data.get("pic_id") or None,
                     "lyric_id": data.get("lyric_id") or None}
        manifest_data = {"schema": 1, "id": uuid.uuid4().hex, "platform": "gd", "kind": "tracks",
                         "name": name or title, "tracks": [item], "warnings": []}
        job = self.engine().create(manifest_data)
        saved = job["items"][0]
        saved["candidate"] = candidate
        saved["status"] = "matched"
        saved["match_reason"] = "用户在页面明确选择该候选"
        self.state.save_job(job)
        return self._start(job)

    def download_tracks(self, tracks, name=""):
        """把用户勾选的多首合并成**一个**任务。

        早期前端逐首提交，勾 5 首就建 5 个任务、5 个单轨 M3U8，任务列表被刷屏。
        引擎本来就是按任务逐首提交，合并成单个任务不改变下载行为。
        """
        items, candidates = [], []
        for position, track in enumerate(tracks, 1):
            data = track if isinstance(track, dict) else track.model_dump()
            tid = str(data.get("id") or "")
            title = str(data.get("name") or "")
            if not tid or not title:
                raise BridgeError("曲目信息不完整")
            artists = list(data.get("artist") or [])
            items.append({"platform": data.get("source") or "netease", "source_id": tid,
                          "name": title, "artists": artists or ["未知"],
                          "album": data.get("album") or None,
                          "url": None, "position": position})
            candidates.append({"id": tid, "name": title, "artist": artists,
                               "album": data.get("album") or None,
                               "source": data.get("source") or "netease",
                               "pic_id": data.get("pic_id") or None,
                               "lyric_id": data.get("lyric_id") or None})
        if not items:
            raise BridgeError("请先选择要下载的歌曲")
        title = name or (candidates[0]["name"] if len(candidates) == 1 else "选中曲目")
        manifest_data = {"schema": 1, "id": uuid.uuid4().hex, "platform": "gd", "kind": "tracks",
                         "name": title, "tracks": items, "warnings": []}
        job = self.engine().create(manifest_data)
        for saved, candidate in zip(job["items"], candidates):
            saved["candidate"] = candidate
            saved["status"] = "matched"
            saved["match_reason"] = "用户在页面明确选择该候选"
        self.state.save_job(job)
        return self._start(job)

    def download_playlist(self, value):
        """下载整张网易云歌单；歌单曲目 ID 即网易云曲目标识，可直接下载。"""
        pl = self.playlist(value)
        items = []
        for position, t in enumerate(pl["tracks"], 1):
            items.append({"platform": "netease", "source_id": t["id"], "name": t["name"],
                          "artists": list(t["artist"]) or ["未知"], "album": t["album"] or None,
                          "url": None, "position": position})
        manifest_data = {"schema": 1, "id": str(pl["id"]), "platform": "netease", "kind": "playlist",
                         "name": pl["name"], "tracks": items, "warnings": []}
        job = self.engine().create(manifest_data)
        # 歌单与 GD 的 netease 源一致，逐首固化候选，避免整单重复搜索消耗配额。
        for saved, t in zip(job["items"], pl["tracks"]):
            saved["candidate"] = {"id": t["id"], "name": t["name"], "artist": list(t["artist"]),
                                  "album": t["album"] or None, "source": "netease",
                                  "pic_id": t["pic_id"] or None, "lyric_id": t["lyric_id"] or None}
            saved["status"] = "matched"
            saved["match_reason"] = "歌单曲目来自网易云同一来源"
        self.state.save_job(job)
        return self._start(job)

    # ---- 任务状态 ----

    def tasks(self):
        rows = []
        for row in self.state.db.execute("SELECT data FROM jobs"):
            job = json.loads(row[0])
            s = summary(job)
            s["running"] = self._running(job["id"])
            s["name"] = job["manifest"].get("name", "")
            s["created_at"] = job.get("created_at")
            rows.append(s)
        # 按创建时间倒序。早期任务没有 created_at，排在有时间的任务之后，
        # 同一组内仍按 ID 倒序，保持稳定。
        rows.sort(key=lambda r: (r["created_at"] or 0, r["id"]), reverse=True)
        return rows

    def task(self, jid):
        job = self.state.job(jid)
        s = summary(job)
        s["running"] = self._running(jid)
        s["name"] = job["manifest"].get("name", "")
        s["created_at"] = job.get("created_at")
        s["items"] = [{"position": i, "name": it["track"]["name"],
                       "artists": it["track"].get("artists", []), "status": it["status"],
                       "error": it.get("error"), "path": (it.get("record") or {}).get("path")}
                      for i, it in enumerate(job.get("items", []), 1)]
        return s

    def _running(self, jid):
        thread = self.jobs.get(jid)
        return bool(thread and thread.is_alive())


def bootstrap_config(state):
    """用环境变量补齐配置，让容器部署不必先跑一次 configure。

    仅在尚未配置曲库时生效，不覆盖已有配置，避免误改既有部署。
    """
    root = os.environ.get("MUSIC_BRIDGE_LIBRARY_ROOT")
    if not root or state.config.get("nas_root"):
        return
    nas_root = os.environ.get("MUSIC_BRIDGE_NAS_ROOT", "/vol1/1000/music")
    state.config.update(nas_root=nas_root, nas_profile="music", storage="local",
                        library_root=str(Path(root).expanduser().resolve()),
                        match_policy=os.environ.get("MUSIC_BRIDGE_MATCH_POLICY", "strict"),
                        extras=os.environ.get("MUSIC_BRIDGE_EXTRAS", "1") != "0")
    dump(state.home / "config.json", state.config)


def create_app(home=None):
    """构建 FastAPI 应用。"""
    base = os.environ.get("MUSIC_BRIDGE_BASE_PATH", "").rstrip("/")
    app = FastAPI(title="music-bridge", version=__version__, root_path=base)
    service = Service(home)
    app.state.service = service
    bootstrap_config(service.state)

    @app.exception_handler(BridgeError)
    async def bridge_error(request, exc):
        return JSONResponse(status_code=400, content={"error": str(exc)})

    @app.get("/api/health")
    def health():
        return {"version": __version__, "configured": bool(service.state.config.get("nas_root"))}

    @app.get("/api/search")
    def search(keyword: str = Query(..., min_length=1), source: str = "netease", count: int = 20):
        return {"tracks": service.search(keyword, source, count)}

    @app.get("/api/playlist")
    def playlist(playlist: str = Query(..., min_length=1)):
        return service.playlist(playlist)

    @app.get("/api/userlist")
    def userlist(user_id: str = Query(..., min_length=1)):
        return {"playlists": service.userlist(user_id)}

    @app.post("/api/download/track")
    def download_track(body: DownloadRequest):
        return {"id": service.download_track(body.track, body.name)}

    @app.post("/api/download/tracks")
    def download_tracks(body: DownloadBatchRequest):
        # 勾选多首合成一个任务：任务列表不被刷屏，曲库只生成一份歌单。
        return {"id": service.download_tracks(body.tracks, body.name)}

    @app.post("/api/download/playlist")
    def download_playlist(body: PlaylistRequest):
        return {"id": service.download_playlist(body.playlist)}

    @app.get("/api/tasks")
    def tasks():
        return {"tasks": service.tasks()}

    @app.get("/api/library")
    def library():
        """曲库状态：规模、格式与音质分布、最近添加、索引一致性。"""
        return service.library_status()

    @app.get("/api/tasks/{jid}")
    def task(jid: str):
        try:
            return service.task(jid)
        except BridgeError:
            raise HTTPException(status_code=404, detail="任务不存在") from None

    static = Path(__file__).parent / "static"
    if static.is_dir():
        app.mount("/", StaticFiles(directory=static, html=True), name="static")
    return app


def run():
    """容器入口：以 Web 服务方式启动。"""
    import uvicorn
    uvicorn.run(create_app(), host=os.environ.get("MUSIC_BRIDGE_HOST", "0.0.0.0"),
                port=int(os.environ.get("MUSIC_BRIDGE_PORT", "8080")),
                log_level=os.environ.get("MUSIC_BRIDGE_LOG_LEVEL", "info"))
