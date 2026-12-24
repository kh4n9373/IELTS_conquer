class DomainError(Exception):
    """A business rule said no. The code is a fixed name; `shared/api/http.py` maps it to an HTTP status."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code
