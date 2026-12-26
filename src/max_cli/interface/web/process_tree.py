"""End a job's process together with the FFmpeg it started."""

import logging

logger = logging.getLogger(__name__)


def end_tree(pid: int) -> None:
    """Kill the process and everything under it. It's held still first, so it
    can't start another program meanwhile."""
    import psutil

    try:
        process = psutil.Process(pid)
        if pid != psutil.Process().pid:
            process.suspend()
        family = [*process.children(recursive=True), process]
    except psutil.Error as e:
        logger.debug("Process %s has ended already: %s", pid, e)
        return
    for member in family:
        try:
            member.kill()
        except psutil.Error as e:
            logger.debug("Process %s has ended already: %s", member.pid, e)
