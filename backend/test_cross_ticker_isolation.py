"""Cross-ticker isolation test entry point.

The original version imported backend.repair_contaminated_transcripts,
which does not exist, so it could never run. The maintained tests now
live in backend/tests/test_core_reliability.py (isolated in-memory DB,
deterministic fake embedder). This shim keeps the old path working:

    python -m backend.test_cross_ticker_isolation
"""

import unittest

from backend.tests.test_core_reliability import CoreReliabilityTests

if __name__ == "__main__":
    suite = unittest.TestSuite()
    suite.addTest(CoreReliabilityTests("test_cross_ticker_isolation"))
    suite.addTest(
        CoreReliabilityTests("test_mismatched_document_quarantined_and_never_searchable")
    )
    runner = unittest.TextTestRunner(verbosity=2)
    raise SystemExit(0 if runner.run(suite).wasSuccessful() else 1)
