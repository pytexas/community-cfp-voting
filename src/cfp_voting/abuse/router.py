"""The health check."""

from fastapi import APIRouter

from cfp_voting.abuse.service import delete_expired_ip_hashes
from cfp_voting.dependencies import ContextDep, NowDep, SessionDep  # noqa: TC001  (FastAPI reads them at runtime)

router = APIRouter()


@router.get("/health")
def health(context: ContextDep, session: SessionDep, now: NowDep) -> dict[str, str]:
    """Report that the app is up, and delete address hashes once they are due.

    Docker calls this every minute, so the deletion needs no scheduler. It works whether
    voting is open or closed.

    Args:
        context: The app's startup objects.
        session: The request's session.
        now: The current time.

    Returns:
        A body of {"status": "ok"}. Status code: 200.
    """
    delete_expired_ip_hashes(session, context.content.config, now)
    return {"status": "ok"}
