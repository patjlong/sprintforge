import logging
import os
import sys
from datetime import datetime

# 配置日志器
logger = logging.getLogger(__name__)
logger.setLevel(logging.DEBUG)
formatter = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')


def resolve_log_dir():
    """Where the log file goes: $SF_HOME/logs when SF_HOME is set (the box, deploy/ubuntu/CONTRACT.md
    section 2), else the logs folder in the working directory, as before."""
    home = os.environ.get('SF_HOME', '').strip()
    return os.path.join(home, 'logs') if home else 'logs'


# 确保 logs 文件夹存在
log_dir = resolve_log_dir()
os.makedirs(log_dir, exist_ok=True)

# 日志文件名加上时间
date_str = datetime.now().strftime('%Y-%m-%d_%H-%M-%S')
log_filename = f'linly-talker-stream_{date_str}.log'
log_path = os.path.join(log_dir, log_filename)

fhandler = logging.FileHandler(log_path)
fhandler.setFormatter(formatter)
fhandler.setLevel(logging.INFO)
logger.addHandler(fhandler)

# handler = logging.StreamHandler()
# handler.setLevel(logging.DEBUG)
# sformatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
# handler.setFormatter(sformatter)
# logger.addHandler(handler)


def log_to_stdout():
    """Send the root logger to stdout at INFO, in the format of the PyPI package logger 1.4.

    src/utils/webrtc.py used to run "from logger import logger", and that package set the root logger
    up this way as an import side effect. SprintForge (2026-10-13) dropped the package and calls this
    instead, so the backend's stdout log keeps the same lines.
    """
    root = logging.getLogger()
    for handler in root.handlers[:]:
        root.removeHandler(handler)
    console = logging.StreamHandler(sys.stdout)
    console.setLevel(logging.INFO)
    console.setFormatter(logging.Formatter('%(asctime)s %(levelname)s - %(message)s', '[%d/%b/%Y %H:%M:%S]'))
    root.addHandler(console)
    root.setLevel(logging.INFO)
    logging.getLogger('paramiko').setLevel(logging.WARNING)
    logging.getLogger('requests').setLevel(logging.WARNING)
