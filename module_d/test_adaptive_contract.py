"""Public D contract, re-run against the adaptive controller.

The team's contract suite lives in test_contract.py; subclassing it with a different
factory means we test the new controller against exactly the same expectations.
"""

import unittest

from .adaptive import build_adaptive_controller
from .test_contract import PublicControllerContractTests


class AdaptiveControllerContractTests(PublicControllerContractTests):
    make_controller = staticmethod(build_adaptive_controller)


if __name__ == "__main__":
    unittest.main()
