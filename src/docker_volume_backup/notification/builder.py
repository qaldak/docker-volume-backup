import logging
import os
import time

from docker_volume_backup.util import cfg
from docker_volume_backup.util.backup_status import status
from docker_volume_backup.util.accessor import LocalHost, calc_duration

logger = logging.getLogger(__name__)


class Builder:

    @staticmethod
    def build_chat_message(container_name: str) -> str:
        logger.debug(f"start build chat message")

        if status.has_error:
            msg = (
                f"[{LocalHost.get_hostname()}] An error occurred while backing up container '{container_name}'"
                f"\nError: {status.error_msg}\nCheck log file for more details.")

        else:
            duration = calc_duration(cfg.job_start_time, cfg.job_end_time)
            msg = (f"[{LocalHost.get_hostname()}] Volume backup of container '{container_name}' successful"
                   f"\nFile: {cfg.backup_file} ({cfg.backup_size} bytes)\nDuration: {duration}")

        if status.has_warning:
            msg += f"\nWarning: {status.warning_msg}"

        logger.debug(f"chat message generated: {msg}")
        return msg

    @staticmethod
    def build_mqtt_msg(container_name: str) -> dict:

        if status.has_error:
            mqtt_msg = str(status.error_msg)  # errorMsg can be an exception

        else:
            mqtt_msg = "Docker volume backup successful"

        value = {
            "time": int(time.time()),
            "host": LocalHost.get_hostname(),
            "container": container_name,
            "backupFile": cfg.backup_file,
            "backupSize": cfg.backup_size,
            "duration": str(calc_duration(cfg.job_start_time, cfg.job_end_time)),
            "hasError": status.has_error,
            "hasWarning": status.has_warning,
            "warning": status.warning_msg if status.has_warning else "",
            "msg": mqtt_msg
        }

        logger.debug(f"MQTT message generated: {value}")

        return value

    @staticmethod
    def build_mqtt_topic(container_name) -> str:
        try:
            topic = os.getenv("MQTT_TOPIC")

            if topic in (None, ""):
                logger.error("MQTT_TOPIC undefined in .env file")
                raise ValueError("MQTT_TOPIC undefined in .env file")

            values = {"HOSTNAME": LocalHost.get_hostname().upper(), "CONTAINER": container_name}
            topic = topic.format(**values)

            logger.debug(f"MQTT topic: {topic}")
            return topic

        except ValueError as err:
            logger.error(f"Error occurred while building MQTT topic: {err}")
            raise
