"""Shared pytest configuration for the App test suite.

Some browser tests serve files from ThreadingHTTPServer. socketserver's default listen backlog is 5: a page that requests
its modules and data in parallel can overflow it when several browser workers run at once (pytest-xdist). Windows then
refuses the connection outright and Linux drops the SYN and retries after about a second; either way a test fails or waits
for reasons unrelated to the code under test. A deeper backlog is a test-only setting and changes no product behaviour.

Two more test-only settings save more than half of the time of the backend tests:
- unittest runs every async test in asyncio's debug mode, which keeps the call stack of each callback and asks the disk
  about every file in it. Those files do not change during a run.
- A password hash of production strength takes up to half a second. test_accounts_store.py checks the real strength.
"""
import linecache
import os
import socketserver

from backend.snow_app.accounts import keys

socketserver.TCPServer.request_queue_size = 128
linecache.checkcache = lambda filename=None: None
keys._SCRYPT = (4, 8, 1)


if os.name == "nt":
    import ctypes
    import pytest

    # Python's _wputenv deletes an empty entry when patch.dict restores
    # os.environ, even though Python still reports the original empty string.
    # Preserve the caller's exact Git overrides in this test process only.
    _empty_git_values = tuple(name for name, value in os.environ.items()
                              if name.startswith("GIT_CONFIG_VALUE_") and value == "")

    @pytest.hookimpl(trylast=True)
    def pytest_runtest_teardown(item, nextitem):
        for name in _empty_git_values:
            if os.environ.get(name) == "" and not ctypes.windll.kernel32.SetEnvironmentVariableW(name, ""):
                raise ctypes.WinError()
