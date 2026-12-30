# ruff: noqa: INP001
"""Verify that the documented Quick start fragment works with a default model."""

from pathlib import Path
from shutil import copyfile
from subprocess import run
from sys import executable


def test_quick_start_config_validates(tmp_path: Path) -> None:
    """The CLI accepts the README fragment without patching its agent or plugin entries."""
    root = Path(__file__).resolve().parents[1]
    quick_start = (root / "README.md").read_text(encoding="utf-8").split("\n## Quick start\n", 1)[1]
    fragment = quick_start.split("```yaml\n", 1)[1].split("\n```", 1)[0]

    plugin_dir = tmp_path / "plugins" / "pull-request-plugin"
    plugin_dir.mkdir(parents=True)
    # Include sibling modules imported by the manifest entry points.
    for source in (root / "mindroom.plugin.json", *root.glob("*.py")):
        copyfile(source, plugin_dir / source.name)

    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        f"models:\n  default: {{provider: openai, id: example-model}}\n\n{fragment}\n",
        encoding="utf-8",
    )
    result = run(
        [executable, "-m", "mindroom.cli.main", "config", "validate", "--path", str(config_path)],
        cwd=tmp_path,
        env={"HOME": str(tmp_path), "MINDROOM_STORAGE_PATH": str(tmp_path / "data")},
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
