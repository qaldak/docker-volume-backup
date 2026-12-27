from unittest import TestCase
from unittest.mock import patch

from docker_volume_backup.notification.builder import Builder
from docker_volume_backup.util import cfg


class MockContainer:

    def __init__(self) -> None:
        super().__init__()
        self.name = "foo_bar"


class TestBuilder(TestCase):

    def setUp(self):
        state = patch.multiple(cfg, hasError=False, hasWarning=False, warningMsg="", errorMsg="",
                               backup_file="foo.tar.gz", backup_size=4711, job_start_time=1000, job_end_time=1005)
        state.start()
        self.addCleanup(state.stop)

    @patch("docker_volume_backup.notification.builder.LocalHost.get_hostname", return_value="foo")
    def test_build_chat_message_error(self, host):
        container = MockContainer()
        cfg.hasError = True
        cfg.errorMsg = "Error occurred for tests only."

        msg = Builder.build_chat_message(container.name)
        self.assertEqual("[foo] An error occurred while backing up container 'foo_bar'"
                         "\nError: Error occurred for tests only.\nCheck log file for more details.", msg,
                         "Invalid chat message (error)")

    @patch("docker_volume_backup.notification.builder.LocalHost.get_hostname", return_value="foo")
    def test_build_chat_message_success(self, host):
        container = MockContainer()
        cfg.hasError = False

        msg = Builder.build_chat_message(container.name)
        self.assertEqual("[foo] Volume backup of container 'foo_bar' successful"
                         "\nFile: foo.tar.gz (4711 bytes)\nDuration: 0:00:05", msg)

    def test_warnings_do_not_replace_the_backup_result(self):
        cfg.add_warning("Container still running")
        cfg.add_warning("Using cached image")
        for failed in (False, True):
            with self.subTest(failed=failed):
                cfg.hasError = failed
                cfg.errorMsg = "Backup failed" if failed else ""
                chat = Builder.build_chat_message("Foo")
                mqtt = Builder.build_mqtt_msg("Foo")

                self.assertIn("Warning: Container still running\nUsing cached image", chat)
                self.assertIn("Backup failed" if failed else "successful", chat)
                self.assertTrue(mqtt["hasWarning"])
                self.assertEqual("Container still running\nUsing cached image", mqtt["warning"])
                self.assertIs(failed, mqtt["hasError"])
                self.assertEqual("Backup failed" if failed else "Docker volume backup successful", mqtt["msg"])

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
    def test_build_mqtt_msg(self, host, time):
        cfg.job_start_time = 1924945200
        cfg.job_end_time = 1924952401
        cfg.backup_file = "myHost-Foo-backup.tar.gz"
        cfg.backup_size = 987654321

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
        cfg.hasError = True
        cfg.errorMsg = FileNotFoundError(2, "No such file or directory")
        self.addCleanup(setattr, cfg, "hasError", False)
        self.addCleanup(setattr, cfg, "errorMsg", "")

        mqtt_msg = Builder.build_mqtt_msg("Foo")

        self.assertTrue(mqtt_msg["hasError"])
        self.assertIsInstance(mqtt_msg["msg"], str)
        self.assertIn("No such file or directory", mqtt_msg["msg"])
