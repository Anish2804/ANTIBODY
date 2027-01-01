"""Find, repair and check errors of a text classifier trained on any labelled dataset.

The same algorithms run in the browser (``web/src/lab``). Both are held to one fixture by
``tests/test_workbench.py`` and ``web/tests/lab.spec.ts``.
"""

from antibody.workbench.datasets import Dataset, DatasetError, Record
from antibody.workbench.experiment import Experiment, Settings
from antibody.workbench.gate import Limits

__all__ = ["Dataset", "DatasetError", "Experiment", "Limits", "Record", "Settings"]
