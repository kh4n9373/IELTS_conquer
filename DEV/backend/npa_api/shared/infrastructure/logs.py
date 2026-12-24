"""What third-party libraries may write to the server log."""

import logging


def quiet_http_logs() -> None:
    """httpx logs each request URL at INFO, and URLs carry secrets: Google ID tokens, signed OCR results."""
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
