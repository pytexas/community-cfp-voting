"""The error body every API route returns, and the exception that carries it."""

from fastapi import Request  # noqa: TC002  (FastAPI reads the handler's annotations at runtime)
from fastapi.responses import JSONResponse
from pydantic import BaseModel


class ErrorOut(BaseModel):
    """The body of an error response.

    Attributes:
        error: A short code the interface can act on, such as "no_voter".
    """

    error: str


class ApiError(Exception):
    """A refusal with a status code and a body, raised by dependencies and routes.

    Raising it rolls back the request's transaction, because the exception passes through
    the session dependency.

    Attributes:
        status_code: The HTTP status to answer with.
        body: The JSON body to answer with.
        headers: Extra response headers, such as Retry-After, or None.
    """

    def __init__(self, status_code: int, body: ErrorOut, headers: dict[str, str] | None = None) -> None:
        """Keep what the response needs.

        Args:
            status_code: The HTTP status to answer with.
            body: The JSON body to answer with.
            headers: Extra response headers, or None.
        """
        super().__init__(body.error)
        self.status_code = status_code
        self.body = body
        self.headers = headers


async def handle_api_error(request: Request, error: ApiError) -> JSONResponse:
    """Turn an ApiError into its response.

    Args:
        request: The request that failed. Not read.
        error: The error to answer with.

    Returns:
        A JSON response with the error's status, body, and headers.
    """
    return JSONResponse(error.body.model_dump(mode="json"), status_code=error.status_code, headers=error.headers)
