from unittest import TestCase
from unittest.mock import patch

from docker_volume_backup.notification.builder import Builder
from docker_volume_backup.util import cfg
from docker_volume_backup.util.backup_status import status


class MockContainer:

    def __init__(self) -> None:
        super().__init__()
        self.name = "foo_bar"


class TestBuilder(TestCase):

    @patch("docker_volume_backup.notification.builder.LocalHost.get_hostname", return_value="foo")
    @patch.object(status, "errors", ["Error occurred for tests only."])
    @patch.object(status, "warnings", [])
    def test_build_chat_message_error(self, host):
        container = MockContainer()

        msg = Builder.build_chat_message(container.name)
        self.assertEqual("[foo] An error occurred while backing up container 'foo_bar'"
                         "\nError: Error occurred for tests only.\nCheck log file for more details.", msg,
                         "Invalid chat message (error)")

    @patch("docker_volume_backup.notification.builder.LocalHost.get_hostname", return_value="foo")
    @patch.object(status, "errors", [])
    @patch.object(status, "warnings", [])
    @patch.multiple(cfg, backup_file="foo.tar.gz", backup_size=4711,
                    job_start_time=1000, job_end_time=1005)
    def test_build_chat_message_success(self, host):
        msg = Builder.build_chat_message("foo_bar")
        self.assertEqual("[foo] Volume backup of container 'foo_bar' successful"
                         "\nFile: foo.tar.gz (4711 bytes)\nDuration: 0:00:05", msg)

    @patch.object(status, "errors", [])
    @patch.object(status, "warnings", ["Using cached image"])
    def test_warning_does_not_turn_success_into_an_error(self):
        self.assertIn("Warning: Using cached image", Builder.build_chat_message("foo"))
        payload = Builder.build_mqtt_msg("foo")
        self.assertFalse(payload["hasError"])
        self.assertTrue(payload["hasWarning"])
        self.assertEqual("Using cached image", payload["warning"])
        self.assertEqual("Docker volume backup successful", payload["msg"])

    @patch.object(status, "errors", ["Backup failed"])
    @patch.object(status, "warnings", ["Using cached image"])
    def test_warning_does_not_hide_an_error(self):
        msg = Builder.build_chat_message("foo")
        self.assertIn("Error: Backup failed", msg)
        self.assertIn("Warning: Using cached image", msg)
        self.assertNotIn("File:", msg)
        payload = Builder.build_mqtt_msg("foo")
        self.assertEqual("Backup failed", payload["msg"])
        self.assertEqual("Using cached image", payload["warning"])

    @patch.dict("docker_volume_backup.notification.dispatcher.os.environ",
                {"MQTT_TOPIC": "apps/{HOSTNAME}/{CONTAINER}/backup/"})
    @patch("docker_volume_backup.notification.builder.LocalHost.get_hostname", return_value="Foo")
    def test_build_mqtt_topic_with_placeholders(self, host):
        container = MockContainer()
        topic = Builder.build_mqtt_topic(container.name)
        self.assertEqual("apps/FOO/foo_bar/backup/", topic, "Invalid MQTT topic")

    @patch.dict("docker_volume_backup.notification.dispatcher.os.environ",
                {"MQTT_TOPIC": "apps/{HOSTNAME}/backup/"})
    @patch("docker_volume_backup.notification.builder.LocalHost.get_hostname", return_value="Foo")
    def test_build_mqtt_topic_one_placeholder(self, host):
        container = MockContainer()
        topic = Builder.build_mqtt_topic(container)
        self.assertEqual("apps/FOO/backup/", topic, "Invalid MQTT topic")

    @patch.dict("docker_volume_backup.notification.dispatcher.os.environ",
                {"MQTT_TOPIC": "apps/container/backup/"})
    @patch("docker_volume_backup.notification.builder.LocalHost.get_hostname", return_value="Foo")
    def test_build_mqtt_topic_without_placeholders(self, host):
        container = MockContainer()
        topic = Builder.build_mqtt_topic(container)
        self.assertEqual("apps/container/backup/", topic, "Invalid MQTT topic")

    @patch.dict("docker_volume_backup.notification.dispatcher.os.environ",
                {"MQTT_TOPIC": ""})
    @patch("docker_volume_backup.notification.builder.LocalHost.get_hostname", return_value="Foo")
    def test_build_mqtt_topic_undefined(self, host):
        container = MockContainer()
        with self.assertRaises(ValueError) as err:
            topic = Builder.build_mqtt_topic(container)

        self.assertEqual("MQTT_TOPIC undefined in .env file", str(err.exception))

    @patch("docker_volume_backup.notification.builder.time.time", return_value=4102398000)
    @patch("docker_volume_backup.notification.builder.LocalHost.get_hostname", return_value="myHost")
    @patch.object(status, "errors", [])
    @patch.object(status, "warnings", [])
    @patch.multiple(cfg, job_start_time=1924945200, job_end_time=1924952401,
                    backup_file="myHost-Foo-backup.tar.gz", backup_size=987654321)
    def test_build_mqtt_msg(self, host, time):
        mqtt_msg = Builder.build_mqtt_msg("Foo")
        self.assertEqual(
            {"time": 4102398000,
             "host": "myHost",
             "container": "Foo",
             "backupFile": "myHost-Foo-backup.tar.gz",
             "backupSize": 987654321,
             "duration": "2:00:01",
             "hasError": False,
             "hasWarning": False,
             "warning": "",
             "msg": "Docker volume backup successful"},
            mqtt_msg,
            "Invalid MQTT message object")

    @patch("docker_volume_backup.notification.builder.time.time", return_value=4102398000)
    @patch("docker_volume_backup.notification.builder.LocalHost.get_hostname", return_value="myHost")
    def test_build_mqtt_msg_error_message_is_text(self, host, time):
        status.record_error(FileNotFoundError(2, "No such file or directory"))
        self.addCleanup(status.reset)

        mqtt_msg = Builder.build_mqtt_msg("Foo")

        self.assertTrue(mqtt_msg["hasError"])
        self.assertIsInstance(mqtt_msg["msg"], str)
        self.assertIn("No such file or directory", mqtt_msg["msg"])
