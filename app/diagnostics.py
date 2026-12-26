"""Local diagnostics. Messages use application-owned text and numeric details only."""

import logging
import os


class DiagnosticFormatter(logging.Formatter):
    def formatException(self, exc_info):
        # Exception strings, source lines and absolute paths can contain private data.
        kind, _, trace = exc_info
        frames = []
        while trace:
            frames.append(f"{trace.tb_frame.f_code.co_name}:{trace.tb_lineno}")
            trace = trace.tb_next
        return f"{kind.__name__} ({' -> '.join(frames)})"


def setup_logger(control_dir: str) -> logging.Logger:
    logger = logging.getLogger("better_mpv_native")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        try:
            handler.close()
        except (OSError, ValueError):
            pass
    try:
        os.makedirs(control_dir, exist_ok=True)
        log_path = os.path.join(control_dir, "native.log")
        try:
            if os.path.isfile(log_path) and os.path.getsize(log_path) > 1024 * 1024:
                backup = log_path + ".1"
                try:
                    os.remove(backup)
                except OSError:
                    pass
                os.replace(log_path, backup)
        except OSError:
            pass
        handler = logging.FileHandler(log_path, encoding="utf-8")
        handler.setFormatter(DiagnosticFormatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
    except OSError:
        logger.addHandler(logging.NullHandler())
    return logger
