"""Counts only. Neither identifiers nor request/model/exception strings are logged."""
import logging


class GroupLogFilter(logging.Filter):
    def filter(self, record):
        if record.msg != "group_generation_complete":
            return False
        record.args = ()
        record.exc_info = record.exc_text = record.stack_info = None
        safe = {}
        for key in ("provider_calls", "utterances", "members", "elapsed_ms"):
            value = getattr(record, key, 0)
            safe[key] = max(0, min(value, 3600000)) if type(value) is int else 0
        # Structured log handlers may serialize extras: remove all foreign ones.
        standard = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__)
        for key in list(record.__dict__):
            if key not in standard:
                del record.__dict__[key]
        record.__dict__.update(safe)
        return True


LOGGER = logging.getLogger("snow.group")
LOGGER.addFilter(GroupLogFilter())
