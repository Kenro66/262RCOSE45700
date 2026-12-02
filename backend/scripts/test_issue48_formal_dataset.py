"""Regression tests against the actual frozen repository dataset."""
import hashlib
import tempfile
import unittest
from collections import Counter
from pathlib import Path

import issue48_formal_preflight as pre

ROOT = Path(__file__).resolve().parents[2]
DATASET = ROOT / "eval" / "issue44_formal28_review.jsonl"

EXPECTED_SHA = "1ca29d78fbd43aa9ea2e86365d4935c734b594c8404e08f1c60bc719ac11184a"
HISTORICAL_CRLF_SHA = "20e6a04ff8777ef8539068e935c54a1ef10881e23f38b9c7e76ba91861657712"


class FrozenDatasetTests(unittest.TestCase):

    def test_real_frozen_dataset(self):
        raw = DATASET.read_bytes()
        self.assertNotIn(b"\r", raw)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), EXPECTED_SHA)
        self.assertEqual(pre.FORMAL_SHA256, EXPECTED_SHA)

        rows = pre.read_formal(DATASET)
        self.assertEqual(len(rows), 30)
        self.assertEqual(
            [r["qid"] for r in rows],
            [f"F{i:03d}" for i in range(1, 31)]
        )
        self.assertEqual(
            Counter(r["category"] for r in rows),
            {
                "\u666e\u901a\u95ee\u7b54": 12,
                "\u6761\u4ef6\u8ffd\u95ee": 7,
                "\u56fd\u5bb6/\u65b9\u5411\u533a\u5206": 5,
                "\u8bc1\u636e\u4e0d\u8db3\u62d2\u7b54": 6,
            }
        )

    def test_reject_historical_crlf(self):
        raw = DATASET.read_bytes().replace(b"\n", b"\r\n")
        self.assertEqual(
            hashlib.sha256(raw).hexdigest(),
            HISTORICAL_CRLF_SHA
        )
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / DATASET.name
            path.write_bytes(raw)
            with self.assertRaisesRegex(ValueError, "SHA256 mismatch"):
                pre.read_formal(path)

    def test_reject_modified_content(self):
        original = DATASET.read_bytes()
        modified = original.replace(b"F001", b"X001", 1)
        self.assertNotEqual(original, modified)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / DATASET.name
            path.write_bytes(modified)
            with self.assertRaisesRegex(ValueError, "SHA256 mismatch"):
                pre.read_formal(path)


if __name__ == "__main__":
    unittest.main()
