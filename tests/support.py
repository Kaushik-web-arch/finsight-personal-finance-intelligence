import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

from src.transactions import FIELDS


class IsolatedTest(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / "test.db"
        self.enterContext(patch.dict(os.environ, {"FINANCE_DB": str(self.path)}))


def ledger(*rows):
    return pd.DataFrame(rows, columns=FIELDS)
