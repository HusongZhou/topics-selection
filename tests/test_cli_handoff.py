"""从临时研究稿生成报告，按用户看到的名次读取原片。"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_hotspot import attach, fixture


class CliHandoffTest(unittest.TestCase):
    def test_rank_two_after_excluding_a_higher_scoring_denied_source(self):
        data = fixture()
        attach(data, "youtube", "https://youtu.be/aaaaaaaaaaa", "denied")
        denied = data["topics"][0]
        denied.update(id="denied", title="Unavailable")
        for letter in "dcba":
            source = dict(data["sources"][0], id=letter, rights="confirmed",
                          url="https://youtu.be/" + letter.upper() * 11)
            data["sources"].append(source)
            data["topics"].append(dict(denied, id=letter, source_id=letter,
                                       title=f"Story {letter}", ratings={}))

        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "选题 batch"
            run.mkdir()
            (run / "research.json").write_text(json.dumps(data), encoding="utf-8")

            def cli(command, *args):
                return subprocess.check_output(
                    [sys.executable, "-X", "utf8", "-m", "hotspot", command,
                     "--run-dir", str(run), *args],
                    cwd=Path(__file__).resolve().parents[1], encoding="utf-8")

            cli("render")
            saved = {p.name: p.read_bytes() for p in run.iterdir()}
            candidates = json.loads(saved["candidates.json"])
            self.assertEqual(candidates["topics"][0]["id"], "denied")
            self.assertEqual(candidates["top_ids"], ["a", "b", "c"])
            report = saved["report.md"].decode("utf-8").split("## Top 选题")[0]
            picked = json.loads(cli("pick", "--rank", "2"))
            self.assertEqual(picked["topic_id"], "b")
            self.assertEqual(picked["source"]["url"], "https://www.youtube.com/watch?v=BBBBBBBBBBB")
            self.assertIn(f'| 2 | [Story b](<{picked["source"]["url"]}>)', report)
            self.assertNotIn("Unavailable", report)
            self.assertEqual({p.name: p.read_bytes() for p in run.iterdir()}, saved)
