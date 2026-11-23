"""Package resources and optional source checkout identity."""
from importlib.resources import files
import os
from pathlib import Path, PurePosixPath, PureWindowsPath


def resolve_game_folder(value: str | Path | None, *, config_path: str | Path) -> str | None:
    """Resolve game paths relative to their runtime YAML, independent of cwd."""
    if not value:
        return None
    path = Path(value).expanduser()
    # Preserve explicit paths, including POSIX-rooted configs inspected on Windows.
    if path.root and not str(value).startswith("~"):
        return str(value)
    if not path.is_absolute():
        path = (Path(config_path).expanduser().absolute().parent / path).resolve()
    return str(path)


def package_root() -> Path:
    """Resources in the unpacked Python package installed by pip."""
    return Path(str(files("pbench")))


def source_checkout() -> Path | None:
    """Return a source checkout only when this package is inside that checkout."""
    candidate = package_root().parent
    if (candidate / ".git").exists() and (candidate / "pyproject.toml").is_file():
        return candidate
    return None


def relative_reference(path: str | Path, base: str | Path) -> str:
    """Store a reference relative to its owning directory, preserving mount aliases.

    A cross-drive reference cannot be portable. Expose that layout error instead
    of silently persisting an absolute path; use a directory junction/mount under
    the workspace for storage on another drive.
    """
    try:
        return Path(os.path.relpath(Path(path).absolute(), Path(base).absolute())).as_posix()
    except ValueError as exc:
        raise ValueError("portable references require a shared filesystem root; "
                         "mount or junction external storage under the workspace") from exc


def metadata_without_absolute_paths(value):
    """Keep source/runtime metadata descriptive; absolute locations are not inputs.

    Applied only to audit metadata, never to executable configuration or hashes.
    Recognize Windows paths even when the report is produced on Linux.
    """
    if isinstance(value, dict):
        return {key: metadata_without_absolute_paths(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [metadata_without_absolute_paths(item) for item in value]
    if isinstance(value, (str, Path)):
        text = str(value)
        if PurePosixPath(text).is_absolute() or PureWindowsPath(text).is_absolute():
            return PureWindowsPath(text).name if PureWindowsPath(text).drive else PurePosixPath(text).name
    return value


def resolve_reference(reference: str | Path, base: str | Path) -> Path:
    """Expand a saved reference lexically before traversing storage symlinks."""
    return Path(os.path.abspath(Path(base) / reference))
