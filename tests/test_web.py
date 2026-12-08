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


if __name__ == "__main__":
    unittest.main()
