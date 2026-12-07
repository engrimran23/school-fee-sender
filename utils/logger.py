import logging
import sys
from pathlib import Path
from logging.handlers import RotatingFileHandler
from config.settings import settings

def setup_logger(name, log_file=None, level=None):
    """
    Set up logger with console and file handlers

    Args:
        name: Logger name
        log_file: Log file name (optional)
        level: Logging level (optional, defaults to settings.LOG_LEVEL)

    Returns:
        Logger instance
    """
    if level is None:
        level = getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO)

    logger = logging.getLogger(name)
    logger.setLevel(level)

    # Avoid duplicate handlers
    if logger.handlers:
        return logger

    # Console handler with color support
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(level)
    console_format = logging.Formatter(
        '[%(asctime)s] [%(levelname)s] [%(name)s] %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )
    console_handler.setFormatter(console_format)
    logger.addHandler(console_handler)

    # File handler (if log_file specified)
    if log_file:
        settings.LOG_FOLDER.mkdir(parents=True, exist_ok=True)
        file_path = settings.LOG_FOLDER / log_file

        file_handler = RotatingFileHandler(
            file_path,
            maxBytes=10*1024*1024,  # 10MB
            backupCount=5
        )
        file_handler.setLevel(level)
        file_format = logging.Formatter(
            '[%(asctime)s] [%(levelname)s] [%(name)s] %(message)s',
            datefmt='%Y-%m-%d %H:%M:%S'
        )
        file_handler.setFormatter(file_format)
        logger.addHandler(file_handler)

    return logger

# Create default loggers
app_logger = setup_logger('app', 'app.log')
whatsapp_logger = setup_logger('whatsapp', 'whatsapp.log')
error_logger = setup_logger('error', 'errors.log', logging.ERROR)
audit_logger = setup_logger('audit', 'audit.log')
