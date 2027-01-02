import calendar
import logging
import os
import time
from datetime import datetime

from python_on_whales import docker, DockerException

from docker_volume_backup.util import cfg
from docker_volume_backup.util.backup_status import status
from docker_volume_backup.util.accessor import (LocalHost, calc_duration, Compression, FileExtension, parse_file_mode,
                                                get_base_image)

logger = logging.getLogger(__name__)


class Backup:

    DEFAULT_IMAGE_REFRESH_DAY = 1  # fallback if IMAGE_REFRESH_DAY is undefined or invalid
    TMP_FILE_SUFFIX = ".tmp"  # suffix of the file tar writes to, before it replaces the backup file
    DEFAULT_FILE_PERMS = 0o640  # permissions of the backup file, if BACKUP_FILE_PERMS is undefined or invalid

    def __init__(self, container, backup_dir):
        """
        initalize Backup object

        :param container:
        :param backup_dir:
        """
        self.backup_dir = backup_dir
        self.container = container
        self.backup_file = self._get_backup_filepath()
        self.new_user_id, self.new_group_id = self._determine_file_owner()
        self.new_file_perms = os.getenv("BACKUP_FILE_PERMS")
        self.volume_mapping = [{f"{self.backup_dir.path}:/backup"}]
        self.base_image = get_base_image()
        self._image_refresh_checked = False

    @staticmethod
    def _determine_file_owner() -> tuple[str, str]:
        """
        determine user and group of the backup file: BACKUP_FILE_OWNER / BACKUP_FILE_GROUP from .env. If both are
        undefined, the file belongs to the user who runs the backup (and not to root, who runs tar in the Docker
        container). If the backup runs as root, nothing has to be changed.

        :return: 1. user id, 2. group id (tuple[str, str]), None if the owner is not to be changed
        """
        user_id = os.getenv("BACKUP_FILE_OWNER") or None
        group_id = os.getenv("BACKUP_FILE_GROUP") or None

        if user_id or group_id or not hasattr(os, "getuid") or os.getuid() == 0:
            return user_id, group_id

        return str(os.getuid()), str(os.getgid())

    def _determine_file_umask(self) -> str:
        """
        :return: umask for tar, so the backup file is created with the configured permissions and is never
        readable by others, not even for a short time (octal string)
        """
        perms = parse_file_mode(self.new_file_perms, self.DEFAULT_FILE_PERMS, "BACKUP_FILE_PERMS")
        return f"{~perms & 0o777:04o}"

    def _with_umask(self, cmd: list[str]) -> list[str]:
        """
        :return: command that runs the given command with the umask for the backup file (list[str])
        """
        return ["sh", "-c", f'umask {self._determine_file_umask()}; exec "$@"', "sh", *cmd]

    @staticmethod
    def _determine_compression_method() -> tuple[str, str]:
        """
        determine compression method for tar command and associated file extensions according to .env settings.

        :return: 1. compression method, 2. file extension (tuple[str, str])
        """
        try:
            logger.debug(f"Defined compression method: {os.getenv('COMPRESSION_METHOD')}")

            if not os.getenv("COMPRESSION_METHOD"):
                logger.debug(
                    f"Compression method undefined or empty. Return '{Compression.GZIP.value}'")
                return Compression.GZIP.value, FileExtension.GZIP.value

            return Compression[os.getenv("COMPRESSION_METHOD")].value, FileExtension[
                os.getenv("COMPRESSION_METHOD")].value

        except KeyError:
            logger.warning(
                f"Compression method not defined properly: {os.getenv('COMPRESSION_METHOD')}. "
                f"Using '{Compression.GZIP.value}'")
            return Compression.GZIP.value, FileExtension.GZIP.value

        except Exception as err:
            logger.error(err)
            raise

    @staticmethod
    def _get_exclude_patterns() -> list[str]:
        """
        determine exclude patterns for tar from BACKUP_EXCLUDE in .env (comma-separated).
        Leading slashes are stripped so patterns match archive-relative paths (see "-C /").

        :return: list of exclude patterns (list[str])
        """
        raw = os.getenv("BACKUP_EXCLUDE") or ""
        patterns = []
        for entry in raw.split(","):
            pattern = entry.strip().lstrip("/")
            if pattern:
                patterns.append(pattern)
        return patterns

    @staticmethod
    def _is_unsupported_exclude_error(err: DockerException) -> bool:
        """
        :return: True if the DockerException stderr/message indicates tar rejected --exclude
        """
        stderr = getattr(err, "stderr", None)
        if isinstance(stderr, bytes):
            stderr_text = stderr.decode("utf-8", errors="replace")
        else:
            stderr_text = str(stderr or "")
        combined = f"{stderr_text}\n{err}".lower()
        return any(phrase in combined for phrase in (
            "unrecognized option",
            "unknown option",
            "invalid option",
            "illegal option",
        ))

    def _create_tar_cmd(self) -> list[str]:
        """
        creates a tar command to back up all determined volumes and bindings of the input container.

        :return: tar command to execute (list[str])
        """

        cmp_method, file_ext = self._determine_compression_method()

        # tar writes to a temporary file, which replaces the backup file only after tar succeeded
        # (see _publish_backup_file). So a failing run never destroys the last good backup.
        # "-C /" + paths without leading "/" gives identical archive member names as before,
        # but avoids the "tar: removing leading '/' from member names" message on stderr (cron mail).
        tar_cmd = ["tar", "c", f"{cmp_method}", "-f",
                   f"{self._get_backup_tmp_filepath()}"]

        for pattern in self._get_exclude_patterns():
            tar_cmd.append(f"--exclude={pattern}")
            logger.debug(f"Exclude pattern {pattern} added to tar command")

        tar_cmd.extend(["-C", "/"])

        for volume in self.container.docker_volumes:
            tar_cmd.append(f"{volume}".lstrip("/"))
            logger.debug(f"Add volume {volume} to tar command")

        for binding in self.container.docker_bindings:
            tar_cmd.append(f"{binding}".lstrip("/"))
            logger.debug(f"Add binding {binding} to tar command")

        logger.debug(f"tar command created: {tar_cmd}")
        return tar_cmd

    @staticmethod
    def _get_image_refresh_day() -> int:
        """
        determine the day of month on which the base image should be pulled from the registry,
        according to IMAGE_REFRESH_DAY in .env.

        :return: day of month (1-31) (int)
        """
        raw = os.getenv("IMAGE_REFRESH_DAY") or Backup.DEFAULT_IMAGE_REFRESH_DAY

        try:
            day = int(raw)

            if not 1 <= day <= 31:
                raise ValueError(f"Day must be between 1 and 31, got: '{raw}'")

            return day

        except ValueError as err:
            logger.warning(f"IMAGE_REFRESH_DAY not defined properly: '{raw}'. {err} "
                           f"Using default: '{Backup.DEFAULT_IMAGE_REFRESH_DAY}'")
            return Backup.DEFAULT_IMAGE_REFRESH_DAY

    @staticmethod
    def _should_refresh_image() -> bool:
        """
        Limits explicit registry pulls of the base image to the configured day of month, so
        the image stays reasonably up to date without checking the registry on every run.
        In a month that is shorter than the configured day (e.g. 31 in April), the last day of the month is used.

        :return: True if today is the configured refresh day of the month (bool)
        """
        now = datetime.now()
        last_day_of_month = calendar.monthrange(now.year, now.month)[1]
        return now.day == min(Backup._get_image_refresh_day(), last_day_of_month)

    def _refresh_image(self):
        """
        Pull the base image from the registry, once per run and only on the refresh day. If the registry can not
        be reached, the backup continues with the cached image (a missing image is pulled by docker run).
        The pull is quiet: progress output of docker would end up in the mail of a cron job.
        """
        if self._image_refresh_checked:
            return

        self._image_refresh_checked = True

        if not self._should_refresh_image():
            return

        logger.info(f"Scheduled refresh day: pulling '{self.base_image}' from registry.")

        try:
            docker.image.pull(self.base_image, quiet=True)

        except DockerException as err:
            warning_msg = (f"Base image '{self.base_image}' could not be refreshed from the registry. "
                           "Continue with the cached image.")
            status.record_warning(warning_msg)
            logger.warning("%s %s", warning_msg, err)

    def _exec_docker_run(self, cmd: list[str]):
        logger.debug("Execute docker run command")
        logger.debug(cmd)
        logger.debug(self.container.name)

        self._refresh_image()

        # volumes of the container are read-only: a backup must never modify the data
        return docker.run(self.base_image, cmd, remove=True, volumes_from=[f"{self.container.name}:ro"],
                          volumes=self.volume_mapping, detach=False, pull="missing")

    def _get_backup_filename(self) -> str:
        """
        calc backup filename with correct extension according env settings

        :return: string of backup file name
        """
        cmp_method, file_ext = self._determine_compression_method()
        backup_file = f"{LocalHost.get_hostname()}-{self.container.name}-volume-backup.tar{file_ext}"

        cfg.backup_file = backup_file
        return backup_file

    def _get_backup_filepath(self) -> str:
        """
        calc backup file path

        :return: string of backup file path
        """
        return f"/backup/{self._get_backup_filename()}"

    def _get_backup_tmp_filepath(self) -> str:
        """
        :return: path of the temporary file tar writes to, in the same directory as the backup file (string)
        """
        return f"{self._get_backup_filepath()}{self.TMP_FILE_SUFFIX}"

    @staticmethod
    def _is_verification_enabled() -> bool:
        """
        :return: False if VERIFY_BACKUP in .env switches the verification of the new archive off (default: on)
        """
        raw = (os.getenv("VERIFY_BACKUP") or "true").strip().lower()

        if raw not in ("true", "false"):
            logger.warning(f"VERIFY_BACKUP not defined properly: '{raw}'. 'true' or 'false' expected. "
                           f"Using default: 'true'")
            return True

        return raw == "true"

    def _verify_backup_file(self):
        """
        Check the temporary file before it replaces the last good backup: it must not be empty and tar has to be
        able to read the whole archive (a truncated or corrupt gzip/bzip2 stream makes tar -t fail). This reads and
        decompresses the archive once more, so it takes about as long as the backup itself.

        :raise RuntimeError: if the check fails. run_backup() removes the temporary file, the last backup stays.
        """
        if not self._is_verification_enabled():
            logger.debug("Verification of the backup file is switched off (VERIFY_BACKUP)")
            return

        cmp_method, _ = self._determine_compression_method()
        tmp_file = self._get_backup_tmp_filepath()
        start = time.monotonic()

        try:
            self._exec_docker_run(["sh", "-c", 'test -s "$1" && tar -t $2 -f "$1" > /dev/null', "sh",
                                   tmp_file, cmp_method])

        except DockerException as err:
            # No cleanup here: run_backup() removes the .tmp file after every failing step (tar, verification, mv)
            raise RuntimeError("The new backup file is empty or can not be read completely (verification failed). "
                               "The last backup was not replaced.") from err

        logger.debug(f"Backup file verified in {time.monotonic() - start:.1f} s")

    def _publish_backup_file(self):
        """
        Replace the backup file by the finished temporary file. Both files are in the same directory,
        so mv is an atomic rename.
        """
        tmp_file = self._get_backup_tmp_filepath()
        logger.debug(f"Replace backup file '{self._get_backup_filepath()}' by '{tmp_file}'")
        self._exec_docker_run(["mv", "-f", tmp_file, self._get_backup_filepath()])

    def _remove_tmp_file(self):
        """
        Best effort removal of the temporary file after a failed run. Never raises, so the original
        error of the backup is not masked.
        """
        try:
            self._exec_docker_run(["rm", "-f", self._get_backup_tmp_filepath()])

        except Exception as err:
            logger.warning(f"Temporary backup file '{self._get_backup_tmp_filepath()}' could not be removed: {err}")

    def _get_backup_file_size(self) -> int:
        """
        :return: size of backup file in bytes (from host)
        """
        backup_file_host = f"{self.backup_dir.path}/{self._get_backup_filename()}"
        try:
            size = os.path.getsize(backup_file_host)

        except FileNotFoundError as err:
            logger.error(f"Not able to determine file size. Backup file not found: {backup_file_host}, Error: {err}")
            raise

        logger.debug(f"Backup file size on host: {backup_file_host}, size: {size}")
        return size

    def change_file_ownership(self):
        """
        Changes file ownership according to .env settings by running a Docker container.
        Execution via Docker to provide the required permissions.
        """
        logger.debug(f"UserId = '{self.new_user_id}', GroupId = '{self.new_group_id}'")
        if not self.new_group_id:
            new_ownership = self.new_user_id
        elif not self.new_user_id:
            new_ownership = f":{self.new_group_id}"  # "chown <id>" would change the user, not the group
        else:
            new_ownership = f"{self.new_user_id}:{self.new_group_id}"

        chown_cmd = ["chown", f"{new_ownership}", f"{self.backup_file}"]

        try:
            tmp = self._exec_docker_run(chown_cmd)

            logger.debug(f"Return value running backup: {tmp}")
            logger.info(f"chown command run successful.")

        except DockerException as err:
            logger.exception(err)
            raise

        except Exception as err:
            logger.exception(err)
            raise

    def change_file_permissions(self):
        """
        Changes file permissions according to .env settings by running a Docker container.
        Execution via Docker to provide the required permissions.
        """
        logger.debug(f"new permissions: '{self.new_file_perms}'")

        chmod_cmd = ["chmod", f"{self.new_file_perms}", f"{self.backup_file}"]

        try:
            tmp = self._exec_docker_run(chmod_cmd)

            logger.debug(f"Return value running backup: {tmp}")
            logger.info(f"chmod command run successful.")

        except DockerException as err:
            logger.exception(err)
            raise

        except Exception as err:
            logger.exception(err)
            raise

    def run_backup(self):
        """
        backup all volumes and bindings of input container to a tar-file in the backup-directory.
        """

        logger.debug(
            f"Start backup for volumes {self.container.docker_volumes} and bindings {self.container.docker_bindings}")
        logger.debug(f"Backup path: {self.backup_dir.path}")

        if not self.container.has_docker_volume and not self.container.has_docker_bindings:
            raise AssertionError("No volumes to backup")

        exclude_patterns = self._get_exclude_patterns()
        tar_cmd = self._create_tar_cmd()

        # Todo: check issue when running on windows?
        logger.debug(f"volume mapping for backup container: {self.volume_mapping}")

        try:
            logger.info(f"Execute Volume backup for container '{self.container.name}'. tar command: {tar_cmd}")
            cfg.backup_start_time = int(time.time())

            try:
                tmp = self._exec_docker_run(self._with_umask(tar_cmd))
            except DockerException as err:
                if exclude_patterns and self._is_unsupported_exclude_error(err):
                    raise RuntimeError(
                        f"BACKUP_EXCLUDE is not supported by 'tar' in helper image '{self.base_image}'. "
                        "Configure a BASE_IMAGE with GNU tar (e.g. debian:stable-slim)."
                    ) from err
                raise

            self._verify_backup_file()
            self._publish_backup_file()

            cfg.backup_size = self._get_backup_file_size()
            cfg.backup_end_time = int(time.time())
            logger.debug(f"Return value running backup: {tmp}")
            logger.info(f"Volume backup for container '{self.container.name}' successful. Duration: "
                        f"{calc_duration(cfg.backup_start_time, cfg.backup_end_time)}, "
                        f"Backup size: {cfg.backup_size}")

        except Exception as err:
            logger.exception(err)
            self._remove_tmp_file()
            raise

    def should_change_filesettings(self) -> tuple[bool, bool]:
        """
        determines if file ownership or file settings should change according .env settings.

        :return: should_change_ownership (boolean), should_change_permissions (boolean)
        """
        should_change_ownership = False
        should_change_permissions = False

        if self.new_user_id or self.new_group_id:
            logger.debug(f"new file ownership defined: user = {self.new_user_id}, group = {self.new_group_id}")
            should_change_ownership = True

        if self.new_file_perms:
            logger.debug(f"new file permissions defined: {os.getenv('BACKUP_FILE_PERMS')}")
            should_change_permissions = True

        logger.debug(f"should change filesettings: change owner: {should_change_ownership}, "
                     f"change permission: {should_change_permissions}")
        return should_change_ownership, should_change_permissions
