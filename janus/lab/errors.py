"""User-facing lab failures."""


class LabError(ValueError):
    def __init__(self, message: str, code: str = "bad_request"):
        super().__init__(message)
        self.code = code


class NeedsCallableModel(LabError):
    def __init__(self) -> None:
        from janus.lab.constants import CALLABLE_REASON

        super().__init__(CALLABLE_REASON, code="needs_model")


class RunCancelled(LabError):
    def __init__(self) -> None:
        super().__init__("Run cancelled.", code="cancelled")
