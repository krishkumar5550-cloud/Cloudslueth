import sys
from pathlib import Path


def ensure_backend_on_path() -> None:
    """Add the backend directory to sys.path if app.db is not already importable."""
    try:
        import app.db.models  # noqa: F401
        return
    except ImportError:
        pass

    repo_root = Path(__file__).resolve().parents[2]
    backend_dir = repo_root / "backend"
    if backend_dir.is_dir() and str(backend_dir) not in sys.path:
        sys.path.insert(0, str(backend_dir))
