import unittest
from ananta.telegram_pair import find_chat

class PairTest(unittest.TestCase):
    def setUp(self):
        self.code="test-long-pair-code"
        self.now=2000000
    def update(self,chat=123,kind="private",date=None,text=None):
        return {"message":{"chat":{"id":chat,"type":kind},"from":{"id":chat,"is_bot":False},
          "date":self.now if date is None else date,"text":"/pair "+self.code if text is None else text}}
    def test_private_exact(self):
        self.assertEqual(find_chat([self.update()],self.code,self.now),123)
    def test_wrong_or_group_or_old(self):
        for u in [self.update(text="/pair wrong"),self.update(kind="group"),self.update(date=self.now-86401)]:
            with self.assertRaises(ValueError): find_chat([u],self.code,self.now)
    def test_ambiguous(self):
        with self.assertRaises(ValueError): find_chat([self.update(),self.update(chat=456)],self.code,self.now)
    def test_repeat_same_chat(self):
        self.assertEqual(find_chat([self.update(),self.update()],self.code,self.now),123)

    def test_command_spacing_and_suffix(self):
        self.assertEqual(find_chat([self.update(text=" /pair@AnantaSkyBot  "+self.code+"  ")],self.code,self.now),123)
