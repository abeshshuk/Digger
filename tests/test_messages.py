"""Who banned or warned you, what they ask for, and words they want typed: real messages from Soulseek."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import messages as m  # noqa: E402

BANNED = ["you are banned", "Sorry, but you have been banned.", "you're banned until you share",
          "You will be unbanned when you share more", "lo bloqueo porque solo tiene mp3 o no comparte sus discos con los demas",
          "estás bloqueado", "du bist gesperrt", "tu es banni"]
WARNED = ["Please consider not being a leecher. Share your files, it is the spirit of Soulseek",
          "This is SoulSEEK, not SoulLEECH! Please share more files if you want to download",
          "you are not sharing anything", "your share is empty", "please share some files", "sharing is caring",
          "comparte algo por favor"]
NEITHER = ["I blocked out some time to dig", "compartir es vivir, gracias", "great share, thanks for sharing!",
           "could you share the flac?", "ur files are showing but when you go to d/l it says file not shared",
           "no esta bloqueado", "no problem my friend", "Banned in DC is a great track"]


class Bans(unittest.TestCase):
    def test_banned(self):
        for t in BANNED:
            self.assertTrue(m._BAN.search(t), t)

    def test_warned(self):
        for t in WARNED:
            self.assertTrue(m._WARN.search(t) or m._BAN.search(t), t)

    def test_friendly_messages_are_not_warnings(self):
        for t in NEITHER:
            self.assertFalse(m._BAN.search(t), t)
            self.assertFalse(m._WARN.search(t), t)


class Minimums(unittest.TestCase):
    def test_files_and_folders(self):
        self.assertEqual(m.parse_requirement("Please share at least 1,010 files in 51 folders"), {"files": 1010, "folders": 51})
        self.assertEqual(m.parse_requirement("minimum 100 folders shared or you get banned"), {"files": 0, "folders": 100})

    def test_numbers_in_other_messages_dont_count(self):
        self.assertIsNone(m.parse_requirement("I have 300 tracks from that label"))
        self.assertIsNone(m.parse_requirement("thanks for the 12 files!"))



class TypeAWord(unittest.TestCase):
    def test_finds_the_word(self):
        self.assertEqual(m.asked_word("Hi! To be added to my list, type 'gimme' and wait"), "gimme")
        self.assertEqual(m.asked_word('reply with the word "download" to get access'), "download")

    def test_no_word(self):
        self.assertIsNone(m.asked_word("send me a message if you need anything"))
        self.assertIsNone(m.asked_word("thanks, enjoy the tracks"))


if __name__ == "__main__":
    unittest.main()
