from __future__ import annotations


class RetailAgentError(Exception):
    """Base class for expected, user-facing retail agent errors."""


class UserFacingError(RetailAgentError):
    pass


class AmbiguousMatchError(UserFacingError):
    pass


class NotFoundError(UserFacingError):
    pass


class ValidationError(UserFacingError):
    pass
