"""PyInstaller entry point for the Windows desktop application."""

if __name__ == "__main__":
    import sys

    from viska.core.startup import (
        configure_windowed_stdio,
        initialize_logging,
        log_startup_failure,
        show_startup_error,
        smoke_log_path,
    )

    configure_windowed_stdio()
    arguments = sys.argv[1:]
    is_smoke_test = "--smoke-test" in arguments
    log_path = None
    try:
        log_path = initialize_logging(smoke_log_path(arguments))
        from viska.cli import main

        code = main()
    except Exception as exc:
        log_startup_failure(exc)
        if not is_smoke_test:
            show_startup_error(log_path)
        code = 1
    raise SystemExit(code)
