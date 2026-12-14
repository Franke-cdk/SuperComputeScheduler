"""Local release fixtures only. Never launch an installer or connect to GitHub."""
import hashlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scs import __version__, updates as up


class Updates(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        private = patch.dict(os.environ,SCS_PRIVATE_DIR=str(self.base))
        private.start()
        self.addCleanup(private.stop)
        self.channel = up.Channel("sample-team/sample-app","A"*64,True)
        self.raw = b"only a local fixture"
        self.item = up.Installer(self.channel,"99.0.1",len(self.raw),hashlib.sha256(self.raw).hexdigest())
        self.asset = {"name":self.item.name, "state":"uploaded", "size":len(self.raw),
                      "digest":"sha256:"+self.item.sha,"browser_download_url":self.item.url}
        self.doc = dict(tag_name="v99.0.1",prerelease=False,draft=False,assets=[self.asset])

    def read(self,**replace):
        payload = json.dumps(dict(self.doc,**replace)).encode()
        with patch.object(up,"fetch",return_value=io.BytesIO(payload)) as request:
            result = up.latest(self.channel)
        request.assert_called_once_with("https://api.github.com/repos/sample-team/sample-app/releases/latest")
        return result

    def test_channel_is_private_and_constrained(self):
        unused = self.base/"unused"
        with patch.dict(os.environ,SCS_PRIVATE_DIR=str(unused)):
            self.assertIsNone(up.Channel.load())
            self.assertFalse(unused.exists())
        self.assertIsNone(up.Channel.load())
        self.channel.save()
        self.assertEqual(up.Channel.load(),self.channel)
        for repo in ["../other","a/b?x","a/b/c","a/..","file:///repo","a/@a","a/other#"]:
            with self.assertRaises(up.UpdateError):
                up.Channel(repo,self.channel.signer)
        with self.assertRaises(up.UpdateError):
            up.Channel("a/b","untrusted")
        for url in ("http://github.com/", "https://github.com@invalid/", "https://invalid/", "file:///demo"):
            with self.assertRaises(up.UpdateError):
                up.Redirect().redirect_request(None,None,302,"",{},url)

    def test_latest_no_rollback_preview_or_untrusted_asset(self):
        self.assertEqual(self.read(),self.item)
        self.assertIsNone(self.read(tag_name="v"+__version__))
        self.assertIsNone(self.read(tag_name="v0.0.0"))
        for change in [dict(prerelease=True),dict(draft=True),dict(tag_name="v2.7.1-beta"),
                       dict(assets=[]),dict(assets=[self.asset]*2)]:
            with self.assertRaises(up.UpdateError):
                self.read(**change)
        for change in [dict(browser_download_url=self.item.url.replace("sample-team","other")),
                       dict(size=True),dict(size=101*up.MIB),dict(digest=None),dict(state="new")]:
            with self.assertRaises(up.UpdateError):
                self.read(assets=[dict(self.asset,**change)])

    def test_partial_oversize_checksum_and_signer_fail_closed(self):
        for body in (b"",self.raw+b"x",self.raw[::-1],self.raw):
            with patch.object(up,"fetch",return_value=io.BytesIO(body)), \
                    patch.object(up,"verify_windows",side_effect=up.UpdateError()) as check:
                with self.assertRaises(up.UpdateError):
                    self.item.stage()
                self.assertEqual(check.called,body==self.raw)
            self.assertFalse(self.item.path.exists())
            self.assertFalse(list(self.base.rglob("*.exe")))

    def test_stage_cache_busy_and_recheck_before_launch(self):
        self.channel.save()
        with patch.object(up,"fetch",return_value=io.BytesIO(self.raw)) as get, \
                patch.object(up,"verify_windows") as check, patch.object(up.subprocess,"Popen") as launch:
            self.item.stage()
            self.item.stage()
            get.assert_called_once_with(self.item.url)
            self.assertEqual(check.call_count,2)
            with up.activity():
                with self.assertRaises(up.UpdateError):
                    self.item.install()
            launch.assert_not_called()
            self.assertFalse(up.busy())
            self.item.install()
            launch.assert_called_once()
            self.item.path.write_bytes(self.raw[::-1])
            with self.assertRaises(up.UpdateError):
                self.item.install()
            launch.assert_called_once()

    @unittest.skipUnless(os.name=="nt","Windows only")
    def test_real_windows_refuses_unsigned_fixture(self):
        path = self.base/"fixture with spaces.exe"
        path.write_bytes(self.raw)
        with self.assertRaises(up.UpdateError):
            up.verify_windows(path,self.channel.signer,"99.0.1")

    def test_desktop_default_no_request_and_opt_in(self):
        import tkinter as tk
        from scs.hub import Home
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        ui = Home(root).updates
        with patch.object(ui,"check") as check:
            ui.scheduled()
            check.assert_not_called()
            self.channel.save()
            ui.show()
            self.assertEqual(ui.fields(),self.channel)
            exported = self.base/"public.json"
            with patch("scs.update_ui.filedialog.asksaveasfilename",return_value=str(exported)):
                ui.export()
                self.assertEqual(set(up.read_json(exported)),{"repo","signer"})
                with patch("scs.update_ui.filedialog.askopenfilename",return_value=str(exported)):
                    ui.load()
                self.assertFalse(ui.auto.get())
            self.assertFalse(up.Channel.load(exported).auto)
            ui.scheduled()
            check.assert_called_once_with(self.channel)
            ui.clear()
            self.assertIsNone(up.Channel.load())
