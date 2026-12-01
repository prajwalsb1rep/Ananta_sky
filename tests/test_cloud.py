"""Real PostgreSQL transactions; mocked external provider/Telegram."""
import os
import unittest
from datetime import datetime,date,timedelta,timezone
from ananta.core import Hunt,Offer

@unittest.skipUnless(os.environ.get("ANANTA_TEST_LOCAL")=="1","requires disposable PostgreSQL")
class CloudTest(unittest.TestCase):
    def setUp(self):
        from ananta import cloud
        self.c=cloud; self.db=cloud.connect(); cloud.init(self.db)
        self.db.execute("TRUNCATE sky_alerts,sky_observations,sky_checks,sky_usage,sky_hunts,sky_model RESTART IDENTITY CASCADE")
        self.now=datetime(2027,1,1,6,tzinfo=timezone.utc)
        self.h=Hunt("BLR","DEL",date(2027,1,23),date(2027,1,22),True)
        self.sent=[]
    def tearDown(self): self.db.close()
    def run_tick(self,price,limit=10,sender=None,fail=False):
        def f(h):
            self.assertEqual(h.departure,self.h.departure)
            if fail: raise RuntimeError("provider failure")
            return Offer(price,"Indigo","6E 123",h.departure.isoformat()+" 09:00",0) if price else None
        class Model:
            def estimate(self,*args): return 5000,"fixture-model"
        return self.c.tick(self.db,fetcher=f,sender=sender or self.sent.append,clock=lambda:self.now,
                           limit=limit,model_factory=lambda db:Model())
    def test_end_to_end(self):
        hid=self.c.add(self.db,self.h,self.now)
        self.assertEqual(self.run_tick(7200)["observations"],1); self.assertFalse(self.sent)
        self.assertEqual(self.run_tick(4500)["checks"],0)
        self.now+=timedelta(days=1)
        self.assertEqual(self.run_tick(4500)["sent"],1)
        self.assertIn("INR 4,500",self.sent[0]); self.assertIn("2027-01-23",self.sent[0])
        row=self.db.execute("SELECT historical_estimate FROM sky_observations ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(row["historical_estimate"],5000)
        self.assertTrue(self.c.close(self.db,hid))
        self.now+=timedelta(days=1)
        self.assertEqual(self.run_tick(3000)["checks"],0)
    def test_quota(self):
        self.c.add(self.db,self.h,self.now); self.run_tick(7200,1)
        self.now+=timedelta(days=1)
        self.assertEqual(self.run_tick(4500,1)["checks"],0)
        self.assertEqual(self.db.execute("SELECT attempts FROM sky_usage").fetchone()["attempts"],1)
    def test_deadline_provider_failure(self):
        self.now=datetime(2027,1,22,6,tzinfo=timezone.utc)
        self.c.add(self.db,self.h,self.now)
        self.assertEqual(self.run_tick(None,fail=True)["sent"],1)
        self.assertIn("no current price is verified",self.sent[0])
        self.assertEqual(self.db.execute("SELECT status FROM sky_hunts").fetchone()["status"],"deadline_missed")
    def test_stale_alert(self):
        h=Hunt("BLR","DEL",self.h.departure,self.h.deadline,True,5000)
        self.c.add(self.db,h,self.now)
        def fail(msg): raise RuntimeError("delivery failed")
        self.assertEqual(self.run_tick(4500,sender=fail)["delivery_errors"],1)
        self.now+=timedelta(hours=7)
        self.assertEqual(self.run_tick(4500)["sent"],0)
        self.assertEqual(self.db.execute("SELECT status FROM sky_alerts").fetchone()["status"],"expired")
    def test_worker_lock(self):
        other=self.c.connect()
        try:
            other.execute("SELECT pg_advisory_lock(%s)",(self.c.LOCK,))
            self.assertEqual(self.run_tick(4500),{"status":"busy"})
        finally: other.close()
