"""Web 层测试：搜索、歌单读取、下载入队与任务状态。"""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from music_bridge.core import BridgeError, State, dump
from music_bridge.web import Service, create_app


class FakeGD:
    """模拟 GD 接口：单曲搜索、网易云歌单、用户歌单列表。"""

    song = {"id": "2668397359", "name": "晴天", "artist": ["周杰伦"], "album": "叶惠美",
            "source": "netease", "pic_id": "109951170413587092", "lyric_id": "2668397359"}

    def __init__(self):
        self.calls = []
        self.http = self
        self.downloads = 0
        # 模拟一次下载的耗时，让并发提交的时间窗口足够宽。
        self.download_delay = 0

    def search(self, keyword, source):
        self.calls.append(("search", keyword, source))
        return [dict(self.song)] if keyword else []

    def stream(self, url, sink, **kwargs):
        # 引擎要求真实音频内容才能通过 ffprobe，这里交由调用方注入探测结果。
        self.downloads += 1
        if self.download_delay:
            time.sleep(self.download_delay)
        sink(b"fake audio payload")

    def call(self, kind, source, **params):
        self.calls.append((kind, source, params))
        if kind == "playlist":
            return {"playlist": {"id": 3778678, "name": "热歌榜", "trackCount": 2,
                                  "coverImgUrl": "https://example.test/cover.jpg",
                                  "tracks": [
                                      {"id": 111, "name": "晴天", "ar": [{"id": 1, "name": "周杰伦"}],
                                       "al": {"name": "叶惠美", "pic_str": "pic1"}, "dt": 240000},
                                      {"id": 222, "name": "稻香", "ar": [{"id": 1, "name": "周杰伦"}],
                                       "al": {"name": "魔杰座", "pic_str": "pic2"}, "dt": 200000}]}}
        if kind == "userlist":
            return {"playlist": [{"id": 3778678, "name": "热歌榜", "trackCount": 2,
                                  "coverImgUrl": "https://example.test/cover.jpg"}]}
        if kind == "url":
            return {"url": "https://example.test/audio", "br": params.get("br"), "size": 1}
        raise AssertionError("未预期的接口类型：" + kind)


class WebTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.library = Path(self.tmp.name) / "library"
        self.library.mkdir()
        self.gd = FakeGD()
        # 配置写入 config.json，应用启动时会按同一状态目录读取。
        state = State(self.tmp.name)
        state.config.update(nas_root="/vol1/music", storage="local",
                            library_root=str(self.library), extras=False)
        dump(state.home / "config.json", state.config)
        state.db.close()
        patcher = patch("music_bridge.web.GD", return_value=self.gd)
        patcher.start()
        self.addCleanup(patcher.stop)
        # 引擎自建 GD 客户端，下载线程必须同样走模拟，不能触真实公网接口。
        engine_patcher = patch("music_bridge.engine.GD", return_value=self.gd)
        engine_patcher.start()
        self.addCleanup(engine_patcher.stop)

    def client(self):
        app = create_app(self.tmp.name)
        self.app = app
        return TestClient(app)

    def wait_tasks(self):
        """等待后台下载线程结束，避免清理临时目录时仍在写入。"""
        for thread in list(self.app.state.service.jobs.values()):
            thread.join(timeout=30)
        self.app.state.service.close()

    def run_download(self, client, path, body):
        """在模拟探测下跑完一次下载，确认文件真的落到曲库。"""
        with patch("music_bridge.engine.probe", return_value={"extension": "mp3", "codec": "mp3",
                                                             "duration": 240.0, "sample_rate": "44100",
                                                             "bits_per_raw_sample": 16}), \
             patch("music_bridge.engine.tag"):
            response = client.post(path, json=body)
            self.assertEqual(response.status_code, 200)
            self.wait_tasks()
            return response.json()

    def test_health_reports_configuration(self):
        client = self.client()
        body = client.get("/api/health").json()
        self.assertTrue(body["configured"])

    def test_search_returns_normalized_tracks(self):
        client = self.client()
        body = client.get("/api/search", params={"keyword": "晴天"}).json()
        self.assertEqual(len(body["tracks"]), 1)
        self.assertEqual(body["tracks"][0]["id"], "2668397359")
        self.assertEqual(body["tracks"][0]["artist"], ["周杰伦"])

    def test_search_rejects_blank_keyword(self):
        client = self.client()
        # 空格通过了长度校验，由服务层判定为空并返回 400。
        self.assertEqual(client.get("/api/search", params={"keyword": " "}).status_code, 400)
        self.assertEqual(client.get("/api/search", params={"keyword": ""}).status_code, 422)

    def test_playlist_maps_netease_structure(self):
        client = self.client()
        body = client.get("/api/playlist", params={"playlist": "3778678"}).json()
        self.assertEqual(body["name"], "热歌榜")
        self.assertEqual(body["count"], 2)
        self.assertEqual(body["tracks"][0]["artist"], ["周杰伦"])
        # 歌单里的封面 ID 取自专辑 pic_str，供下载时取封面。
        self.assertEqual(body["tracks"][0]["pic_id"], "pic1")

    def test_playlist_accepts_share_link(self):
        client = self.client()
        body = client.get("/api/playlist", params={"playlist": "https://music.163.com/playlist?id=3778678"}).json()
        self.assertEqual(body["id"], "3778678")

    def test_playlist_rejects_unparsable_input(self):
        client = self.client()
        response = client.get("/api/playlist", params={"playlist": "not-a-playlist"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("歌单", response.json()["error"])

    def test_userlist_returns_playlists(self):
        client = self.client()
        body = client.get("/api/userlist", params={"user_id": "1"}).json()
        self.assertEqual(len(body["playlists"]), 1)
        self.assertEqual(body["playlists"][0]["id"], "3778678")

    def test_userlist_rejects_non_numeric_id(self):
        client = self.client()
        self.assertEqual(client.get("/api/userlist", params={"user_id": "abc"}).status_code, 400)

    def test_download_track_creates_job_with_confirmed_candidate(self):
        client = self.client()
        track = {"id": "2668397359", "name": "晴天", "artist": ["周杰伦"], "album": "叶惠美",
                 "source": "netease"}
        body = client.post("/api/download/track", json={"track": track}).json()
        job = self.app.state.service.state.job(body["id"])
        item = job["items"][0]
        # 用户已明确选定候选，任务不应再回到待确认状态。
        self.assertEqual(item["status"], "matched")
        self.assertEqual(item["candidate"]["id"], "2668397359")
        self.wait_tasks()

    def test_download_track_writes_file_into_library(self):
        client = self.client()
        track = {"id": "2668397359", "name": "晴天", "artist": ["周杰伦"], "album": "叶惠美",
                 "source": "netease"}
        body = self.run_download(client, "/api/download/track", {"track": track})
        job = self.app.state.service.state.job(body["id"])
        self.assertEqual(job["items"][0]["status"], "saved")
        record = job["items"][0]["record"]
        # 曲库里应真实出现该文件，且本地临时音频已清理。
        self.assertTrue((self.library / record["path"]).exists())
        self.assertFalse(Path(job["items"][0]["local"]).exists())
        self.assertTrue((self.library / "歌单").exists())

    def test_download_track_with_many_artists_lands_in_library(self):
        """歌手很多的曲目也要能落盘。

        回归：歌手目录名按字符截断，中文一字 3 字节，27 位歌手拼出的目录名
        达 256 字节，超过 ext4 的 255 字节上限，mkdir 失败，任务停在「已匹配」。
        """
        client = self.client()
        artists = ["林子祥", "谭咏麟", "叶蒨文", "李克勤", "那英", "林晓峰", "杨千嬅", "李健", "李玟",
                   "周笔畅", "糖妹", "刘惜君", "马赛克", "Mike 曾比特", "毛不易", "安崎", "魔动闪霸",
                   "单依纯", "炎明熹", "吴若希", "陈豪", "方力申", "Maria Cordero", "谭俊彦", "林夏薇",
                   "马德钟", "陈贝儿", "陈自瑶", "声梦学员们"]
        track = {"id": "1959134563", "name": "东方之珠 (Live)", "artist": artists,
                 "album": "声生不息 第10期", "source": "netease"}
        body = self.run_download(client, "/api/download/track", {"track": track})
        job = self.app.state.service.state.job(body["id"])
        item = job["items"][0]
        self.assertEqual(item["status"], "saved", "多歌手曲目未保存：%s" % item.get("error"))
        # 真实落盘，且路径各分段都不超文件名上限。
        self.assertTrue((self.library / item["record"]["path"]).exists())
        for part in item["record"]["path"].split("/"):
            self.assertLessEqual(len(part.encode("utf-8")), 255)

    def test_download_playlist_fixes_candidates_for_every_track(self):
        client = self.client()
        body = client.post("/api/download/playlist", json={"playlist": "3778678"}).json()
        job = self.app.state.service.state.job(body["id"])
        self.assertEqual(len(job["items"]), 2)
        for item, expected in zip(job["items"], ("111", "222")):
            self.assertEqual(item["status"], "matched")
            self.assertEqual(item["candidate"]["id"], expected)
        self.wait_tasks()

    def test_download_playlist_saves_every_track(self):
        client = self.client()
        body = self.run_download(client, "/api/download/playlist", {"playlist": "3778678"})
        job = self.app.state.service.state.job(body["id"])
        self.assertEqual([i["status"] for i in job["items"]], ["saved", "saved"])
        for item in job["items"]:
            self.assertTrue((self.library / item["record"]["path"]).exists())

    def test_task_list_and_detail(self):
        client = self.client()
        body = client.post("/api/download/playlist", json={"playlist": "3778678"}).json()
        self.wait_tasks()
        listing = client.get("/api/tasks").json()
        self.assertEqual(len(listing["tasks"]), 1)
        detail = client.get("/api/tasks/" + body["id"]).json()
        self.assertEqual(detail["total"], 2)
        self.assertEqual(len(detail["items"]), 2)
        self.assertEqual(detail["items"][0]["name"], "晴天")

    def test_unknown_task_returns_404(self):
        client = self.client()
        self.assertEqual(client.get("/api/tasks/deadbeef").status_code, 404)

    def test_download_requires_complete_track(self):
        client = self.client()
        response = client.post("/api/download/track", json={"track": {"id": "", "name": ""}})
        self.assertEqual(response.status_code, 400)

    def test_download_accepts_plain_dict_track(self):
        """服务层既要能接 Pydantic 模型，也要能接搜索接口返回的普通 dict。"""
        service = Service(self.tmp.name)
        track = {"id": "2668397359", "name": "晴天", "artist": ["周杰伦"], "album": "叶惠美",
                 "source": "netease", "pic_id": "", "lyric_id": ""}
        jid = service.download_track(track)
        job = service.state.job(jid)
        self.assertEqual(job["items"][0]["candidate"]["id"], "2668397359")
        self.assertEqual(job["items"][0]["candidate"]["artist"], ["周杰伦"])
        for thread in list(service.jobs.values()):
            thread.join(timeout=30)
        service.close()

    def test_concurrent_downloads_are_queued_not_dropped(self):
        """并发提交的多个任务必须排队逐个完成，不能被静默丢弃。

        回归用例：写锁原先是非阻塞获取，抢不到锁的后台线程抛错后又被吞掉，
        任务永远停在「已匹配」，曲库里没有文件。
        """
        client = self.client()
        self.gd.download_delay = 0.05   # 拉长每次下载占用写锁的时间
        with patch("music_bridge.engine.probe", return_value={"extension": "mp3", "codec": "mp3",
                                                             "duration": 240.0, "sample_rate": "44100",
                                                             "bits_per_raw_sample": 16}), \
             patch("music_bridge.engine.tag"):
            ids = []
            # 用不同的曲目 id，每个任务都是一首新歌，才能各自落盘。
            for number in range(4):
                track = {"id": "266839735%d" % number, "name": "晴天%d" % number,
                         "artist": ["周杰伦"], "album": "叶惠美", "source": "netease"}
                response = client.post("/api/download/track", json={"track": track})
                self.assertEqual(response.status_code, 200)
                ids.append(response.json()["id"])
            self.wait_tasks()

        service = self.app.state.service
        for jid in ids:
            job = service.state.job(jid)
            item = job["items"][0]
            # 抢不到锁的任务曾停在 matched；现在应真正落到 saved。
            self.assertEqual(item["status"], "saved", "任务 %s 未完成：%s" % (jid[:8], item.get("error")))
            self.assertTrue((self.library / item["record"]["path"]).exists())

    def test_thread_failure_is_recorded_in_task(self):
        """后台线程里的异常必须写进任务状态，页面才能看到失败原因。"""
        service = Service(self.tmp.name)
        jid = service.download_track({"id": "2668397359", "name": "晴天", "artist": ["周杰伦"],
                                      "album": "叶惠美", "source": "netease"})
        with patch("music_bridge.engine.Engine.run", side_effect=BridgeError("模拟写入失败")):
            for thread in list(service.jobs.values()):
                thread.join(timeout=30)
        job = service.state.job(jid)
        item = job["items"][0]
        self.assertEqual(item["status"], "download_failed")
        self.assertEqual(item["error"], "模拟写入失败")
        service.close()

    # ---- 批量下载合并为一个任务 ----

    def test_batch_download_creates_single_job(self):
        """勾选多首必须只建一个任务，而不是每首一个。"""
        client = self.client()
        tracks = [{"id": "266839735%d" % n, "name": "晴天%d" % n, "artist": ["周杰伦"],
                   "album": "叶惠美", "source": "netease"} for n in range(3)]
        body = client.post("/api/download/tracks", json={"tracks": tracks, "name": "我的批次"}).json()
        job = self.app.state.service.state.job(body["id"])
        self.assertEqual(len(job["items"]), 3)
        self.assertEqual(job["manifest"]["name"], "我的批次")
        for item, expected in zip(job["items"], ("2668397350", "2668397351", "2668397352")):
            self.assertEqual(item["status"], "matched")
            self.assertEqual(item["candidate"]["id"], expected)
        self.wait_tasks()
        # 任务列表里只应有一个任务。
        self.assertEqual(len(client.get("/api/tasks").json()["tasks"]), 1)

    def test_batch_download_saves_every_track(self):
        client = self.client()
        tracks = [{"id": "266839735%d" % n, "name": "晴天%d" % n, "artist": ["周杰伦"],
                   "album": "叶惠美", "source": "netease"} for n in range(3)]
        body = self.run_download(client, "/api/download/tracks", {"tracks": tracks, "name": "我的批次"})
        job = self.app.state.service.state.job(body["id"])
        self.assertEqual([i["status"] for i in job["items"]], ["saved"] * 3)
        for item in job["items"]:
            self.assertTrue((self.library / item["record"]["path"]).exists())

    def test_batch_download_rejects_empty_selection(self):
        client = self.client()
        response = client.post("/api/download/tracks", json={"tracks": []})
        self.assertEqual(response.status_code, 400)

    # ---- 曲库状态 ----

    def test_library_status_reports_counts_and_formats(self):
        client = self.client()
        self.run_download(client, "/api/download/playlist", {"playlist": "3778678"})
        body = client.get("/api/library").json()
        self.assertEqual(body["tracks"], 2)
        self.assertEqual(body["artists"], 1)
        self.assertEqual(body["albums"], 2)
        self.assertGreater(body["total_bytes"], 0)
        self.assertEqual(body["formats"][0]["codec"], "mp3")
        self.assertEqual(body["formats"][0]["count"], 2)
        self.assertEqual(body["consistency"]["missing_count"], 0)
        self.assertEqual(body["consistency"]["unindexed_count"], 0)
        # 两首都在「最近添加」里。
        self.assertEqual(len(body["recent"]), 2)

    def test_library_status_detects_file_removed_from_disk(self):
        """索引里有、磁盘上没了，状态页要报出来。"""
        client = self.client()
        self.run_download(client, "/api/download/playlist", {"playlist": "3778678"})
        service = self.app.state.service
        job = service.state.job(service.tasks()[0]["id"])
        target = self.library / job["items"][0]["record"]["path"]
        target.unlink()
        body = client.get("/api/library").json()
        self.assertEqual(body["consistency"]["missing_count"], 1)
        self.assertTrue(body["consistency"]["missing_files"])

    # ---- 歌单文件名确定化 ----

    def test_same_tracks_produce_same_playlist_file(self):
        """同一批曲目重复下载必须覆盖同一个 M3U8，不再新增文件。

        回归：歌单名原先由随机任务 ID 派生，每点一次下载就多一个 M3U8。
        """
        client = self.client()
        track = {"id": "2668397359", "name": "晴天", "artist": ["周杰伦"],
                 "album": "叶惠美", "source": "netease"}
        for _ in range(2):
            self.run_download(client, "/api/download/track", {"track": track, "name": "重复下载"})
        playlists = list((self.library / "歌单").glob("*.m3u8"))
        self.assertEqual(len(playlists), 1, "重复下载产生了多个歌单文件：%s" % playlists)

    def test_batch_download_writes_single_playlist_file(self):
        """多首合并成一个任务后，曲库里必须只有一个 M3U8。

        回归：歌单名原先按「此刻已保存了几首」派生，引擎每处理完一首就提交
        一次歌单，一个两首的任务会先写一首版、再写两首版，留下两个文件。
        """
        client = self.client()
        tracks = [{"id": "266839735%d" % n, "name": "晴天%d" % n, "artist": ["周杰伦"],
                   "album": "叶惠美", "source": "netease"} for n in range(2)]
        self.run_download(client, "/api/download/tracks", {"tracks": tracks, "name": "批次测试"})
        playlists = list((self.library / "歌单").glob("*.m3u8"))
        self.assertEqual(len(playlists), 1, "批量下载产生了多个歌单文件：%s" % playlists)
        # 文件里应含两首。
        self.assertEqual(len(playlists[0].read_text(encoding="utf-8").strip().splitlines()), 5)

    def test_playlist_file_not_created_when_nothing_saved(self):
        """一首都没存下来时不应生成空歌单文件。"""
        client = self.client()
        with patch("music_bridge.engine.Engine.transfer", side_effect=BridgeError("模拟下载失败")):
            client.post("/api/download/track", json={"track": {"id": "2668397359", "name": "晴天",
                                                               "artist": ["周杰伦"], "source": "netease"}})
            self.wait_tasks()
        self.assertEqual(list((self.library / "歌单").glob("*.m3u8")), [])

    # ---- 任务列表排序 ----

    def test_tasks_are_sorted_by_creation_time(self):
        """任务列表按创建时间倒序，早期没有时间戳的任务排在后面。"""
        client = self.client()
        service = self.app.state.service
        first = service.state.job(service.download_track({"id": "2668397359", "name": "晴天",
                                                           "artist": ["周杰伦"], "source": "netease"}))
        self.wait_tasks()
        # 人为把第一个任务的时间戳推后，第二个保持现在。
        first["created_at"] = 1.0
        service.state.save_job(first)
        service.download_track({"id": "2668397358", "name": "稻香", "artist": ["周杰伦"], "source": "netease"})
        self.wait_tasks()
        tasks = client.get("/api/tasks").json()["tasks"]
        self.assertEqual(len(tasks), 2)
        self.assertEqual(tasks[0]["name"], "稻香")
        self.assertGreater(tasks[0]["created_at"], tasks[1]["created_at"])


if __name__ == "__main__":
    unittest.main()
