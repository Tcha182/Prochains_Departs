"""Runs blocking work (network, subprocess) away from the UI thread."""

import logging

from PyQt5.QtCore import QObject, QThread, pyqtSignal

from models import UserError

log = logging.getLogger("departs.tasks")


class _Task(QThread):
    """One call of `work`, then `on_done(result, error)` on the UI thread."""

    _finished_with = pyqtSignal(object, object)

    def __init__(self, work, on_done, parent):
        super().__init__(parent)
        self._work = work
        self._on_done = on_done
        # This object lives on the UI thread, so the slot runs there.
        self._finished_with.connect(self._deliver)

    def run(self):
        self._finished_with.emit(*call(self._work))

    def _deliver(self, result, error):
        self._on_done(result, error)


def call(work):
    """(result, None), or (None, UserError) with a message fit for the screen."""
    try:
        return work(), None
    except UserError as e:
        return None, e
    except Exception as e:
        log.exception("unexpected error in a background task")
        return None, UserError(f"Erreur inattendue: {e}")


class TaskRunner(QObject):
    """Starts tasks, and keeps each one alive until it is done."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._tasks = set()
        self._closed = False

    def run(self, work, on_done) -> None:
        """Call `work()` on its own thread, then `on_done(result, error)`:
        exactly one of the two is set, unless `work` returns None."""
        if self._closed:
            return  # a delayed call firing after close
        task = _Task(work, on_done, self)
        self._tasks.add(task)
        task.finished.connect(lambda: self._forget(task))
        task.start()

    def _forget(self, task) -> None:
        self._tasks.discard(task)
        task.deleteLater()

    def shutdown(self) -> None:
        """Wait for running tasks: Qt aborts the process if a thread is
        destroyed while running. Their results are dropped."""
        self._closed = True
        for task in list(self._tasks):
            task._on_done = lambda result, error: None
            task.wait(3000)
