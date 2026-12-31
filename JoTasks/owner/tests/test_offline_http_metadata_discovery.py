"""Include the standalone diagnostic tests in normal unittest discovery.

Only offline helpers and synthetic fixtures are loaded. This module does not
import the production provider adapter or create requests.
"""
from pathlib import Path
import sys
import unittest


def load_tests(loader, tests, pattern):
    root = Path(__file__).resolve().parents[1]
    directory = root / 'diagnostics' / 'offline_http_metadata'
    expected = (
        'test_response_metadata.py',
        'test_response_metadata_binding.py',
        'test_response_metadata_capture.py',
        'test_response_metadata_pipe.py',
    )
    if not all((directory / name).is_file() for name in expected):
        raise RuntimeError('OFFLINE_DIAGNOSTIC_TESTS_MISSING')
    # Use a separate loader so the regular suite's top-level directory is
    # unchanged. Standalone modules use local imports; restore sys.path after
    # discovery so other test modules do not resolve through this directory.
    original_path = sys.path[:]
    try:
        sys.path.insert(0, str(directory))
        suite = unittest.TestLoader().discover(
            start_dir=str(directory), pattern='test_*.py',
            top_level_dir=str(directory),
        )
        if suite.countTestCases() < 62:
            raise RuntimeError('OFFLINE_DIAGNOSTIC_TEST_DISCOVERY_INCOMPLETE')
        tests.addTests(suite)
        return tests
    finally:
        sys.path[:] = original_path
