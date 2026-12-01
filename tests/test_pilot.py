import unittest
from datetime import date
try:
    from ananta.pilot import parse_trip
except ModuleNotFoundError:
    parse_trip=None

@unittest.skipUnless(parse_trip is not None,'requires PostgreSQL client')
class PilotInputs(unittest.TestCase):
    def test_valid(self):
        h=parse_trip('{"origin":"blr","destination":"del","departure":"2027-01-23"}',date(2027,1,1))
        self.assertEqual(h.origin,"BLR")
        self.assertEqual(h.deadline,date(2027,1,22))
        self.assertIsNone(h.target)
    def test_scope(self):
        for raw in ('{"origin":"BLR","destination":"GOI","departure":"2027-01-23"}',
                    '{"origin":"BLR","destination":"DEL","departure":"2027-04-23"}',
                    '{"origin":"BLR","destination":"DEL","departure":"2027-01-23","nonstop":"false"}'):
            with self.assertRaises(ValueError): parse_trip(raw,date(2027,1,1))
    def test_booked_after_deadline(self):
        h=parse_trip('{"origin":"BLR","destination":"DEL","departure":"2027-01-23"}',date(2027,1,23),False)
        self.assertEqual(h.departure,date(2027,1,23))
