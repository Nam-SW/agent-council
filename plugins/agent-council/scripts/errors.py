class CouncilError(Exception):
    """A failure suitable for a machine-readable user report."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message
