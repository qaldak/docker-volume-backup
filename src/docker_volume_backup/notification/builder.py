import logging
import os
import time

from docker_volume_backup.util import cfg
from docker_volume_backup.util.accessor import LocalHost, calc_duration

logger = logging.getLogger(__name__)


class Builder:

    @staticmethod
    def build_chat_message(container_name: str) -> str:
        logger.debug(f"start build chat message")

        if cfg.hasError:
            msg = (
                f"[{LocalHost.get_hostname()}] An error occurred while backing up container '{container_name}'"
                f"\nError: {cfg.errorMsg}\nCheck log file for more details.")

        else:
            duration = calc_duration(cfg.job_start_time, cfg.job_end_time)
            msg = (f"[{LocalHost.get_hostname()}] Volume backup of container '{container_name}' successful"
                   f"\nFile: {cfg.backup_file} ({cfg.backup_size} bytes)\nDuration: {duration}")

        if cfg.hasWarning:
            msg += f"\nWarning: {cfg.warningMsg}"

        logger.debug(f"chat message generated: {msg}")
        return msg

    @staticmethod
    def build_mqtt_msg(container_name: str) -> dict:

        if cfg.hasError:
            mqtt_msg = str(cfg.errorMsg)  # errorMsg can be an exception

        else:
            mqtt_msg = "Docker volume backup successful"

        value = {
            "time": int(time.time()),
            "host": LocalHost.get_hostname(),
            "container": container_name,
            "backupFile": cfg.backup_file,
            "backupSize": cfg.backup_size,
            "duration": str(calc_duration(cfg.job_start_time, cfg.job_end_time)),
            "hasError": cfg.hasError,
            "hasWarning": cfg.hasWarning,
            "warning": cfg.warningMsg if cfg.hasWarning else "",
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
