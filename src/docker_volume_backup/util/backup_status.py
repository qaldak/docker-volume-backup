class BackupStatus:
    """
    State of the running backup: errors and warnings. Flag and message can not get out of sync, because both are
    derived from what was recorded.
    """

    def __init__(self):
        self.errors: list = []
        self.warnings: list = []

    @property
    def has_error(self) -> bool:
        return bool(self.errors)

    @property
    def has_warning(self) -> bool:
        return bool(self.warnings)

    @property
    def error_msg(self):
        """
        Last recorded error, as before only one error is reported. Can be an exception, empty string if none.
        """
        return self.errors[-1] if self.errors else ""

    @property
    def warning_msg(self) -> str:
        return "\n".join(self.warnings)

    def record_error(self, error) -> None:
        self.errors.append(error)

    def record_warning(self, message: str) -> None:
        self.warnings.append(message)

    def reset(self) -> None:
        self.errors.clear()
        self.warnings.clear()


# state of the current backup run
status = BackupStatus()
