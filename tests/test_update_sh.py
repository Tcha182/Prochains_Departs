"""update.sh, against real git repositories."""

import os
import shutil
import subprocess

import pytest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "update.sh")

pytestmark = pytest.mark.skipif(os.name != "posix" or not shutil.which("git"),
                                reason="needs bash and git")


class Repos:
    """An `origin`, the checkout that pushes to it, and the Pi's clone."""

    def __init__(self, path):
        self.work, self.pi = path / "work", path / "pi"
        self.git(path, "init", "--quiet", "--bare", "-b", "main", "origin")
        self.git(path, "clone", "--quiet", "origin", "work")
        self.git(self.work, "checkout", "--quiet", "-B", "main")
        shutil.copy(SCRIPT, self.work / "update.sh")
        self.push("main")
        self.git(path, "clone", "--quiet", "origin", "pi")

    def git(self, cwd, *args):
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
             "-c", "commit.gpgsign=false", *args],
            cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()

    def push(self, *branches):
        self.git(self.work, "add", "-A")
        self.git(self.work, "commit", "--quiet", "--allow-empty", "-m", "x")
        for branch in branches:
            self.git(self.work, "push", "--quiet", "origin", f"HEAD:refs/heads/{branch}")
        return self.git(self.work, "rev-parse", "HEAD")

    def head(self):
        return self.git(self.pi, "rev-parse", "HEAD")

    def update(self):
        return subprocess.run(["bash", str(self.pi / "update.sh"), "--code-only"],
                              capture_output=True, text=True).returncode


@pytest.fixture
def repos(tmp_path):
    return Repos(tmp_path)


def test_follows_main_until_stable_exists(repos):
    latest = repos.push("main")
    assert repos.update() == 0 and repos.head() == latest


def test_then_follows_stable_only(repos):
    tested = repos.push("main", "stable")
    repos.push("main")  # tests not passed yet
    assert repos.update() == 0 and repos.head() == tested
    released = repos.push("main", "stable")
    assert repos.update() == 0 and repos.head() == released


def test_pi_already_ahead_of_stable_stays_put(repos):
    """The switch to stable must not fail, nor go back."""
    repos.push("main", "stable")
    ahead = repos.push("main")
    repos.git(repos.pi, "pull", "--quiet", "origin", "main")
    assert repos.update() == 0 and repos.head() == ahead


def test_other_branches_follow_their_own(repos):
    repos.push("test", "stable")
    repos.git(repos.pi, "fetch", "--quiet")
    repos.git(repos.pi, "checkout", "--quiet", "test")
    latest = repos.push("test")
    assert repos.update() == 0 and repos.head() == latest


def test_failures_are_reported(repos):
    before = repos.head()
    repos.push("main")
    shutil.move(repos.work.parent / "origin", repos.work.parent / "gone")
    assert repos.update() == 1 and repos.head() == before
