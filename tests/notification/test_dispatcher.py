import json
from unittest import TestCase
from unittest.mock import patch

from slack_sdk.errors import SlackApiError

from docker_volume_backup.notification.dispatcher import Dispatcher
from docker_volume_backup.util import cfg
from docker_volume_backup.util.backup_status import status
from docker_volume_backup.util.accessor import Alerting, Receiver


class TestDispatcher(TestCase):

    @patch.object(status, "errors", [])
    @patch.object(status, "warnings", ["Using cached image"])
    def test_warning_only(self):
        for mode, send in (("ALWAYS", True), ("ON_WARNING", True), ("ON_FAILURE", False), ("NEVER", False)):
            env = {"CHAT_ALERTING": mode, "CHAT_SERVICE": "SLACK", "MQTT_ALERTING": mode, "MQTT_TOPIC": "backup"}
            with self.subTest(mode=mode), patch.dict("os.environ", env, clear=True), \
                    patch("docker_volume_backup.notification.dispatcher.Slack") as slack, \
                    patch("docker_volume_backup.notification.dispatcher.MQTT") as mqtt:
                dispatcher = Dispatcher("foo")
                dispatcher.notify_chat_receiver()
                dispatcher.notify_mqtt_receiver()
                self.assertEqual(send, slack.return_value.post_message.called)
                self.assertEqual(send, mqtt.return_value.send_msg.called)
                if send:
                    self.assertIn(status.warning_msg, slack.return_value.post_message.call_args.args[0])
                    self.assertEqual(status.warning_msg, mqtt.call_args.args[1]["warning"])

    @patch.dict("os.environ", {"CHAT_SERVICE": "SLACK", "CHAT_ALERTING": "ON_WARNING"}, clear=True)
    @patch.object(status, "errors", [])
    @patch.object(status, "warnings", [])
    @patch("docker_volume_backup.notification.dispatcher.Slack")
    def test_on_warning_skips_clean_runs_and_includes_failures(self, slack):
        dispatcher = Dispatcher("foo")
        dispatcher.notify_chat_receiver()
        slack.assert_not_called()
        status.record_error("error")
        dispatcher.notify_chat_receiver()
        slack.return_value.post_message.assert_called_once()

    @patch.dict("docker_volume_backup.notification.dispatcher.os.environ",
                {"CHAT_ALERTING": "FOO", "CHAT_SERVICE": "MESSENGER", "COMM_ALERTING": ""})
    def test_dispatcher_init_env_undefined(self):
        dispatcher = Dispatcher("Foo")
        self.assertEqual(dispatcher.alerting, Alerting.UNDEFINED)
        self.assertEqual(dispatcher.receiver, Receiver.UNDEFINED)
        self.assertEqual(dispatcher.container, "Foo")

    @patch.dict("docker_volume_backup.notification.dispatcher.os.environ",
                {"CHAT_ALERTING": "ALWAYS", "CHAT_SERVICE": "SLACK"})
    def test_dispatcher_init_env_successful(self):
        dispatcher = Dispatcher("Foo")
        self.assertEqual(Alerting.ALWAYS, dispatcher.alerting)
        self.assertEqual(Receiver.SLACK, dispatcher.receiver)
        self.assertEqual("Foo", dispatcher.container)

    @patch.dict("docker_volume_backup.notification.dispatcher.os.environ",
                {"CHAT_ALERTING": "NEVER", "CHAT_SERVICE": "SLACK", "COMM_ALERTING": "NEVER"})
    @patch("docker_volume_backup.notification.dispatcher.Builder.build_chat_message", return_value="Foo")
    def test_dispatcher_notify_receiver_unknown(self, msg):
        Dispatcher("Foo").notify_chat_receiver()
        self.assertEqual("", Dispatcher("Foo").msg)  # Todo: check

    @patch.dict("docker_volume_backup.notification.dispatcher.os.environ",
                {"CHAT_ALERTING": "ON_FAILURE", "CHAT_SERVICE": "SLACK", "COMM_ALERTING": "NEVER"})
    @patch("docker_volume_backup.notification.dispatcher.Builder.build_chat_message", return_value="Bar")
    def test_dispatcher_notify_receiver_onfailure_noerror(self, msg):
        status.reset()
        Dispatcher("Foo").notify_chat_receiver()
        self.assertEqual("", Dispatcher("Foo").msg)  # Todo: check

    @patch.dict("docker_volume_backup.notification.dispatcher.os.environ",
                {"CHAT_ALERTING": "ON_FAILURE", "CHAT_SERVICE": "SLACK", "COMM_ALERTING": "NEVER"})
    @patch("docker_volume_backup.notification.dispatcher.Builder.build_chat_message", return_value="Foobar")
    @patch("docker_volume_backup.notification.dispatcher.Slack.post_message", return_value="")
    def test_dispatcher_notify_receiver_slack_onfailure(self, msg, post):
        status.record_error("error")
        dispatcher = Dispatcher("Foo")
        with self.assertLogs("docker_volume_backup.notification.dispatcher", level="DEBUG") as log:
            dispatcher.notify_chat_receiver()
            self.assertEqual(
                ["DEBUG:docker_volume_backup.notification.dispatcher:ready to build the chat message",
                 "DEBUG:docker_volume_backup.notification.dispatcher:post message to chat tool: Foobar..."],
                log.output)

    @patch.dict("docker_volume_backup.notification.dispatcher.os.environ",
                {"CHAT_ALERTING": "ON_FAILURE", "CHAT_SERVICE": "SIGNAL", "COMM_ALERTING": "NEVER"})
    @patch("docker_volume_backup.notification.dispatcher.Builder.build_chat_message", return_value="Foobar")
    def test_dispatcher_notify_receiver_onfailure(self, msg):
        status.record_error("error")
        dispatcher = Dispatcher("Foo")
        with self.assertLogs("docker_volume_backup.notification.dispatcher", level="DEBUG") as log:
            dispatcher.notify_chat_receiver()
            self.assertEqual("Foobar", dispatcher.msg)
            self.assertEqual(
                ["DEBUG:docker_volume_backup.notification.dispatcher:ready to build the chat message",
                 "DEBUG:docker_volume_backup.notification.dispatcher:post message to chat tool: Foobar...",
                 "ERROR:docker_volume_backup.notification.dispatcher:Receiver 'SIGNAL' not implemented yet."],
                log.output)


class TestDispatcherMqttPayload(TestCase):
    """the message of a backup run arrives at the MQTT broker as valid JSON (real Dispatcher, Builder and MQTT)"""

    def setUp(self):
        self._saved = {name: getattr(cfg, name) for name in
                       ("backup_file", "backup_size", "job_start_time", "job_end_time")}
        self.addCleanup(lambda: [setattr(cfg, name, value) for name, value in self._saved.items()])
        self.addCleanup(status.reset)

    def _published(self):
        """:return: arguments of the mosquitto_pub command that was sent"""
        env = {"MQTT_ALERTING": "ALWAYS", "MQTT_BROKER": "my.mqttbroker.home", "MQTT_PORT": "1883",
               "MQTT_TOPIC": "apps/{HOSTNAME}/{CONTAINER}/volume_backup"}

        with patch.dict("docker_volume_backup.notification.dispatcher.os.environ", env, clear=True), \
                patch.dict("docker_volume_backup.notification.mqtt.os.environ", env, clear=True), \
                patch("docker_volume_backup.notification.mqtt.MQTT.determine_mqtt_container", return_value=""), \
                patch("docker_volume_backup.notification.mqtt.docker.container.exists", return_value=False), \
                patch("docker_volume_backup.notification.builder.LocalHost.get_hostname", return_value="myhost"), \
                patch("docker_volume_backup.notification.mqtt.docker.container.run") as run:
            Dispatcher("foo_bar").notify_mqtt_receiver()

        return run.call_args.kwargs["command"]

    def test_successful_backup(self):
        status.reset()
        cfg.backup_file = "myhost-foo_bar-volume-backup.tar.gz"
        cfg.backup_size = 4711
        cfg.job_start_time, cfg.job_end_time = 1000, 1005

        command = self._published()
        payload = json.loads(command[-1])

        self.assertEqual("apps/MYHOST/foo_bar/volume_backup", command[command.index("-t") + 1])
        self.assertEqual("foo_bar", payload["container"])
        self.assertIs(False, payload["hasError"])
        self.assertEqual(4711, payload["backupSize"])
        self.assertEqual("0:00:05", payload["duration"])
        self.assertEqual("Docker volume backup successful", payload["msg"])

    def test_failed_backup_with_exception(self):
        status.record_error(FileNotFoundError(2, "No such file or directory: '/backup/foo \"bar\".tar.gz'"))
        cfg.backup_file = ""
        cfg.backup_size = None
        cfg.job_start_time, cfg.job_end_time = 1000, 1001

        payload = json.loads(self._published()[-1])

        self.assertIs(True, payload["hasError"])
        self.assertIsNone(payload["backupSize"])
        self.assertIn('/backup/foo "bar".tar.gz', payload["msg"])

    def test_failed_slack_post_does_not_turn_mqtt_message_into_an_error(self):
        """successful backup, Slack not reachable: MQTT (ON_FAILURE) must not report an error"""
        env = {"CHAT_ALERTING": "ALWAYS", "CHAT_SERVICE": "SLACK", "SLACK_AUTH_TOKEN": "x", "SLACK_CHANNEL_ID": "C1",
               "MQTT_ALERTING": "ON_FAILURE", "MQTT_BROKER": "b", "MQTT_PORT": "1883", "MQTT_TOPIC": "t/{CONTAINER}"}
        status.reset()
        cfg.job_start_time, cfg.job_end_time = 1000, 1001

        with patch.dict("docker_volume_backup.notification.dispatcher.os.environ", env, clear=True), \
                patch.dict("docker_volume_backup.notification.slack.os.environ", env, clear=True), \
                patch("docker_volume_backup.notification.slack.WebClient") as client, \
                patch("docker_volume_backup.notification.mqtt.docker.container.run") as run, \
                patch("docker_volume_backup.notification.mqtt.MQTT.determine_mqtt_container", return_value=""):
            client.return_value.chat_postMessage.side_effect = SlackApiError("failed", {"ok": False})
            dispatcher = Dispatcher("foo_bar")

            with self.assertLogs("docker_volume_backup.notification.slack", level="ERROR"):
                dispatcher.notify_chat_receiver()
            dispatcher.notify_mqtt_receiver()

        self.assertFalse(status.has_error)
        run.assert_not_called()  # ON_FAILURE and the backup was successful: no MQTT message
