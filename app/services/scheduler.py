"""Background scheduler for periodic calendar sync."""

import asyncio
import logging
from datetime import datetime, timezone
from typing import Optional

from app.database import SessionLocal
from app.services import sync_engine, conflict_detector

logger = logging.getLogger(__name__)

# Global scheduler state
_scheduler_task: Optional[asyncio.Task] = None
_sync_interval_minutes: int = 30
_is_running: bool = False


async def sync_job():
    """Run a single sync job."""
    logger.info("Starting scheduled sync job")

    db = SessionLocal()
    try:
        # Sync all enabled calendars
        results = sync_engine.sync_all_calendars(db, enabled_only=True)

        total_changes = sum(r.total_changes for r in results)
        errors = sum(len(r.errors) for r in results)

        logger.info(
            f"Sync completed: {len(results)} calendars, "
            f"{total_changes} changes, {errors} errors"
        )

        # Run conflict detection if there were changes
        if total_changes > 0:
            conflict_result = conflict_detector.run_conflict_detection(db)
            logger.info(
                f"Conflict detection: {conflict_result['new_conflicts']} new conflicts"
            )

        return {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "calendars_synced": len(results),
            "total_changes": total_changes,
            "errors": errors,
        }

    except Exception as e:
        logger.error(f"Sync job failed: {e}")
        return {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "error": str(e),
        }
    finally:
        db.close()


async def scheduler_loop():
    """Main scheduler loop that runs sync at intervals."""
    global _is_running

    logger.info(f"Scheduler started with {_sync_interval_minutes} minute interval")

    while _is_running:
        try:
            await sync_job()
        except Exception as e:
            logger.error(f"Scheduler error: {e}")

        # Wait for next interval
        await asyncio.sleep(_sync_interval_minutes * 60)


def start_scheduler(interval_minutes: int = 30):
    """
    Start the background scheduler.

    Args:
        interval_minutes: Minutes between sync jobs
    """
    global _scheduler_task, _sync_interval_minutes, _is_running

    if _is_running:
        logger.warning("Scheduler already running")
        return

    _sync_interval_minutes = interval_minutes
    _is_running = True

    # Create the scheduler task
    loop = asyncio.get_event_loop()
    _scheduler_task = loop.create_task(scheduler_loop())

    logger.info(f"Scheduler started with {interval_minutes} minute interval")


def stop_scheduler():
    """Stop the background scheduler."""
    global _scheduler_task, _is_running

    if not _is_running:
        return

    _is_running = False

    if _scheduler_task:
        _scheduler_task.cancel()
        _scheduler_task = None

    logger.info("Scheduler stopped")


def get_scheduler_status() -> dict:
    """Get current scheduler status."""
    return {
        "running": _is_running,
        "interval_minutes": _sync_interval_minutes,
    }


async def run_sync_now() -> dict:
    """Manually trigger a sync job."""
    return await sync_job()
