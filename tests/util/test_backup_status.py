from unittest import TestCase

from docker_volume_backup.util.backup_status import BackupStatus


class TestBackupStatus(TestCase):

    def test_new_status_is_clean(self):
        status = BackupStatus()
        self.assertFalse(status.has_error)
        self.assertFalse(status.has_warning)
        self.assertEqual("", status.error_msg)
        self.assertEqual("", status.warning_msg)

    def test_record_error_sets_flag_and_message_together(self):
        status = BackupStatus()
        err = FileNotFoundError("missing")
        status.record_error(err)
        self.assertTrue(status.has_error)
        self.assertIs(err, status.error_msg)

    def test_last_error_is_reported(self):
        status = BackupStatus()
        status.record_error("first")
        status.record_error("second")
        self.assertEqual("second", status.error_msg)

    def test_warnings_are_joined_by_newline(self):
        status = BackupStatus()
        status.record_warning("Stop warning")
        status.record_warning("Image warning")
        self.assertTrue(status.has_warning)
        self.assertEqual("Stop warning\nImage warning", status.warning_msg)

    def test_warning_is_not_an_error(self):
        status = BackupStatus()
        status.record_warning("foo")
        self.assertFalse(status.has_error)

    def test_reset(self):
        status = BackupStatus()
        status.record_error("e")
        status.record_warning("w")
        status.reset()
        self.assertFalse(status.has_error)
        self.assertFalse(status.has_warning)
