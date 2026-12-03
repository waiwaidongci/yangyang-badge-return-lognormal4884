"""Periodic sweep: decide due appointments and finish followed review tasks."""
import logging

from src.services import orders, patrol


logger = logging.getLogger(__name__)


def tick():
    try:
        decided = orders.decide_due()
        completed = patrol.complete_due_sessions()
        if decided or completed:
            logger.info("Sweep decided %s appointments, completed %s review tasks.", decided, completed)
    except Exception:
        logger.exception("Sweep failed. It will retry on the next worker pass.")
