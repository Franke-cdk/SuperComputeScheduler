"""Disposable loopback pool with separate principals. No machine-wide service or SSH changes."""
import os
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from scs import pool
from scs.common import Problem, atomic_json, read_json
from scs.core import Core
from scs.sdk import Client
from scs.server import Server

BUDGET = dict(cpu=1,ram_mb=256,scratch_mb=64)


class PoolTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = pool.initialize(self.base/"controller")
        self.core = Core(self.root)
        self.addCleanup(self.core.close)
        server = Server(("localhost",0),self.core)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        def make(path, state):
            return Client(f"http://localhost:{server.server_port}",read_json(self.root/path)["token"],self.base/state)
        self.a, self.b = make("client.json","sender"), make("connections/peer.json","receiver")
        self.admin = make("admin.json","admin")
        self.one, self.two = self.a.peers("join")["code"], self.b.peers("join")["code"]

    def give(self, sender, worker, code, kind):
        state = sender.peers("request",peer=code,kind=kind)
        row = next(g for g in state["grants"] if g["kind"]==kind and g["direction"]=="out")
        worker.peers("approve",ticket=row["ticket"],minutes=5)
        return row["ticket"]

    def pair(self, sender, worker, code):
        ticket = self.give(sender,worker,code,"compute")
        self.give(sender,worker,code,"storage")
        sender.select_peer(code)
        return ticket

    def link(self, client):
        folder = client.state/"project"
        folder.mkdir()
        atomic_json(folder/"model.json",dict(points=51,length=2,source=1))
        link = client.link(folder)
        link.initialize("model.json")
        return link

    def test_denied_without_both_grants_and_no_admin_or_rebound_identity(self):
        with self.assertRaisesRegex(Problem,"pool_member_required"):
            self.admin.peers("join")
        with self.assertRaisesRegex(Problem,"pool_device_mismatch"):
            Client(self.a.url,self.a.token,self.base/"other").peers("join")
        with self.assertRaisesRegex(Problem,"pool_device_mismatch"):
            Client(self.a.url,self.a.token,self.base/"other").queue()
        with self.assertRaisesRegex(Problem,"pool_peer_unavailable"):
            self.a.peers("request",peer=self.one,kind="compute")
        row = self.a.peers("request",peer=self.two,kind="ssh")["grants"][0]
        with self.assertRaisesRegex(Problem,"pool_decision_denied"):
            self.a.peers("approve",ticket=row["ticket"],minutes=1)
        self.b.peers("deny",ticket=row["ticket"])
        self.give(self.a,self.b,self.two,"compute")
        with self.assertRaisesRegex(Problem,"pool_grants_required"):
            self.a.select_peer(self.two)
        with self.assertRaisesRegex(Problem,"pool_grants_required"):
            self.link(self.a).inspect()
        self.assertEqual(self.a.queue(),[])

    def test_workbench_lists_and_linked_example(self):
        import tkinter as tk
        from scs.gui import Window
        self.pair(self.a,self.b,self.two)
        root = tk.Tk()
        root.withdraw()
        ui = Window(root,client=self.a,settings=self.a.state/"desktop.json")
        self.addCleanup(ui.close)
        page = ui.sharing
        ui.tabs.select(page)
        page.show(self.a.peers())
        page.render(self.a.resources())
        self.assertTrue(page.available)
        self.assertTrue(page.chart.find_all())
        table = page.tables["out"]
        self.assertEqual(len(table.get_children()),2)
        self.assertEqual({table.set(i,"offer") for i in table.get_children()},{"当前未接单"})
        self.b.request("POST","/v1/pool/pull",BUDGET)
        page.show(self.a.peers())
        self.assertEqual({table.set(i,"offer") for i in table.get_children()},
                         {"CPU 1/1 · 内存 256/256 MB","暂存 64/64 MB"})
        table.selection_set(table.get_children()[0])
        page.sample()
        until = time.monotonic()+6
        while "submit" in ui.busy and time.monotonic()<until:
            root.update()
            time.sleep(.02)
        self.assertEqual(ui.tabs.select(),str(ui.linked),ui.notice.get())
        self.assertEqual(ui.linked.link.inspect()["spec"]["params"]["peer"],self.two)
        self.b.request("POST","/v1/pool/pull",dict(BUDGET,ram_mb=128))
        with patch("tkinter.messagebox.askyesno",return_value=False) as ask:
            ui.linked.check()
            until = time.monotonic()+6
            while "submit" in ui.busy and time.monotonic()<until:
                root.update()
                time.sleep(.02)
            ask.assert_called_once()
            message = ask.call_args.args[1]
            self.assertIn("内存申请超过", message)
            self.assertIn("内存 128/128 MB", message)
            self.assertIn("最低 4 MB", message)
            self.assertIn("仍可排队", message)
        self.assertFalse(self.a.queue())
        page.show(self.b.peers())
        self.assertEqual(len(page.tables["in"].get_children()),2)

    def test_wait_revoke_and_bound_leases(self):
        ticket = self.pair(self.a,self.b,self.two)
        job = self.link(self.a).submit()
        with self.core.lock:
            self.core.tick()
        self.assertEqual(job.status()["reason"], "pool_not_offering")
        self.assertIsNone(job.status()["eta"]["estimated_start"])
        self.assertFalse(self.core.processes)
        self.assertIsNone(self.b.request("POST","/v1/pool/pull",dict(BUDGET,ram_mb=128))["task"])
        task = self.b.request("POST","/v1/pool/pull",BUDGET)["task"]
        self.assertEqual(set(task),{"id","nonce","model","resources"})
        self.assertNotIn(task["nonce"],str(self.a.queue()))
        self.assertNotIn(self.a.device,str(self.b.peers()))
        self.assertEqual(self.b.queue()[0]["inputs"],[])
        self.assertIsNone(self.b.request("POST","/v1/pool/pull",BUDGET)["task"])
        response = dict(id=job.id,nonce=task["nonce"],values=[0]*51)
        with self.assertRaisesRegex(Problem,"pool_lease_invalid"):
            self.a.request("POST","/v1/pool/finish",response)
        with self.assertRaisesRegex(Problem,"pool_result_invalid"):
            self.b.request("POST","/v1/pool/finish",response)
        self.b.peers("revoke", ticket=ticket)
        with self.assertRaisesRegex(Problem,"pool_lease_invalid"):
            self.b.request("POST","/v1/pool/finish",response)
        self.assertEqual(job.status()["state"],"interrupted")
        self.assertFalse(self.core.pool.leases)

    def test_capacity_reason_matches_actual_admission_and_no_target_leak(self):
        from scs.desktop import estimate, queue_hint
        self.pair(self.a,self.b,self.two)
        link = self.link(self.a)
        preview = link.inspect()
        self.assertEqual(preview["scratch_plan"]["minimum_scratch_mb"],4)
        self.assertEqual(preview["report"]["reason"],"pool_not_offering")
        self.assertEqual(self.a.queue(),[])
        self.assertFalse(self.core.pool.leases)
        job = link.submit(reviewed=preview)
        for offered,reason,word in ((dict(BUDGET,ram_mb=128),"pool_ram_limit","内存"),
                                    (dict(BUDGET,scratch_mb=4),"pool_scratch_limit","暂存")):
            self.assertIsNone(self.b.request("POST","/v1/pool/pull",offered)["task"])
            report = link.inspect()["report"]
            self.assertEqual((report["state"],report["reason"]),("waiting",reason))
            self.assertEqual(report["peer_capacity"]["offered"],offered)
            self.assertEqual(report["peer_capacity"]["available"],offered)
            for view in (job.status(), self.a.queue()[0]):
                self.assertEqual(view["eta"]["constraint"],reason)
                self.assertEqual(view["reason"],reason)
                self.assertEqual(view["eta"]["queue_position"],1)
                self.assertIsNone(view["eta"]["estimated_start"])
                self.assertIsNone(view["eta"]["completion_range"])
                self.assertIn(word,queue_hint(view))
                self.assertIn(word,estimate(view))
            with self.core.lock:
                self.core.tick()
                self.assertEqual(self.core.jobs[job.id]["reason"],reason)
            other = self.b.queue()[0]
            self.assertEqual(other["reason"],"pool_waiting")
            self.assertEqual(other["eta"]["constraint"],"pool_waiting")
            self.assertNotIn("peer_capacity",other)
            self.assertNotIn(self.two,str(other))
        self.b.request("POST","/v1/pool/stop",{})
        self.assertEqual(job.status()["reason"],"pool_not_offering")
        task = self.b.request("POST","/v1/pool/pull",BUDGET)["task"]
        self.assertEqual(task["id"],job.id)
        self.assertEqual(job.status()["state"],"running")

    def test_leases_busy_released_and_global_queue_priority(self):
        self.pair(self.a,self.b,self.two)
        link = self.link(self.a)
        self.b.request("POST","/v1/pool/pull",BUDGET)
        report = link.inspect()["report"]
        self.assertEqual(report["state"],"ready")
        self.assertIsNone(report["peer_capacity"]["reason"])
        first = link.submit()
        self.assertEqual(first.status()["reason"],"pool_awaiting_pull")
        self.b.request("POST","/v1/pool/pull",BUDGET)
        second = link.submit()
        self.assertEqual(second.status()["reason"],"pool_busy")
        self.assertEqual(link.inspect()["report"]["peer_capacity"]["available"],dict.fromkeys(BUDGET,0))
        self.assertIsNone(self.b.request("POST","/v1/pool/pull",BUDGET)["task"])
        with self.core.lock:
            self.core.config["users"]["demo"]["max_running"] = 1
        report = link.inspect()["report"]
        self.assertEqual(report["reason"],"user_concurrency_limit")
        self.assertEqual(report["peer_capacity"]["reason"],"pool_busy")
        self.assertEqual(second.status()["reason"],"user_concurrency_limit")
        first.cancel()
        self.assertEqual(second.status()["reason"],"pool_awaiting_pull")
        self.assertEqual(link.inspect()["report"]["peer_capacity"]["available"],BUDGET)
        self.assertEqual(self.b.request("POST","/v1/pool/pull",BUDGET)["task"]["id"],second.id)

    def test_scoped_capacity_preflight_old_coordinator_and_expiry(self):
        cpu = self.give(self.a,self.b,self.two,"compute")
        self.give(self.a,self.b,self.two,"ssh")
        self.b.request("POST","/v1/pool/pull",BUDGET)
        rows = {row["kind"]:row for row in self.a.peers()["grants"]}
        self.assertEqual(rows["compute"]["available"],dict(cpu=1,ram_mb=256))
        self.assertNotIn("available",rows["ssh"])
        self.assertNotIn("offered",rows["ssh"])
        self.assertTrue(all("available" not in row for row in self.b.peers()["grants"]))
        self.give(self.a,self.b,self.two,"storage")
        self.a.select_peer(self.two)
        link = self.link(self.a)
        old = self.a.peers()
        for grant in old["grants"]:
            grant.pop("available",None)
        with patch.object(self.a,"peers",return_value=old):
            report = link.inspect()["report"]
        self.assertEqual(report["reason"],"pool_waiting")
        self.assertIsNone(report["peer_capacity"]["available"])
        with self.core.lock:
            self.core.pool.sweep(time.time()+pool.OFFER_SECONDS+1)
        self.assertEqual(link.inspect()["report"]["reason"],"pool_not_offering")
        self.b.peers("revoke",ticket=cpu)
        self.assertEqual(link.inspect()["report"]["state"],"blocked")
        with self.assertRaisesRegex(Problem,"pool_grants_required"):
            link.submit()
        self.assertFalse(self.a.queue())

    def test_direct_sdk_preview_and_hard_bounds(self):
        self.pair(self.a,self.b,self.two)
        source = self.base/"source"
        atomic_json(source/"model.json",dict(length=2,source=1,points=51))
        def preview(**limits):
            return self.a.preflight(source,software="model-solve",version="pool-1",
                params={"entry":"model.json","peer":self.two},resources=dict(BUDGET,**limits))
        for req,reason in ((dict(ram_mb=64),"pool_invalid_ram_mb"),(dict(scratch_mb=1),"pool_invalid_scratch_mb"),
                           (dict(cpu=2),"pool_single_cpu")):
            report = preview(**req)
            self.assertEqual((report["state"],report["reason"]),("blocked",reason))
        self.b.request("POST","/v1/pool/pull",dict(BUDGET,scratch_mb=16))
        self.assertEqual(preview()["reason"],"pool_scratch_limit")
        self.assertEqual(preview(scratch_mb=16)["state"],"ready")
        self.assertFalse(self.core.pool.leases)
        self.assertFalse(self.a.queue())

    @unittest.skipUnless(os.name=="nt","Windows process ceilings")
    def test_two_workbenches_request_approve_execute_and_collect(self):
        import tkinter as tk
        from scs.gui import Window
        root = tk.Tk()
        root.withdraw()
        other = tk.Toplevel(root)
        other.withdraw()
        errors = []
        root.report_callback_exception = lambda *args:errors.append(args[0].__name__)
        a = Window(root,client=self.a,settings=self.a.state/"desktop.json")
        self.addCleanup(a.close)
        b = Window(other,client=self.b,settings=self.b.state/"desktop.json")
        self.addCleanup(b.close)
        x,y = a.sharing,b.sharing
        def until(predicate,timeout=8):
            end = time.monotonic()+timeout
            while not predicate() and time.monotonic()<end and not errors:
                root.update()
                time.sleep(.02)
            self.assertFalse(errors)
            self.assertTrue(predicate(),(a.notice.get(),b.notice.get(),x.note.get(),y.note.get()))
        for page in (x,y):
            page.window.tabs.select(page)
            page.show(page.window.client.peers("join"))
        until(lambda:x.available and y.available and "peers" not in a.busy|b.busy)
        x.target.set(y.code)
        for kind in ("算力","任务暂存"):
            x.option.set(kind)
            x.request.invoke()
            until(lambda:"peers" not in a.busy)
        y.tabs.select(1)
        until(lambda:"peers" not in b.busy)
        y.call("list")
        until(lambda:len(y.rows)==2 and "peers" not in b.busy)
        with patch("tkinter.messagebox.askyesno",return_value=True):
            for ticket in list(y.rows):
                y.tables["in"].selection_set(ticket)
                y.decisions["approve"].invoke()
                until(lambda:y.rows[ticket]["state"]=="approved" and "peers" not in b.busy)
            y.start.invoke()
            self.assertIsNotNone(y.service,y.note.get())
            self.addCleanup(y.service.stop)
            until(lambda:"peers" not in a.busy)
            x.call("list")
            until(lambda:all(r["state"]=="approved" for r in x.rows.values()) and "peers" not in a.busy)
            x.tables["out"].selection_set(next(iter(x.rows)))
            x.use.invoke()
            until(lambda:self.a.selected_peer==self.two and "peers" not in a.busy)
            x.sample()
            until(lambda:a.tabs.select()==str(a.linked) and "submit" not in a.busy)
            a.linked.check()
            until(lambda:a.linked.identifier and a.destinations.items[a.linked.identifier].get("delivered"),25)
        key = a.linked.identifier
        self.assertTrue(self.a.job(key).verify_results()["ok"])
        self.assertAlmostEqual(read_json(a.linked.link.result_dir/key/"result.json")["max_u"],.5)
        y.start.invoke()
        until(lambda:not y.service.thread.is_alive())

    def test_expiry_invalid_model_and_no_arbitrary_code(self):
        self.pair(self.a,self.b,self.two)
        link = self.link(self.a)
        report = self.a.request("POST","/v1/preflight",dict(software="python-trusted",version="pool-1",mode="batch",
                                resources={},toolboxes=[],estimated_seconds=10,file_count=1,input_bytes=10))
        self.assertEqual((report["state"],report["reason"]),("blocked","pool_solver_only"))
        with self.assertRaisesRegex(Problem,"pool_solver_only"):
            self.a.request("POST","/v1/jobs",dict(id=uuid.uuid4().hex,
                           software="python-trusted",version="pool-1",mode="batch"))
        path = link.root/"model.json"
        original = read_json(path)
        atomic_json(path,dict(original,command="disallowed"))
        with self.assertRaisesRegex(Problem,"invalid_pool_model"):
            link.inspect()
        atomic_json(path,original)
        job = link.submit()
        with self.core.lock:
            self.core.pool.sweep(time.time()+301)
        self.assertEqual(job.status()["state"],"interrupted")
        self.assertTrue(all(g["state"]=="expired" for g in self.a.peers()["grants"]))

    @unittest.skipUnless(os.name=="nt","Windows process ceilings")
    def test_two_way_real_solver_then_pause_and_private_results(self):
        for sender,worker,code in ((self.a,self.b,self.two),(self.b,self.a,self.one)):
            self.pair(sender,worker,code)
            link = self.link(sender)
            service = worker.contribute(**BUDGET,minutes=3)
            try:
                result = link.run(timeout=20)
                self.assertEqual(read_json(result/"result.json")["execution"],"peer")
                self.assertAlmostEqual(read_json(result/"result.json")["center_grid_value"],0.5)
                self.assertTrue(sender.job(result.name).verify_results()["ok"])
                self.assertTrue((result/"solution.csv").is_file())
                self.assertTrue((result/"model.json").is_file())
            finally:
                service.stop()
            self.assertEqual(service.finished,1)
            self.assertEqual(service.status,"stopped")
            self.assertFalse(list(service.directory.glob("task-*")))
            self.assertEqual(worker.resources()["pool"]["online"],0)
            with self.assertRaisesRegex(Problem,"job_not_found"):
                worker.job(result.name).status()

    def test_budget_pressure_and_stale_lease(self):
        self.pair(self.a,self.b,self.two)
        with patch("scs.contributor.capacity",return_value={"limit":dict(BUDGET,scratch_mb=0)}):
            with self.assertRaisesRegex(Problem,"pool_capacity_unavailable"):
                self.b.contribute(**BUDGET,minutes=3)
        job = self.link(self.a).submit()
        self.b.request("POST","/v1/pool/pull",BUDGET)
        with self.core.lock:
            self.core.pool.sweep(time.time()+40)
        self.assertEqual(job.status()["reason"],"pool_lease_expired")
        self.assertFalse(self.a.resources()["pool"]["online"])
