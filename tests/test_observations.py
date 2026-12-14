"""Synthetic local records only. No access to a controller or a real scheduler."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from scs.common import ROOT, Problem, atomic_json
from scs.observations import MAX_AGE, ObservationBoard


class Observations(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.folder = self.base/"status"
        self.board = ObservationBoard.create(self.folder,{"first":"合成示例一","second":"合成示例二"})

    def test_external_authority_and_freshness(self):
        before = self.board.snapshot()
        self.assertEqual(before["first"]["freshness"],"missing")
        with patch("socket.socket", side_effect=AssertionError("network")):
            event = self.board.report("first","running","progress",done=12,total=30,policy="hold",
                                      revision="3.1.5",scope="partial")
            rows = self.board.snapshot(now=event["updated"]+MAX_AGE)
        self.assertEqual((rows["first"]["authority"],rows["first"]["state"]),("external","running"))
        self.assertEqual(rows["first"]["policy"],"hold")
        self.assertNotIn("合成示例",json.dumps(rows,ensure_ascii=False))
        old = self.board.snapshot(now=event["updated"]+MAX_AGE+1)["first"]
        self.assertEqual((old["state"],old["reported_state"],old["freshness"]),("unknown","running","stale"))
        self.assertFalse((self.folder/"jobs").exists())
        self.assertFalse((self.folder/"controller.lock").exists())

    def test_resume_same_series_and_prevent_backwards_updates(self):
        self.board.report("first","running",done=7,total=12,cycle=1)
        restarted = ObservationBoard(self.folder)
        self.assertEqual(restarted.report("first","paused","recovery",cycle=1)["done"],7)
        for fields in (dict(cycle=0),dict(cycle=1,done=3,total=12),dict(cycle=1,done=9,total=20)):
            with self.assertRaises(Problem):
                restarted.report("first","running",**fields)
        self.assertEqual(self.board.snapshot()["first"]["done"],7)
        self.board.report("first","complete",done=12,total=12,cycle=1)
        with self.assertRaisesRegex(Problem,"new_observation_cycle_required"):
            self.board.report("first","running",cycle=1)
        self.board.report("first","running",done=0,total=8,cycle=2)
        self.assertEqual(self.board.snapshot()["first"]["done"],0)

    def test_bad_input_fails_closed_and_each_slot_is_independent(self):
        self.board.report("second","queued","quota",reason="policy")
        record = self.folder/"first.json"
        example = dict(state="running",updated=int(time.time()),feedback="visibility")
        for fields in (dict(updated=int(time.time())+3600),dict(path="private"),dict(command="ignored"),
                       dict(done=True,total=3),dict(done=2,total=1),dict(done=3),dict(revision="text"),
                       dict(state="complete",done=0,total=2),dict(scope="private"),dict(policy="run")):
            atomic_json(record,dict(example,**fields))
            self.assertEqual(self.board.snapshot()["first"]["freshness"],"invalid")
            self.assertEqual(self.board.snapshot()["second"]["state"],"queued")
        for raw in (b'{"state":"running","state":"complete"}',b"bad",b" "*4097):
            record.write_bytes(raw)
            self.assertEqual(self.board.snapshot()["first"]["freshness"],"invalid")
            with self.assertRaises(Problem):
                self.board.report("first","idle")
            self.assertEqual(record.read_bytes(),raw)
        with self.assertRaises(Problem):
            self.board.report("unregistered","idle")

    def test_path_and_config_protection(self):
        with self.assertRaises(Problem):
            ObservationBoard(ROOT)
        with self.assertRaises(Problem):
            ObservationBoard.create(self.folder,{"other":"Test"})
        with self.assertRaises(Problem):
            ObservationBoard.create(self.base/"unused",{"../other":"Test"})
        self.assertFalse((self.base/"unused").exists())
        for key in ("../demo","sources","nul","sub/name","a"*33):
            atomic_json(self.folder/"sources.json",{key:"Test"})
            with self.assertRaises(Problem):
                ObservationBoard(self.folder)

    def test_cli_no_disclosure(self):
        command = [sys.executable,"-B","-m","scs","observe","--folder",str(self.folder)]
        def run(*args):
            return subprocess.run(command+list(args),cwd=ROOT,capture_output=True,timeout=12,
                                  creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        self.assertEqual(run("--report","first","--state","running","--done","2","--total","4").returncode,0)
        msg = run()
        self.assertEqual(json.loads(msg.stdout)["first"]["done"],2)
        self.assertNotIn(b"\\u5408",msg.stdout)
        bad = run("--report","first","--state","invalid")
        self.assertNotEqual(bad.returncode,0)
        self.assertNotIn(str(self.folder).encode(),bad.stderr)

    def test_hidden_panel_tracks_update_and_stale_record(self):
        import tkinter as tk
        from scs.gui import theme
        from scs.observation_ui import ObservationPanel
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        theme(root)
        panel = ObservationPanel(root,self.board)
        self.addCleanup(lambda:root.after_cancel(panel.timer))
        self.board.report("first","running","progress",done=1,total=5,scope="sample",revision="1.2.0")
        panel.refresh()
        self.assertEqual(panel.table.set("first","progress"),"1 / 5")
        self.assertEqual(panel.progress["value"],20)
        self.assertIn("抽样",panel.info.get())
        with patch("time.time",return_value=time.time()+MAX_AGE+10):
            panel.refresh()
        self.assertEqual(panel.table.set("first","fresh"),"已过期")
        self.assertEqual(panel.table.set("first","state"),"未确认")
        self.assertEqual(panel.progress["value"],0)
