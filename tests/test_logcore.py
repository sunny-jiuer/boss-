"""gui.logcore 单元测试。

只依赖标准库 unittest，每个用例使用临时目录作为日志目录，
不会污染项目正式的 logs/ 目录。
"""

import sys
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path

# gui 目录没有 __init__.py，先把项目根目录加入模块搜索路径
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gui.logcore import LogStore, classify_child_line, normalize_level, LEVEL_ORDER


class LogStoreTestBase(unittest.TestCase):
    """提供临时日志目录与自动清理的 LogStore 工厂。"""

    def setUp(self):
        # 临时目录的清理最后执行（addCleanup 为后进先出）
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.log_dir = Path(self._tmp.name)

    def make_store(self, **kwargs):
        """创建指向临时目录、关闭控制台镜像的 LogStore。"""
        kwargs.setdefault("console", False)
        store = LogStore(self.log_dir, **kwargs)
        # 先于临时目录清理执行
        self.addCleanup(store.close)
        return store


class TestNormalizeLevel(LogStoreTestBase):
    """级别名规范化。"""

    def test_normalize_level(self):
        # 前后空白被去掉且转大写
        self.assertEqual(normalize_level(" warn "), "WARN")
        self.assertEqual(normalize_level("info"), "INFO")
        # 非法级别返回 None
        self.assertIsNone(normalize_level("NOPE"))


class TestClassifyChildLine(LogStoreTestBase):
    """子进程纯文本行的三档判定。"""

    def test_classify_child_line(self):
        self.assertEqual(classify_child_line("[detail] 连续失败 3 次"), "ERROR")
        self.assertEqual(classify_child_line("[停止] 收到停止信号"), "WARN")
        self.assertEqual(classify_child_line("[search] 候选 30 条"), "INFO")


class TestLevelFiltering(LogStoreTestBase):
    """级别过滤与运行时切换。"""

    def test_debug_dropped_at_info(self):
        store = self.make_store()
        self.assertEqual(store.level, "INFO")
        self.assertEqual(store.next_seq(), 1)
        # INFO 阈值下 DEBUG 被丢弃，序号不前进
        self.assertFalse(store.record("DEBUG", "调试信息"))
        self.assertEqual(store.next_seq(), 1)
        self.assertEqual(store.query(limit=10), [])

    def test_all_levels_accepted_at_debug(self):
        store = self.make_store()
        self.assertTrue(store.set_level("DEBUG"))
        for level in LEVEL_ORDER:
            self.assertTrue(store.record(level, "消息-{}".format(level)))
        records = store.query(limit=10)
        self.assertEqual([r["level"] for r in records], list(LEVEL_ORDER))
        self.assertEqual([r["seq"] for r in records], [1, 2, 3, 4])

    def test_set_level_invalid_keeps_current(self):
        store = self.make_store(level="WARN")
        self.assertFalse(store.set_level("BOGUS"))
        self.assertEqual(store.level, "WARN")


class TestRingBuffer(LogStoreTestBase):
    """环形缓冲淘汰策略。"""

    def test_evict_oldest(self):
        store = self.make_store(buffer_size=5)
        for i in range(1, 9):
            self.assertTrue(store.record("INFO", "第{}条".format(i)))
        records = store.query(limit=100)
        # 只保留最后 5 条，seq 连续且单调递增
        self.assertEqual([r["seq"] for r in records], [4, 5, 6, 7, 8])
        self.assertEqual(records[0]["msg"], "第4条")


class TestDateSplit(LogStoreTestBase):
    """按记录时间戳的日期切割落盘文件。"""

    def test_cross_day_files(self):
        ts22 = datetime(2026, 11, 22, 10, 0, 0).timestamp()
        ts23 = datetime(2026, 11, 23, 10, 0, 0).timestamp()
        store = self.make_store()
        self.assertTrue(store.record("INFO", "22 日记录", ts=ts22))
        self.assertTrue(store.record("INFO", "23 日记录", ts=ts23))
        store.close()

        path22 = self.log_dir / "boss_gui_20261122.log"
        path23 = self.log_dir / "boss_gui_20261123.log"
        self.assertTrue(path22.exists())
        self.assertTrue(path23.exists())

        lines22 = path22.read_text(encoding="utf-8").splitlines()
        lines23 = path23.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines22), 1)
        self.assertEqual(len(lines23), 1)
        self.assertIn("2026-11-22", lines22[0])
        self.assertIn("22 日记录", lines22[0])
        self.assertIn("2026-11-23", lines23[0])
        self.assertIn("23 日记录", lines23[0])


class TestQuery(LogStoreTestBase):
    """内存查询的各类过滤条件。"""

    def test_level_filter(self):
        store = self.make_store()
        store.record("DEBUG", "debug 记录")
        store.record("INFO", "info 记录")
        store.record("WARN", "warn 记录")
        store.record("ERROR", "error 记录")
        records = store.query(level="WARN", limit=100)
        self.assertEqual([r["level"] for r in records], ["WARN", "ERROR"])

    def test_keyword_chinese(self):
        store = self.make_store()
        store.record("INFO", "单页超时，跳过该页")
        store.record("INFO", "超时")
        store.record("INFO", "一切正常")
        records = store.query(keyword="超时", limit=100)
        self.assertEqual(len(records), 2)
        self.assertIn("单页超时，跳过该页", [r["msg"] for r in records])
        self.assertIn("超时", [r["msg"] for r in records])

    def test_keyword_case_insensitive(self):
        store = self.make_store()
        store.record("INFO", "Timeout Error")
        records = store.query(keyword="timeout", limit=100)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["msg"], "Timeout Error")

    def test_time_range_inclusive(self):
        base = datetime(2026, 11, 22, 10, 0, 0).timestamp()
        store = self.make_store()
        store.record("INFO", "第一条", ts=base)
        store.record("INFO", "第二条", ts=base + 60)
        store.record("INFO", "第三条", ts=base + 120)
        # 恰好等于边界的时间戳要被包含
        records = store.query(start=base, end=base + 120, limit=100)
        self.assertEqual([r["msg"] for r in records], ["第一条", "第二条", "第三条"])
        records = store.query(start=base + 60, end=base + 60, limit=100)
        self.assertEqual([r["msg"] for r in records], ["第二条"])

    def test_since(self):
        store = self.make_store()
        for i in range(1, 4):
            store.record("INFO", "第{}条".format(i))
        records = store.query(since=1, limit=100)
        self.assertEqual([r["seq"] for r in records], [2, 3])

    def test_limit_returns_first_n(self):
        store = self.make_store()
        for i in range(1, 6):
            store.record("INFO", "第{}条".format(i))
        records = store.query(limit=2)
        self.assertEqual([r["seq"] for r in records], [1, 2])


class TestQueryFile(LogStoreTestBase):
    """落盘文件回读。"""

    def _prepare_file(self, date="2026-11-22"):
        """写入三条不同级别的记录并关闭句柄。"""
        base = datetime(2026, 11, 22, 10, 0, 0).timestamp()
        store = self.make_store()
        store.record("INFO", "第一条", ts=base)
        store.record("WARN", "第二条", ts=base + 1)
        store.record("ERROR", "第三条", ts=base + 2)
        store.close()
        return date

    def test_roundtrip(self):
        date = self._prepare_file()
        reader = self.make_store()
        items = reader.query_file(date)
        self.assertEqual(len(items), 3)
        self.assertEqual([i["seq"] for i in items], [1, 2, 3])

    def test_level_filter(self):
        date = self._prepare_file()
        reader = self.make_store()
        items = reader.query_file(date, level="ERROR")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["level"], "ERROR")

    def test_limit_returns_last_n(self):
        date = self._prepare_file()
        reader = self.make_store()
        items = reader.query_file(date, limit=2)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["msg"], "第二条")
        self.assertEqual(items[1]["msg"], "第三条")

    def test_missing_file(self):
        reader = self.make_store()
        self.assertEqual(reader.query_file("2026-01-01"), [])

    def test_garbage_line_skipped(self):
        date = self._prepare_file()
        path = self.log_dir / "boss_gui_20261122.log"
        # 手工追加一行无法解析的内容，回读时应被跳过而不抛异常
        with path.open("a", encoding="utf-8") as fh:
            fh.write("这是一行手工垃圾\n")
        reader = self.make_store()
        items = reader.query_file(date)
        self.assertEqual(len(items), 3)


class TestRecordText(LogStoreTestBase):
    """记录文本的换行处理。"""

    def test_newline_replaced(self):
        store = self.make_store()
        self.assertTrue(store.record("INFO", "a\nb"))
        records = store.query(limit=10)
        self.assertEqual(records[0]["msg"], "a b")
        self.assertNotIn("\n", records[0]["msg"])


class TestConcurrentWrite(LogStoreTestBase):
    """多线程并发写入不丢记录、seq 不重复。"""

    def test_concurrent_writes(self):
        store = self.make_store(buffer_size=5000)

        def worker():
            for _ in range(100):
                store.record("INFO", "并发消息")

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        records = store.query(limit=10000)
        self.assertEqual(len(records), 800)
        self.assertEqual(len({r["seq"] for r in records}), 800)


if __name__ == "__main__":
    unittest.main()
