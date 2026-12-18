"""The health check."""

from fastapi import APIRouter

from cfp_voting.abuse.service import delete_expired_ip_hashes, retention_over
from cfp_voting.dependencies import ContextDep, NowDep  # noqa: TC001  (FastAPI reads them at runtime)

router = APIRouter()


@router.get("/health")
async def health(context: ContextDep, now: NowDep) -> dict[str, str]:
    """Report that the app is up, and delete address hashes once they are due.

    Docker calls this every minute, so the deletion needs no scheduler. It works whether
    voting is open or closed. It opens no session until the hashes are due, because a health
    check that waited for the database would say the app is down when it is only busy.
    Once they are due, it opens one write session, which commits when the deletion is done.

    Args:
        context: The app's startup objects.
        now: The current time.

    Returns:
        A body of {"status": "ok"}. Status code: 200.
    """
    if retention_over(context.content.config, now):
        async with context.database.write_session() as session:
            await delete_expired_ip_hashes(session, context.content.config, now)
            await session.commit()
    return {"status": "ok"}
