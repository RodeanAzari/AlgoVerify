"""Settings for every test."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from pipeline.progress import PROGRESS_DIR_ENV


@pytest.fixture(autouse=True, scope="session")
def _progress_in_a_temporary_folder(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """Trials that tests run write their progress files here, never into the owner's
    ~/algoverify-data/progress (decision 0068)."""
    folder = tmp_path_factory.mktemp("progress")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv(PROGRESS_DIR_ENV, str(folder))
        yield folder
