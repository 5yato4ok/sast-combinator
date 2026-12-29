# ruff: noqa: INP001, S101

import os
import subprocess
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().parents[2] / "input_projects" / "default_imported_project_no_built.sh"


def _git(repo_dir: Path, *args: str, check: bool = True) -> str:
    result = subprocess.run(  # noqa: S603
        ["git", *args],
        cwd=repo_dir,
        check=check,
        text=True,
        capture_output=True,
    )
    return result.stdout.strip()


def _configure_git_identity(repo_dir: Path) -> None:
    _git(repo_dir, "config", "user.email", "test@example.com")
    _git(repo_dir, "config", "user.name", "Test User")


def _commit_file(repo_dir: Path, file_name: str, content: str, message: str) -> str:
    (repo_dir / file_name).write_text(content, encoding="utf-8")
    _git(repo_dir, "add", file_name)
    _git(repo_dir, "commit", "-m", message)
    return _git(repo_dir, "rev-parse", "HEAD")


def _run_script(
    project_root: Path,
    repo_url: str,
    project_name: str,
    project_version: str,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.update(
        {
            "REPO_URL": repo_url,
            "PROJECT_NAME": project_name,
            "PROJECT_VERSION": project_version,
            "FORCE_REBUILD": "0",
        }
    )
    return subprocess.run(  # noqa: S603
        ["bash", str(SCRIPT_PATH), str(project_root)],
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )


def test_project_version_branch_prefers_origin_when_local_branch_diverged(tmp_path):
    origin = tmp_path / "origin.git"
    seed_repo = tmp_path / "seed"
    builder_root = tmp_path / "builder-root"
    project_name = "demo"
    dev_dir = builder_root / project_name

    _git(tmp_path, "init", "--bare", str(origin))
    _git(tmp_path, "clone", str(origin), str(seed_repo))
    _configure_git_identity(seed_repo)
    _commit_file(seed_repo, "app.txt", "base\n", "base")
    _git(seed_repo, "branch", "-M", "main")
    _git(seed_repo, "push", "-u", "origin", "main")
    _git(origin, "symbolic-ref", "HEAD", "refs/heads/main")
    _git(seed_repo, "checkout", "-b", "feature")
    _commit_file(seed_repo, "app.txt", "feature-v1\n", "feature v1")
    _git(seed_repo, "push", "-u", "origin", "feature")

    _git(tmp_path, "clone", str(origin), str(dev_dir))
    _configure_git_identity(dev_dir)
    _git(dev_dir, "checkout", "-b", "feature", "origin/feature")
    local_only_commit = _commit_file(dev_dir, "app.txt", "local-only\n", "local only")

    updater_repo = tmp_path / "updater"
    _git(tmp_path, "clone", str(origin), str(updater_repo))
    _configure_git_identity(updater_repo)
    _git(updater_repo, "checkout", "feature")
    origin_new_commit = _commit_file(updater_repo, "app.txt", "origin-new\n", "origin new")
    _git(updater_repo, "push", "origin", "feature")

    result = _run_script(builder_root, str(origin), project_name, "feature")

    assert result.returncode == 0, f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    assert _git(dev_dir, "rev-parse", "HEAD") == origin_new_commit
    assert _git(dev_dir, "rev-parse", "HEAD") != local_only_commit


def test_project_version_explicit_commit_sha_uses_exact_sha(tmp_path):
    origin = tmp_path / "origin.git"
    seed_repo = tmp_path / "seed"
    builder_root = tmp_path / "builder-root"
    project_name = "demo"

    _git(tmp_path, "init", "--bare", str(origin))
    _git(tmp_path, "clone", str(origin), str(seed_repo))
    _configure_git_identity(seed_repo)
    target_commit = _commit_file(seed_repo, "app.txt", "commit-1\n", "commit 1")
    _commit_file(seed_repo, "app.txt", "commit-2\n", "commit 2")
    _git(seed_repo, "branch", "-M", "main")
    _git(seed_repo, "push", "-u", "origin", "main")
    _git(origin, "symbolic-ref", "HEAD", "refs/heads/main")

    result = _run_script(builder_root, str(origin), project_name, target_commit)
    dev_dir = builder_root / project_name

    assert result.returncode == 0, f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    assert _git(dev_dir, "rev-parse", "HEAD") == target_commit


def test_project_version_invalid_fails_with_error(tmp_path):
    origin = tmp_path / "origin.git"
    seed_repo = tmp_path / "seed"
    builder_root = tmp_path / "builder-root"

    _git(tmp_path, "init", "--bare", str(origin))
    _git(tmp_path, "clone", str(origin), str(seed_repo))
    _configure_git_identity(seed_repo)
    _commit_file(seed_repo, "app.txt", "base\n", "base")
    _git(seed_repo, "branch", "-M", "main")
    _git(seed_repo, "push", "-u", "origin", "main")
    _git(origin, "symbolic-ref", "HEAD", "refs/heads/main")

    result = _run_script(builder_root, str(origin), "demo", "no-such-version")

    assert result.returncode != 0
    assert "Can't resolve PROJECT_VERSION='no-such-version'" in result.stderr


def test_project_version_git_hash_local_only_commit_fails(tmp_path):
    origin = tmp_path / "origin.git"
    seed_repo = tmp_path / "seed"
    builder_root = tmp_path / "builder-root"
    project_name = "demo"
    dev_dir = builder_root / project_name

    _git(tmp_path, "init", "--bare", str(origin))
    _git(tmp_path, "clone", str(origin), str(seed_repo))
    _configure_git_identity(seed_repo)
    _commit_file(seed_repo, "app.txt", "base\n", "base")
    _git(seed_repo, "branch", "-M", "main")
    _git(seed_repo, "push", "-u", "origin", "main")
    _git(origin, "symbolic-ref", "HEAD", "refs/heads/main")

    _git(tmp_path, "clone", str(origin), str(dev_dir))
    _configure_git_identity(dev_dir)
    local_only_commit = _commit_file(dev_dir, "app.txt", "local-only\n", "local only")

    result = _run_script(
        builder_root,
        str(origin),
        project_name,
        local_only_commit,
    )

    assert result.returncode != 0
    assert f"Can't resolve PROJECT_VERSION='{local_only_commit}'" in result.stderr
