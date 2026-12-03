"""CLI entrypoint for `python -B -m adapters.mem0_bridge`."""

from .benchmark_prefs import main


if __name__ == "__main__":
    raise SystemExit(main())
