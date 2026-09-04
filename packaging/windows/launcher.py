"""PyInstaller entry point for the Windows desktop application."""

if __name__ == "__main__":
    import logging
    import sys

    from viska.core.startup import (
        configure_windowed_stdio,
        initialize_logging,
        show_startup_error,
        smoke_log_path,
    )

    configure_windowed_stdio()
    log_path = initialize_logging(smoke_log_path(sys.argv[1:]))
    try:
        from viska.cli import main

        code = main()
    except Exception as exc:
        logging.getLogger("viska").error(
            "launcher_failed exception=%s", type(exc).__name__
        )
        show_startup_error(log_path)
        code = 1
    raise SystemExit(code)
