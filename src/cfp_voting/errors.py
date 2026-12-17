"""The error body every API route returns, the exception that carries it, and the 429 refusals."""

from fastapi import Request  # noqa: TC002  (FastAPI reads the handler's annotations at runtime)
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.responses import Response  # noqa: TC002  (the return type of rate_limited_page)
from starlette.templating import Jinja2Templates  # noqa: TC002  (read by rate_limited_page's annotations)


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


def rate_limit_error(wait: int, extra_headers: dict[str, str] | None = None) -> ApiError:
    """Build the refusal for a request over a limit.

    Args:
        wait: The whole seconds until the next request would be allowed.
        extra_headers: More headers for the response, or None.

    Returns:
        A 429 error with the body {"error": "rate_limited"} and a Retry-After header.
    """
    return ApiError(429, ErrorOut(error="rate_limited"), {"Retry-After": str(wait), **(extra_headers or {})})


def rate_limited_page(request: Request, templates: Jinja2Templates, wait: int) -> Response:
    """Build the page a person sees when a page load or Start is over a limit.

    Args:
        request: The request that was refused.
        templates: The page templates.
        wait: The whole seconds until the next request would be allowed.

    Returns:
        A 429 page that asks the voter to wait, with a Retry-After header.
    """
    return templates.TemplateResponse(
        request, "rate_limited.html", {"wait": wait}, status_code=429, headers={"Retry-After": str(wait)}
    )
