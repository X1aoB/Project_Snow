"""Finalize an already verified local build without repeating its contents or cleanup."""
from __future__ import annotations

import os
from pathlib import Path
from time import sleep


def finish_directory(staging: Path, target: Path) -> None:
    """Rename on the same filesystem. The builder owns any incomplete output on failure."""
    for delay in (0.05, 0.1, 0.2, 0.4, 0.8, None):
        # A different invocation can finish during the pause. Even a broken link
        # occupies the name. Never use replace(), remove a destination or copy.
        if os.path.lexists(target):
            raise FileExistsError(f"{target} already exists")
        try:
            staging.rename(target)
            return
        except PermissionError as exc:
            # Windows can still hold a handle to the very last verified file.
            # Fail immediately for unrelated filesystem errors and other platforms.
            if delay is None or getattr(exc, "winerror", None) not in (5, 32, 33):
                raise
            sleep(delay)
