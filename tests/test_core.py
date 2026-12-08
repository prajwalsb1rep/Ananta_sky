import unittest
from datetime import date, datetime, timezone
import sqlite3
from ananta.core import Hunt, Offer, choose_offer, decide
from ananta.__main__ import reserve, SCHEMA

class TestFareHunter(unittest.TestCase):
    def setUp(self):
        self.today=date(2027,1,1)
        self.hunt=Hunt("BLR","DEL",date(2027,1,23),date(2027,1,22),True)
        self.offer=Offer(4500,"Airline","A123","2027-01-23 10:00",0)
    def fixture(self,price,day="2027-01-23",cabin="Economy"):
        return {"price":price,"flights":[{"departure_airport":{"id":"BLR","time":day+" 10:00"},
         "arrival_airport":{"id":"DEL"},"travel_class":cabin,"airline":"Airline","flight_number":"A123"}]}
    def test_fixed_date_and_lowest(self):
        d={"search_metadata":{"status":"Success"},"best_flights":[self.fixture(5000),self.fixture(10,"2027-01-24")],
           "other_flights":[self.fixture(4500),self.fixture(100,cabin="Business")]}
        self.assertEqual(choose_offer(d,self.hunt).price,4500)
    def test_no_offers(self):
        self.assertIsNone(choose_offer({"search_metadata":{"status":"Success"}},self.hunt))
    def test_error_not_no_offers(self):
        with self.assertRaises(RuntimeError):
            choose_offer({"error":"quota"},self.hunt)
    def test_first_check_no_fake_signal(self):
        self.assertIsNone(decide(self.hunt,self.offer,None,self.today))
    def test_new_low(self):
        self.assertIsNotNone(decide(self.hunt,self.offer,5500,self.today))
        self.assertIsNone(decide(self.hunt,self.offer,4600,self.today))
    def test_deadline(self):
        self.assertIn("deadline",decide(self.hunt,self.offer,None,self.hunt.deadline))
    def test_target(self):
        h=Hunt("BLR","DEL",self.hunt.departure,self.hunt.deadline,True,4500)
        self.assertIn("target",decide(h,self.offer,None,self.today))
    def test_bad_date(self):
        with self.assertRaises(ValueError):
            self.hunt.validate(date(2027,1,24))
    def test_hard_quota(self):
        db=sqlite3.connect(":memory:"); db.row_factory=sqlite3.Row
        db.executescript(SCHEMA)
        db.execute("INSERT INTO hunts(origin,destination,departure,deadline,nonstop) VALUES ('BLR','DEL','2027-01-23','2027-01-22',1)")
        db.commit()
        now=datetime(2027,1,1,tzinfo=timezone.utc)
        self.assertTrue(reserve(db,1,1,now))
        self.assertFalse(reserve(db,1,1,now,force=True))
        self.assertEqual(db.execute("SELECT attempts FROM usage").fetchone()[0],1)
        db.close()

if __name__=="__main__":
    unittest.main()
