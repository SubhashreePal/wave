"""Executed only by the isolated analyzer subprocess, before importing Bandit."""
from importlib.metadata import distribution

from stevedore.extension import ExtensionManager


def bundled(manager):
    return list(distribution("bandit").entry_points.select(group=manager.namespace))


if __name__ == "__main__":
    # Bypass Stevedore's global third-party discovery and entry-point cache.
    ExtensionManager.list_entry_points = bundled
    from bandit.cli.main import main

    main()
