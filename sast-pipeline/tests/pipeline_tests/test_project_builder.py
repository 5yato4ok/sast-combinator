"""
Tests for the ``pipeline.project_builder`` module.

These tests exercise the high‑level flow for building a project
environment image and launching the builder container.  External side
effects such as interacting with Docker or the filesystem are
monkeypatched so the tests run deterministically without requiring a
Docker daemon.  The goal is to verify that the correct helper
functions are invoked with appropriate arguments and that the
returned metadata reflects the expected structure.

The ``pipeline`` package is made importable via the ``conftest``
fixture which adds the project root to ``sys.path``.
"""

import json
from pathlib import Path

import pipeline.docker_utils as du
import pipeline.project_builder as pb
import pytest


def make_dummy_analyzer_config(images=None, tmp_cfg_path="/tmp/fake_cfg.yaml"):
    """
    Create a simple dummy object to stand in for
    ``AnalyzersConfigHelper`` in project_builder tests.

    :param images: Optional iterable of image names returned by
        ``get_all_images``.  Defaults to an empty list.
    :param tmp_cfg_path: Path returned by ``prepare_pipeline_analyzer_config``.
    :return: An object with ``get_all_images`` and
        ``prepare_pipeline_analyzer_config`` methods.
    """
    class DummyCfg:
        def __init__(self, imgs, path):
            self.imgs = imgs
            self.cfg_path = path

        def get_all_images(self):
            return set(self.imgs)

        def prepare_pipeline_analyzer_config(self, languages, max_time_class, target_analyzers, pipeline_id=None):
            # ignore parameters and return a constant path
            return self.cfg_path

    return DummyCfg(images or [], tmp_cfg_path)


class FakeDocker:
    """The Docker boundary of one builder run: what was asked of it, with the builder's report written back."""

    def __init__(self, monkeypatch, *, report=None, interrupted=False):
        self.report, self.interrupted = report, interrupted
        self.built, self.ran, self.deleted, self.cleaned = [], [], [], []
        monkeypatch.setattr(du, "build_image", self._build)
        monkeypatch.setattr(du, "run_container", self._run)
        monkeypatch.setattr(du, "delete_image_if_exist", self.deleted.append)
        monkeypatch.setattr(du, "cleanup_pipeline_containers", self.cleaned.append)

    def _build(self, *, iid_file, **kwargs):
        self.built.append(kwargs)
        Path(iid_file).write_text("sha256:builder")

    def _run(self, *, volumes, **kwargs):
        if self.interrupted:
            raise KeyboardInterrupt
        self.ran.append({"volumes": volumes, **kwargs})
        if self.report is not None:
            output = next(host for host, container in volumes.items() if container == "/shared/output")
            (Path(output) / "launch_description.json").write_text(json.dumps(self.report))


@pytest.fixture
def configure(tmp_path):
    """Run ``configure_project_run_analyses`` on a project of this test's own."""
    script = tmp_path / "project_config.sh"
    script.write_text("export PROJECT_PATH=/workspace\n")
    context_dir = tmp_path / "context"
    context_dir.mkdir()
    analyzers = tmp_path / "analyzers_out.yaml"
    analyzers.write_text("analyzers: []\n")

    def run(*, images=(), **options):
        return pb.configure_project_run_analyses(**{
            "script_path": str(script),
            "output_dir": str(tmp_path / "out"),
            "languages": ["python"],
            "analyzer_config": make_dummy_analyzer_config(images, str(analyzers)),
            "dockerfile_path": "Dockerfile",
            "context_dir": str(context_dir),
            "project_path": str(tmp_path / "project"),
            "pipeline_id": "pid",
            **options,
        })

    return run


def test_the_builder_runs_the_image_just_built_on_the_projects_own_folder(monkeypatch, tmp_path, configure):
    docker = FakeDocker(monkeypatch, report={"project_path": "/workspace/demo", "launched_analyzers": ["semgrep"]})

    result = configure(image_name="builder-img", version={"type": "GIT_HASH", "version": "1.2.3"}, log_level="WARNING")

    [built], [ran] = docker.built, docker.ran
    assert built["image_name"] == "builder-img"
    assert ran["image"] == "sha256:builder"
    assert ran["volumes"][str(tmp_path / "project")] == "/workspace"
    env = ran["env"]
    assert (env["FORCE_REBUILD"], env["LOG_LEVEL"], env["PROJECT_VERSION"], env["PIPELINE_ID"]) == (
        "0", "WARNING", "1.2.3", "pid")
    assert docker.deleted == []
    assert result["is_correct"] is True
    assert Path(result["output_dir"]).parent == tmp_path / "out"
    assert (result["project_path"], result["trim_path"]) == (str(tmp_path / "project" / "demo"), "/workspace/demo")


def test_the_outcomes_of_the_builder_and_of_agent_analyzers_are_returned_together(monkeypatch, configure):
    in_builder = {"name": "semgrep", "status": "success"}
    by_agent = {"name": "agent-security", "status": "missing_result", "degraded": True}
    FakeDocker(monkeypatch, report={"project_path": "/workspace", "analyzer_outcomes": [in_builder]})
    monkeypatch.setattr(pb.agent_bridge_runner, "run_agent_bridge_analyzers", lambda **kwargs: [by_agent])

    assert configure(bridge_client=object())["analyzer_outcomes"] == [in_builder, by_agent]


def test_a_missing_project_script_is_refused_before_anything_is_built(monkeypatch, tmp_path, configure):
    docker = FakeDocker(monkeypatch)

    with pytest.raises(FileNotFoundError):
        configure(script_path=str(tmp_path / "nope.sh"))

    assert docker.built == []


def test_a_forced_rebuild_reaches_the_builder(monkeypatch, configure):
    docker = FakeDocker(monkeypatch)

    configure(force_rebuild=True)

    assert docker.ran[0]["env"]["FORCE_REBUILD"] == "1"


def test_rebuilding_images_deletes_the_analyzers_and_the_builder(monkeypatch, configure):
    docker = FakeDocker(monkeypatch)

    configure(images=["i1", "i2"], image_name="builder", rebuild_images=True)

    assert sorted(docker.deleted) == ["builder", "i1", "i2"]


def test_an_interrupted_run_removes_its_containers(monkeypatch, configure):
    docker = FakeDocker(monkeypatch, interrupted=True)

    with pytest.raises(KeyboardInterrupt):
        configure()

    assert docker.cleaned == ["pid"]


def test_a_branch_is_built_by_its_name(monkeypatch, configure):
    docker = FakeDocker(monkeypatch)

    configure(version={"type": "GIT_BRANCH", "version": "develop"})

    assert docker.ran[0]["env"]["PROJECT_VERSION"] == "develop"


def _run_with_builder_report(monkeypatch, tmp_path, *, version, builder_launch_data):
    """
    Run ``configure_project_run_analyses`` with Docker faked at the ``docker_utils`` boundary.

    The fake builder writes ``builder_launch_data`` as its launch description. Returns the host project path,
    the keyword arguments the agent-bridge phase received, and the launch data the run returned.
    """
    host_project_path = tmp_path / "runs" / "pid"
    script = tmp_path / "project_config.sh"
    script.write_text("export PROJECT_PATH=/workspace\n")
    context_dir = tmp_path / "context"
    context_dir.mkdir()
    analyzers_cfg = tmp_path / "analyzers_out.yaml"
    analyzers_cfg.write_text("analyzers: []\n")

    def fake_build_image(*, iid_file=None, **kwargs):
        Path(iid_file).write_text("sha256:builder")

    def fake_run_container(*, volumes=None, **kwargs):
        output = next(host for host, container in volumes.items() if container == "/shared/output")
        (Path(output) / "launch_description.json").write_text(json.dumps(builder_launch_data))

    bridge_calls = []

    def fake_run_agent_bridge_analyzers(**kwargs):
        bridge_calls.append(kwargs)
        return [{"name": "claude-full-security", "status": "success"}]

    monkeypatch.setattr(du, "build_image", fake_build_image)
    monkeypatch.setattr(du, "run_container", fake_run_container)
    monkeypatch.setattr(pb.agent_bridge_runner, "run_agent_bridge_analyzers", fake_run_agent_bridge_analyzers)

    result = pb.configure_project_run_analyses(
        script_path=str(script),
        output_dir=str(tmp_path / "out"),
        languages=["javascript"],
        analyzer_config=make_dummy_analyzer_config(tmp_cfg_path=str(analyzers_cfg)),
        dockerfile_path="Dockerfile",
        context_dir=str(context_dir),
        project_path=str(host_project_path),
        version=version,
        pipeline_id="pid",
        bridge_client=object(),
    )
    [bridge_call] = bridge_calls
    return host_project_path, bridge_call, result


def test_uploaded_archive_run_gives_agent_bridge_the_host_source_root(monkeypatch, tmp_path):
    """An uploaded-archive version is copied to the root of the builder's /workspace mount, so the builder
    reports ``project_path`` as exactly "/workspace". Agent-bridge analyzers run on the host and must
    receive the host directory holding those sources, not the container path."""
    extracted = tmp_path / "extracted"
    (extracted / "apps" / "catalog").mkdir(parents=True)
    (extracted / "package.json").write_text('{"name": "nx-tools"}')
    (extracted / "apps" / "catalog" / "server.js").write_text("require('http')")

    host_project_path, bridge_call, result = _run_with_builder_report(
        monkeypatch, tmp_path,
        version={"type": "FILE_HASH", "version": "9b80c6c7", "extracted_root": str(extracted)},
        builder_launch_data={"project_path": "/workspace", "launched_analyzers": ["semgrep"]},
    )

    assert bridge_call["project_path"] == str(host_project_path)
    assert (Path(bridge_call["project_path"]) / "package.json").is_file()
    assert result["project_path"] == str(host_project_path)
    assert result["trim_path"] == "/workspace"


def test_git_version_run_gives_agent_bridge_the_host_checkout_subdirectory(monkeypatch, tmp_path):
    """A Git version is cloned into a subdirectory of the /workspace mount. The agent-bridge analyzers and the
    persisted launch data get that subdirectory under the host project path; a container path that merely
    starts with the same letters, such as /workspaces, is not a path inside the mount and stays as it is."""
    host_project_path, bridge_call, result = _run_with_builder_report(
        monkeypatch, tmp_path,
        version={"type": "GIT_BRANCH", "version": "main"},
        builder_launch_data={
            "project_path": "/workspace/dev_myapp",
            "launched_analyzers": ["semgrep"],
            "analyzer_outcomes": [{
                "name": "semgrep",
                "status": "success",
                "messages": [{"text": "scanned /workspace/dev_myapp/src; cache in /workspaces/x"}],
            }],
        },
    )

    assert bridge_call["project_path"] == f"{host_project_path}/dev_myapp"
    assert result["project_path"] == f"{host_project_path}/dev_myapp"
    assert result["trim_path"] == "/workspace/dev_myapp"
    [semgrep] = [outcome for outcome in result["analyzer_outcomes"] if outcome["name"] == "semgrep"]
    assert semgrep["messages"][0]["text"] == f"scanned {host_project_path}/dev_myapp/src; cache in /workspaces/x"
