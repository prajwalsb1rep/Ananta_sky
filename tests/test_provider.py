from datetime import date
import unittest
from ananta.core import Hunt
from ananta.providers import parse_response

class ProviderValidation(unittest.TestCase):
    def setUp(self):
        self.hunt=Hunt("BLR","DEL",date(2027,1,23),date(2027,1,22),True)
        self.data={"search_parameters":{"currency":"INR","departure_id":"BLR","arrival_id":"DEL",
                 "outbound_date":"2027-01-23","type":2},
         "search_metadata":{"status":"Success","id":"fixture-id","google_flights_url":"https://www.google.com/travel/flights?tfs=fixture"},
         "best_flights":[{"price":4500,"flights":[{"departure_airport":{"id":"BLR","time":"2027-01-23 09:00"},
          "arrival_airport":{"id":"DEL"},"travel_class":"Economy","airline":"Indigo","flight_number":"6E 123"}]}]}
    def test_valid(self):
        offer=parse_response(self.data,self.hunt)
        self.assertEqual(offer.price,4500)
        self.assertEqual(offer.provider_search_id,"fixture-id")
        self.assertTrue(offer.source_url.startswith("https://www.google.com/"))
    def test_wrong_currency(self):
        self.data["search_parameters"]["currency"]="USD"
        with self.assertRaises(RuntimeError): parse_response(self.data,self.hunt)
    def test_wrong_trip_type(self):
        self.data["search_parameters"]["type"]=1
        with self.assertRaises(RuntimeError): parse_response(self.data,self.hunt)
    def test_wrong_date(self):
        self.data["search_parameters"]["outbound_date"]="2027-01-24"
        with self.assertRaises(RuntimeError): parse_response(self.data,self.hunt)
    def test_unsafe_link(self):
        self.data["search_metadata"]["google_flights_url"]="https://www.google.com.evil.example/travel/flights?tfs=x"
        self.assertIsNone(parse_response(self.data,self.hunt).source_url)
