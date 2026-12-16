import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import prindex

SEED = os.path.join(os.path.dirname(__file__), "..", "seeds", "snackible.tsv")


class SnackibleSeed(unittest.TestCase):
    def test_seed_resolves(self):
        ix = prindex.Index(os.path.join(tempfile.mkdtemp(), "p.json"))
        self.assertEqual(ix.add_catalog(open(SEED).read()), 28)
        ids = {r["prid"] for r in ix.lookup("snackible ragi chips", 10)}
        self.assertTrue({"481420", "557130", "677044"} <= ids)
        self.assertEqual(ix.lookup("snackible khakhra")[0]["prid"], "503309")


if __name__ == "__main__":
    unittest.main()
